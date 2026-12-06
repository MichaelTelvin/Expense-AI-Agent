"""ADK decision tool and runtime boundary validation."""

import logging
from typing import Literal
from uuid import UUID

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools import FunctionTool, ToolContext
from pydantic import BaseModel, ConfigDict, Field, field_validator

from expense_agent.database import get_store
from expense_agent.security import require_manager

logger = logging.getLogger(__name__)


class RecordDecisionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    expense_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    decision: Literal["approved", "rejected"]
    notes: str = Field(default="", max_length=2000)

    @field_validator("expense_id")
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value)) != value:
            raise ValueError("Expense ID must be a canonical UUID")
        return value


async def validate_decision_call(arguments, tool_context):
    request = RecordDecisionInput.model_validate(arguments)
    row = await get_store().get(request.expense_id)
    manager = require_manager(request.expense_id, row["user_id"])
    if (row["app_name"], row["user_id"], row["session_id"]) != (
        tool_context.session.app_name,
        tool_context.user_id,
        tool_context.session.id,
    ):
        raise PermissionError("Expense does not belong to this workflow session")
    return request, manager


async def record_expense_decision(
    expense_id: str, decision: str, notes: str, tool_context: ToolContext
) -> dict:
    """Persist an authenticated manager decision for this pending expense.

    Identity is supplied by trusted request context, never by tool arguments.
    """
    request, manager = await validate_decision_call(
        {"expense_id": expense_id, "decision": decision, "notes": notes},
        tool_context,
    )
    # Sanitize manager notes as well as expense fields before storing an outcome.
    from expense_agent.agent import scrub_pii

    reason = (
        scrub_pii(request.notes)[0]
        or f"Human reviewer {request.decision} the expense report."
    )
    outcome = await get_store().record(
        request.expense_id,
        actor=manager.identity,
        status=request.decision.upper(),
        reason=reason,
        expected_status="PENDING",
        user_id=tool_context.user_id,
        session_id=tool_context.session.id,
        app_name=tool_context.session.app_name,
    )
    logger.info(
        "Expense decision recorded expense_id=%s manager=%s status=%s",
        expense_id,
        manager.identity,
        outcome["status"],
    )
    return outcome


class DecisionTool(FunctionTool):
    async def run_async(self, *, args, tool_context):
        # FunctionTool normally filters unknown arguments. Reject them first,
        # even when a caller invokes the tool without the global plugin.
        RecordDecisionInput.model_validate(args)
        return await super().run_async(args=args, tool_context=tool_context)


record_expense_decision_tool = DecisionTool(record_expense_decision)


class RuntimeToolValidator(BasePlugin):
    def __init__(self):
        super().__init__(name="runtime_tool_validator")

    async def before_tool_callback(self, *, tool, tool_args, tool_context):
        if tool.name != "record_expense_decision":
            raise PermissionError("Unregistered runtime tool")
        await validate_decision_call(tool_args, tool_context)
