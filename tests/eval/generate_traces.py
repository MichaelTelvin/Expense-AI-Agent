"""Run the real workflow, recording model inputs and simulated manager resumes."""

import asyncio
import json
import logging
import os
from contextlib import nullcontext
from pathlib import Path

from dotenv import load_dotenv
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

from app.agent import app  # noqa: E402
from expense_agent.security import Manager, manager_decision  # noqa: E402

logger = logging.getLogger(__name__)


def trace_event(author, kind, payload):
    return {
        "author": author,
        "content": {"role": "model", "parts": [{"text": json.dumps({kind: payload})}]},
    }


def final_response(raw_events):
    """The SDK requires a response candidate even for full-trace local metrics."""
    return next(
        event["content"]
        for event in reversed(raw_events)
        if event.get("content", {}).get("role") == "model"
        and any(part.get("text") for part in event["content"].get("parts", []))
    )


class ModelRecorder(BasePlugin):
    """Observe real model calls without replacing or modifying them."""

    def __init__(self):
        super().__init__(name="eval_model_recorder")
        self.events = []

    async def before_model_callback(self, *, callback_context, llm_request):
        self.events.append(
            trace_event(
                callback_context.agent_name,
                "model_request",
                llm_request.model_dump(
                    mode="json",
                    exclude_none=True,
                    fallback=lambda value: (
                        value.model_json_schema()
                        if isinstance(value, type)
                        and hasattr(value, "model_json_schema")
                        else str(value)
                    ),
                ),
            )
        )

    async def after_model_callback(self, *, callback_context, llm_response):
        self.events.append(
            trace_event(
                callback_context.agent_name,
                "model_response",
                llm_response.model_dump(mode="json", exclude_none=True),
            )
        )


async def generate_case(case):
    recorder = ModelRecorder()
    sessions = InMemorySessionService()
    eval_app = app.model_copy(update={"plugins": [*(app.plugins or []), recorder]})
    runner = Runner(app=eval_app, session_service=sessions)
    user_id = "eval-expenses"
    session = await sessions.create_session(app_name=app.name, user_id=user_id)
    message = types.Content.model_validate(case["prompt"])
    turns = []
    raw_events = []
    final_outcome = None
    approval_expense_id = None
    try:
        # A repeated pause is an error rather than an unbounded simulated chat.
        for turn_index in range(3):
            events = [
                {
                    "author": "user",
                    "content": message.model_dump(mode="json", exclude_none=True),
                }
            ]
            pending = []
            actor_context = (
                manager_decision(
                    Manager("eval-manager", frozenset({user_id})),
                    approval_expense_id,
                )
                if approval_expense_id
                else nullcontext()
            )
            with actor_context:
                async for event in runner.run_async(
                    user_id=user_id,
                    session_id=session.id,
                    new_message=message,
                ):
                    events.extend(recorder.events)
                    recorder.events.clear()
                    raw = event.model_dump(mode="json", exclude_none=True)
                    raw_events.append(raw)
                    # Keep state/output-only nodes visible to graders: the CLI drops
                    # events with no Content. Raw events are preserved separately.
                    events.append(trace_event(event.author, "workflow_event", raw))
                    for part in event.content.parts if event.content else []:
                        if (
                            part.function_call
                            and part.function_call.name == "adk_request_input"
                        ):
                            pending.append(part.function_call)
                    if isinstance(event.output, dict) and "decision_by" in event.output:
                        final_outcome = event.output
            turns.append({"turn_index": turn_index, "events": events})
            if not pending:
                break
            parts = []
            for call in pending:
                # Decide from the actual interrupt, never from a golden answer.
                payload = call.args.get("payload", {})
                approval_expense_id = payload["expense_id"]
                reject = bool(payload.get("security_event"))
                decision = "rejected" if reject else "approved"
                parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=call.id,
                            name=call.name,
                            response={
                                "decision": decision,
                                "notes": "Synthetic eval manager: " + decision,
                            },
                        )
                    )
                )
            message = types.Content(role="user", parts=parts)
        else:
            raise RuntimeError("Workflow repeatedly paused after manager decisions")
        if final_outcome is None:
            raise RuntimeError("Workflow produced no final outcome")
        return {
            "eval_case_id": case["eval_case_id"],
            "prompt": case["prompt"],
            "responses": [{"response": final_response(raw_events)}],
            "reference": case["reference"],
            "agent_data": {
                "agents": {
                    "ambient_expense_agent": {
                        "agent_id": "ambient_expense_agent",
                        "agent_type": "Workflow",
                    },
                    "risk_reviewer": {
                        "agent_id": "risk_reviewer",
                        "agent_type": "LlmAgent",
                    },
                },
                "turns": turns,
            },
            "raw_adk_events": raw_events,
            "final_outcome": final_outcome,
        }
    finally:
        await runner.close()


async def main():
    from expense_agent.config import APPROVAL_THRESHOLD
    from expense_agent.database import get_store

    eval_url = os.getenv("EXPENSE_EVAL_DATABASE_URL")
    if not eval_url or not eval_url.startswith("postgresql+asyncpg://"):
        raise ValueError(
            "Set EXPENSE_EVAL_DATABASE_URL to a dedicated PostgreSQL evaluation database"
        )
    if eval_url == os.getenv("EXPENSE_DATABASE_URL"):
        raise ValueError(
            "Evaluation database must differ from the application database"
        )
    if APPROVAL_THRESHOLD != 100:
        raise ValueError(
            "The bundled evaluation dataset requires APPROVAL_THRESHOLD=100"
        )
    os.environ["EXPENSE_DATABASE_URL"] = eval_url
    await get_store().initialize()
    dataset = json.loads((ROOT / "tests/eval/datasets/basic-dataset.json").read_text())
    output = ROOT / "artifacts/traces/generated_traces.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    results = []
    for case in dataset["eval_cases"]:
        logger.info("Running %s", case["eval_case_id"])
        results.append(await asyncio.wait_for(generate_case(case), timeout=180))
        # Retain completed cases even if a later inference fails.
        output.write_text(json.dumps({"eval_cases": results}, indent=2) + "\n")
        logger.info(
            "Completed %s: %s",
            case["eval_case_id"],
            results[-1]["final_outcome"]["status"],
        )
    logger.info("Wrote %d full traces to %s", len(results), output)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
