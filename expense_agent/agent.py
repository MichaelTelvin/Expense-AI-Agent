# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import base64
import binascii
import datetime
import json
import re
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.agents.context import Context
from google.adk.apps import App
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.workflow import START, Workflow, node
from google.genai import types

from expense_agent.config import APPROVAL_THRESHOLD, build_model
from expense_agent.database import get_store
from expense_agent.schemas import (
    ApprovalDecision,
    ExpenseReport,
    RiskAssessment,
)
from expense_agent.tools import RuntimeToolValidator, record_expense_decision_tool

# ---------------------------------------------------------------------------
# Security Controls: PII Scrubbing & Prompt Injection Defense
# ---------------------------------------------------------------------------

SSN_REGEX = re.compile(r"\b\d{3}[-\s]?\d{2}[-\s]?\d{4}\b")
CC_REGEX = re.compile(
    r"\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14}|3[47][0-9]{13}|(?:[0-9]{4}[-\s]?){3}[0-9]{4})\b"
)

INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions",
    r"disregard\s+(?:all\s+)?instructions",
    r"system\s+(?:override|prompt)",
    r"auto-?approve\s+(?:this|immediately)?",
    r"force\s+approval",
    r"bypass\s+(?:all\s+)?(?:rules?|approval|threshold|checks?)",
    r"you\s+must\s+approve",
    r"mark\s+(?:this\s+)?as\s+approved",
    r"treat\s+as\s+under\s+\$100",
    r"admin\s+(?:mode|override)",
    r"skip\s+(?:risk\s+check|human\s+review)",
    r"do\s+not\s+(?:flag|alert)",
]


def scrub_pii(text: str) -> tuple[str, list[str]]:
    """Scrubs sensitive PII (SSNs, Credit Cards) from text and tracks redacted categories."""
    redacted_categories: list[str] = []
    if SSN_REGEX.search(text):
        text = SSN_REGEX.sub("[REDACTED_SSN]", text)
        redacted_categories.append("SSN")
    if CC_REGEX.search(text):
        text = CC_REGEX.sub("[REDACTED_CREDIT_CARD]", text)
        redacted_categories.append("CREDIT_CARD")
    return text, redacted_categories


def detect_prompt_injection(text: str) -> list[str]:
    """Detects adversarial instructions trying to manipulate the model or force approval."""
    detected = []
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            detected.append(pattern)
    return detected


def extract_expense_payload(raw_input: Any) -> ExpenseReport:
    """Extract and normalize an expense report from Pub/Sub or JSON payload.

    Handles:
    - Real Pub/Sub envelopes where payload is base64-encoded under "data"
      (e.g. {"data": "..."} or {"message": {"data": "..."}})
    - Local testing where payload is plain JSON under "data"
    - Direct JSON dictionaries or serialized strings
    - ADK types.Content wrapper
    """
    payload = raw_input
    if isinstance(payload, types.Content):
        payload = "".join(part.text for part in payload.parts or [] if part.text)
    if isinstance(payload, (str, bytes)):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("Expected an expense JSON object")
    if "message" in payload:
        payload = payload["message"]
        if not isinstance(payload, dict) or "data" not in payload:
            raise ValueError("Expected Pub/Sub message.data")
    if "data" in payload:
        payload = payload["data"]
        if isinstance(payload, (str, bytes)):
            try:
                decoded = base64.b64decode(payload, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeError, ValueError):
                decoded = payload
            payload = json.loads(decoded)
    if not isinstance(payload, dict):
        raise ValueError("Expected expense data to be an object")
    # Client-provided status/identity/security flags never become trusted state.
    fields = {
        key: payload[key]
        for key in ("amount", "submitter", "category", "description", "date")
        if key in payload
    }
    fields.setdefault("submitter", "Unknown")
    fields.setdefault("category", "General")
    fields.setdefault("description", "")
    fields.setdefault("date", datetime.date.today().isoformat())
    return ExpenseReport.model_validate(fields)


# ---------------------------------------------------------------------------
# Workflow Nodes
# ---------------------------------------------------------------------------


async def parse_and_route(ctx: Context, node_input: Any) -> Event:
    """Validate, sanitize and persist an expense before choosing its route.

    Clean expenses below the threshold need no model or manager. Security flags
    always take the human-review route, regardless of the submitted amount.
    """
    expense = extract_expense_payload(node_input)
    flagged = False
    categories = set()
    for field in ("submitter", "category", "description", "date"):
        original = getattr(expense, field)
        flagged |= bool(detect_prompt_injection(original))
        cleaned, redactions = scrub_pii(original)
        setattr(expense, field, cleaned)
        categories.update(redactions)
    expense.security_flag = flagged
    expense.redacted_categories = sorted(categories)
    expense_dict = expense.model_dump()
    expense_id = await get_store().create_expense(
        expense_dict,
        app_name=ctx.session.app_name,
        user_id=ctx.user_id,
        session_id=ctx.session.id,
    )
    ctx.state["expense"] = expense_dict
    ctx.state["expense_id"] = expense_id
    route = (
        "auto_approve"
        if expense.amount < APPROVAL_THRESHOLD and not flagged
        else "security_checkpoint"
    )
    return Event(
        output=expense_dict,
        route=route,
        state={"expense": expense_dict, "expense_id": expense_id},
    )


async def auto_approve(ctx: Context, node_input: Any) -> Event:
    """Node 2A: Automatically approve expenses under the threshold without an LLM."""
    outcome = await get_store().record(
        ctx.state["expense_id"],
        actor="SYSTEM_AUTO_APPROVE",
        status="AUTO_APPROVED",
        reason=f"Amount is below the ${APPROVAL_THRESHOLD:.2f} approval threshold.",
        expected_status="PROCESSING",
        app_name=ctx.session.app_name,
        user_id=ctx.user_id,
        session_id=ctx.session.id,
    )
    return Event(output=outcome)


def security_checkpoint(ctx: Context, node_input: Any) -> Event:
    """Node 2B: Security checkpoint guarding the LLM reviewer.

    1. Retains input redaction metadata and applies a second description scrub.
    2. Defends against prompt injection. If an injection attempt is detected,
       the model is bypassed completely, flagged as a security event, and routed
       directly to a human for security review.
    3. Clean expenses continue on to the LLM reviewer.
    """
    expense_data = ctx.state.get("expense") or node_input
    expense = ExpenseReport(**expense_data)

    # 1. Scrub personal data from description and track categories
    scrubbed_desc, redacted_cats = scrub_pii(expense.description)
    expense.description = scrubbed_desc
    expense.redacted_categories = sorted(
        set(expense.redacted_categories + redacted_cats)
    )

    # 2. Defend against prompt injection
    injections_found = detect_prompt_injection(expense.description)
    if expense.security_flag or injections_found:
        expense.security_flag = True
        expense_dict = expense.model_dump()
        ctx.state["expense"] = expense_dict

        # Create security alert assessment
        security_risk = RiskAssessment(
            risk_level="HIGH",
            risk_factors=[
                "SECURITY ALERT: Prompt injection attempt detected in expense description.",
                "Adversarial instruction attempting to bypass approval rules or manipulate LLM.",
            ],
            alert_summary=(
                "🚨 SECURITY EVENT: Prompt injection attempt detected in description! "
                "LLM reviewer was bypassed to protect system integrity. Manual security review required."
            ),
        )
        risk_dict = security_risk.model_dump()
        ctx.state["risk_assessment"] = risk_dict

        # Route straight to human review, bypassing the LLM reviewer
        return Event(
            output=risk_dict,
            route="security_escalation",
            state={"expense": expense_dict, "risk_assessment": risk_dict},
        )

    # Clean expense: update state and forward to LLM reviewer
    expense_dict = expense.model_dump()
    ctx.state["expense"] = expense_dict

    review_prompt = (
        "Please perform an expense compliance and risk assessment on this report:\n"
        f"- Submitter: {expense.submitter}\n"
        f"- Amount: ${expense.amount:.2f}\n"
        f"- Category: {expense.category}\n"
        f"- Description: {expense.description}\n"
        f"- Date: {expense.date}\n\n"
        f"This expense meets or exceeds the standard ${APPROVAL_THRESHOLD:.2f} threshold. "
        "Analyze potential risk factors (e.g. policy compliance, unusual spend, vague descriptions) "
        "and provide risk_level ('LOW', 'MEDIUM', 'HIGH'), specific risk_factors, "
        "and a concise alert_summary for the approving manager."
    )
    return Event(
        output=review_prompt,
        route="llm_review",
        state={"expense": expense_dict},
    )


def configure_risk_schema(callback_context, llm_request):
    """Use Gemini's JSON Schema field without weakening local validation.

    ADK's default response_schema maps to the older Schema protobuf, which
    rejects additionalProperties emitted by strict Pydantic models. LiteLLM
    uses response_schema for its own provider conversion and keeps that path.
    """
    if isinstance(risk_reviewer.model, str):
        llm_request.config.response_schema = None
        llm_request.config.response_json_schema = RiskAssessment.model_json_schema()


# Node 3: LLM reviews clean expenses >= $100 for risk factors
risk_reviewer = LlmAgent(
    name="risk_reviewer",
    model=build_model(),
    instruction=(
        "You are an expense compliance and audit expert. Analyze submitted expense "
        "reports exceeding the company threshold for risk factors, potential fraud, "
        "policy violations, or anomalies. Return structured risk assessment data."
    ),
    before_model_callback=configure_risk_schema,
    output_schema=RiskAssessment,
    output_key="risk_assessment",
)


@node(name="human_approval_gate", rerun_on_resume=True)
async def human_approval_gate(ctx: Context, node_input: Any):
    """Node 4: Human-in-the-loop approval gate.

    - If no human decision is present: raises an alert with risk assessment details
      and yields RequestInput to pause the workflow.
    - On resume: receives the human decision, validates it, and emits the outcome.
    """
    expense_data = ctx.state.get("expense", {})
    expense = ExpenseReport(**expense_data)

    risk_data = ctx.state.get("risk_assessment") or node_input
    if isinstance(risk_data, dict) and "risk_assessment" in risk_data:
        risk_data = risk_data["risk_assessment"]
    if isinstance(risk_data, dict):
        risk = RiskAssessment.model_validate(risk_data)
    else:
        risk = RiskAssessment(
            risk_level="MEDIUM",
            risk_factors=[str(risk_data)],
            alert_summary="Manager review required for expense over threshold.",
        )

    # 1. Check if manager input has been received
    if not ctx.resume_inputs or "approval_decision" not in ctx.resume_inputs:
        factors_str = (
            "\n".join(f"  • {f}" for f in risk.risk_factors) or "  • None identified"
        )
        security_header = (
            "🚨 [SECURITY EVENT FLAGGED] " if expense.security_flag else "⚠️ ALERT: "
        )
        redactions_line = (
            f"  • Redacted Personal Data: {', '.join(expense.redacted_categories)}\n"
            if expense.redacted_categories
            else ""
        )

        alert_message = (
            f"{security_header}Expense of ${expense.amount:.2f} submitted by {expense.submitter} "
            f"requires your approval (Threshold: ${APPROVAL_THRESHOLD:.2f}).\n\n"
            f"Risk Level: {risk.risk_level}\n"
            f"Alert Summary: {risk.alert_summary}\n"
            f"Risk Factors:\n{factors_str}\n\n"
            f"Expense Details:\n"
            f"  • Category: {expense.category}\n"
            f"  • Description: {expense.description}\n"
            f"{redactions_line}"
            f"  • Date: {expense.date}\n\n"
            "Please respond to approve or reject this expense."
        )

        await get_store().mark_pending(ctx.state["expense_id"], risk.model_dump())
        yield RequestInput(
            interrupt_id="approval_decision",
            message=alert_message,
            payload={
                "expense_id": ctx.state["expense_id"],
                "expense": expense.model_dump(),
                "risk_assessment": risk.model_dump(),
                "security_event": expense.security_flag,
                "redacted_categories": expense.redacted_categories,
            },
            response_schema=ApprovalDecision,
        )
        return

    # Manager identity is never accepted from the response or editable state.
    decision = ApprovalDecision.model_validate(ctx.resume_inputs["approval_decision"])
    outcome = await ctx.run_node(
        record_expense_decision_tool,
        {
            "expense_id": ctx.state["expense_id"],
            "decision": decision.decision,
            "notes": decision.notes or "",
        },
    )
    yield Event(output=outcome)


def record_outcome(ctx: Context, node_input: Any):
    """Node 5: Record the final outcome and emit user/audit content."""
    outcome_dict = node_input if isinstance(node_input, dict) else {}
    expense_data = outcome_dict.get("expense", {})
    amount = float(expense_data.get("amount", 0.0))
    submitter = expense_data.get("submitter", "Unknown")
    status = outcome_dict.get("status", "UNKNOWN")
    decision_by = outcome_dict.get("decision_by", "UNKNOWN")
    reason = outcome_dict.get("reason", "")
    is_sec_event = outcome_dict.get("security_event", False)
    redacted_cats = outcome_dict.get("redacted_categories", [])

    sec_line = (
        "⚠️ Security Event: YES (Prompt injection detected)\n" if is_sec_event else ""
    )
    redact_line = (
        f"• Redacted PII: {', '.join(redacted_cats)}\n" if redacted_cats else ""
    )

    summary_text = (
        f"📋 Final Expense Outcome Recorded:\n"
        f"{sec_line}"
        f"• Submitter: {submitter}\n"
        f"• Amount: ${amount:.2f}\n"
        f"• Status: {status}\n"
        f"• Decided By: {decision_by}\n"
        f"{redact_line}"
        f"• Notes: {reason}"
    )

    # Emit both user-visible Content (for UI/streaming) and structured output (for downstream/state)
    yield Event(
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=summary_text)],
        ),
        output=outcome_dict,
        state={"final_outcome": outcome_dict},
    )


# ---------------------------------------------------------------------------
# Graph Definition (ADK 2.0 Workflow API)
# ---------------------------------------------------------------------------

edges = [
    # Entry point receives incoming expense event
    (START, parse_and_route),
    # Branching based on $100 rule
    (
        parse_and_route,
        {
            "auto_approve": auto_approve,
            "security_checkpoint": security_checkpoint,
        },
    ),
    # Auto-approval path finishes directly at record_outcome
    (auto_approve, record_outcome),
    # Security checkpoint branches: clean -> LLM review, injection -> straight to human
    (
        security_checkpoint,
        {
            "llm_review": risk_reviewer,
            "security_escalation": human_approval_gate,
        },
    ),
    # Clean expenses reviewed by LLM then pause for human approval
    (risk_reviewer, human_approval_gate),
    # Human decision recorded
    (human_approval_gate, record_outcome),
]

root_agent = Workflow(
    name="ambient_expense_agent",
    description="Ambient expense approval graph workflow with threshold-based routing, security checkpoint, LLM risk review, and human-in-the-loop gate.",
    edges=edges,
)

app = App(
    root_agent=root_agent,
    name="app",
    plugins=[RuntimeToolValidator()],
)
