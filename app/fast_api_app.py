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

import contextlib
import hashlib
import json
import logging
import os
from collections.abc import AsyncIterator
from typing import Annotated, Any
from urllib.parse import urlencode

from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner
from google.genai import types
from sqlalchemy import select

from app.app_utils import services
from app.app_utils.a2a import attach_a2a_routes
from expense_agent.database import (
    DecisionConflict,
    DeliveryUnfinished,
    expenses,
    get_store,
)
from expense_agent.schemas import ApprovalDecision
from expense_agent.security import Manager, authenticate_manager, manager_decision

# Standard Python logging configuration for console logs
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ambient_expense_agent")

load_dotenv()
allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)

# Developer checklist requirement: Telemetry disabled for local/ambient mode
otel_to_cloud: bool = False

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def normalize_subscription(subscription: str | None) -> str:
    """Normalize a fully-qualified GCP subscription path to a short identifier.

    Pub/Sub push requests send fully-qualified paths such as:
        'projects/my-project/subscriptions/expense-approvals-sub'
    We normalize this to 'expense-approvals-sub' so session records in the
    session service remain human-readable and clean.
    """
    if not subscription:
        return "pubsub-trigger"
    cleaned = subscription.strip().strip("/")
    if "/subscriptions/" in cleaned:
        return cleaned.split("/subscriptions/")[-1]
    return cleaned.split("/")[-1] or "pubsub-trigger"


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from app.agent import app as adk_app
    from app.agent import root_agent

    async with get_store().engine.connect() as conn:
        await conn.execute(select(expenses.c.id).limit(1))

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name
    await attach_a2a_routes(
        app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    logger.info("Ambient expense approval agent initialized and ready for triggers.")
    try:
        yield
    finally:
        await runner.close()
        close_sessions = getattr(runner.session_service, "close", None)
        if close_sessions:
            await close_sessions()
        await get_store().engine.dispose()


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=os.getenv("ENABLE_DEV_UI", "0") == "1",
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    otel_to_cloud=otel_to_cloud,
    lifespan=lifespan,
)
app.title = "ambient-expense-agent"
app.description = (
    "Ambient web service accepting Pub/Sub push trigger messages on port 8080."
)


@app.get("/healthz")
async def healthz():
    """Liveness only; model availability is not an authorization signal."""
    return {"status": "ok"}


@app.get("/readyz")
async def readyz():
    try:
        async with get_store().engine.connect() as conn:
            await conn.execute(select(expenses.c.id).limit(1))
        if not getattr(app.state, "runner", None):
            raise RuntimeError("Runner not initialized")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Service not ready") from exc
    return {"status": "ready"}


@app.middleware("http")
async def protect_manager_resume(request: Request, call_next):
    # Reject approval responses before the ADK runner can mutate a pending graph.
    # The authenticated decision endpoint builds its response internally.
    if request.method == "POST" and request.url.path in {"/run", "/run_sse"}:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Expected an object")
            raw_content = body.get("new_message", body.get("newMessage"))
            content = types.Content.model_validate(raw_content) if raw_content else None
        except ValueError:
            return JSONResponse(
                status_code=400, content={"detail": "Invalid workflow request"}
            )
        for part in content.parts or [] if content else []:
            response = part.function_response
            if response and (
                response.name == "adk_request_input"
                or response.id == "approval_decision"
            ):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": "Use the authenticated expense decision endpoint"
                    },
                )
    return await call_next(request)


@app.middleware("http")
async def restrict_surfaces_and_body(request: Request, call_next):
    # ADK session mutation, inspection and A2A APIs are trusted development
    # interfaces. Production exposes only the explicit business API.
    public_paths = {
        "/",
        "/pubsub",
        "/trigger/pubsub",
        "/apps/app/trigger/pubsub",
        "/healthz",
        "/readyz",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }
    trusted = (
        os.getenv("ENABLE_TRUSTED_INTERFACES") == "1"
        or os.getenv("ENABLE_DEV_UI") == "1"
    )
    if (
        not trusted
        and request.url.path not in public_paths
        and not request.url.path.startswith("/expenses/")
    ):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    if request.method in {"POST", "PUT", "PATCH"}:
        # Count streamed bytes too: Content-Length alone is attacker-controlled.
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 262144:
                return JSONResponse(
                    status_code=413, content={"detail": "Request body too large"}
                )
            body.extend(chunk)
        request._body = bytes(body)
    return await call_next(request)


_bearer = HTTPBearer(auto_error=False)


def manager_identity(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Manager:
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Manager authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return authenticate_manager(credentials.credentials)
    except PermissionError as exc:
        raise HTTPException(
            status_code=401, detail="Invalid manager credentials"
        ) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=503, detail="Manager authentication is not configured"
        ) from exc


async def authorized_expense(expense_id: str, manager: Manager):
    try:
        row = await get_store().get(expense_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Expense not found") from exc
    if row["user_id"] not in manager.subscriptions:
        raise HTTPException(status_code=403, detail="Expense outside manager scope")
    return row


@app.get("/expenses/{expense_id}")
async def get_expense(
    expense_id: str, manager: Annotated[Manager, Depends(manager_identity)]
):
    return await authorized_expense(expense_id, manager)


@app.post("/expenses/{expense_id}/decision")
async def decide_expense(
    expense_id: str,
    decision: ApprovalDecision,
    manager: Annotated[Manager, Depends(manager_identity)],
):
    row = await authorized_expense(expense_id, manager)
    if row["decision"]:
        from expense_agent.agent import scrub_pii

        reason = (
            scrub_pii(decision.notes or "")[0]
            or f"Human reviewer {decision.decision} the expense report."
        )
        saved = row["decision"]
        if (
            saved["actor"] == manager.identity
            and saved["outcome"]["status"] == decision.decision.upper()
            and saved["outcome"]["reason"] == reason
        ):
            return saved["outcome"]
        raise HTTPException(
            status_code=409, detail="An immutable decision already exists"
        )
    if row["status"] != "PENDING":
        raise HTTPException(
            status_code=409, detail="Expense is not pending manager approval"
        )
    runner = getattr(app.state, "runner", None)
    if runner is None:
        raise HTTPException(status_code=503, detail="Workflow service unavailable")
    response = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id="approval_decision",
                    name="adk_request_input",
                    response=decision.model_dump(),
                )
            )
        ],
    )
    try:
        with manager_decision(manager, expense_id):
            async for _ in runner.run_async(
                user_id=row["user_id"],
                session_id=row["session_id"],
                new_message=response,
            ):
                pass
        saved = await get_store().get(expense_id)
        if saved["decision"] is None:
            raise HTTPException(
                status_code=409, detail="Workflow did not record a decision"
            )
        return saved["decision"]["outcome"]
    except PermissionError as exc:
        raise HTTPException(
            status_code=403, detail="Decision is not authorized"
        ) from exc
    except (DecisionConflict, ValueError) as exc:
        raise HTTPException(
            status_code=409, detail="Approval already decided or cannot be resumed"
        ) from exc


@app.post("/")
@app.post("/pubsub")
@app.post("/trigger/pubsub")
@app.post("/apps/app/trigger/pubsub")
async def handle_pubsub_trigger(request: Request) -> dict[str, Any]:
    """Ambient event trigger endpoint for Pub/Sub push messages.

    Accepts Pub/Sub push payloads, normalizes the subscription path down to a
    short name for readable session records, and executes the workflow.
    """
    try:
        body = await request.json()
    except Exception as e:
        logger.error("Failed to parse request JSON: %s", e)
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from e

    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    if body.get("subscription") is not None and not isinstance(
        body["subscription"], str
    ):
        raise HTTPException(status_code=400, detail="Subscription must be a string")
    subscription = body.get("subscription")
    if subscription is not None and (
        len(subscription) > 512 or any(char in subscription for char in "\r\n\t")
    ):
        raise HTTPException(status_code=400, detail="Invalid subscription metadata")
    if not isinstance(body.get("message"), dict) or "data" not in body["message"]:
        raise HTTPException(status_code=400, detail="Expected Pub/Sub message.data")

    # Gotcha: normalize fully-qualified subscription path down to short name
    raw_subscription = body.get("subscription")
    normalized_sub = normalize_subscription(raw_subscription)

    # Extract Pub/Sub message metadata
    message_obj = body.get("message") if isinstance(body.get("message"), dict) else {}
    message_id = (
        message_obj.get("messageId")
        or message_obj.get("message_id")
        or body.get("messageId")
        or "msg-trigger"
    )

    if (
        not isinstance(message_id, str)
        or not 1 <= len(message_id) <= 256
        or any(char in message_id for char in "\r\n\t")
        or message_id == "msg-trigger"
    ):
        raise HTTPException(
            status_code=400, detail="A bounded Pub/Sub messageId is required"
        )
    from expense_agent.agent import extract_expense_payload

    try:
        extract_expense_payload(body)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid expense payload") from exc
    delivery_id = hashlib.sha256(
        json.dumps([raw_subscription, message_id]).encode()
    ).hexdigest()
    fingerprint = hashlib.sha256(
        json.dumps(message_obj["data"], sort_keys=True).encode()
    ).hexdigest()
    try:
        previous = await get_store().claim_delivery(delivery_id, fingerprint)
    except DecisionConflict as exc:
        raise HTTPException(
            status_code=409, detail="Message ID reused with different data"
        ) from exc
    except DeliveryUnfinished as exc:
        raise HTTPException(
            status_code=503,
            detail="Delivery is processing or requires reconciliation",
            headers={"Retry-After": "30"},
        ) from exc
    if previous is not None:
        return previous

    logger.info(
        "Received Pub/Sub trigger: message_id=%s, subscription='%s' -> normalized='%s'",
        message_id,
        raw_subscription,
        normalized_sub,
    )

    runner: Runner | None = getattr(app.state, "runner", None)
    if runner is None:
        from app.agent import app as adk_app

        runner = Runner(
            app=adk_app,
            session_service=services.get_session_service(),
            artifact_service=services.get_artifact_service(),
            auto_create_session=True,
        )
        app.state.runner = runner

    adk_app = runner.app

    # Create session using normalized subscription name as user_id for readable session records
    session = await runner.session_service.create_session(
        app_name=adk_app.name,
        user_id=normalized_sub,
    )
    logger.info("Created session %s under user_id '%s'", session.id, normalized_sub)

    # Prepare message for the workflow
    raw_payload_text = json.dumps(body)
    new_message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=raw_payload_text)],
    )

    final_outcome: dict[str, Any] | None = None
    hitl_paused: bool = False

    try:
        async for event in runner.run_async(
            user_id=normalized_sub,
            session_id=session.id,
            new_message=new_message,
        ):
            # Detect Human-In-The-Loop RequestInput interrupt
            if event.content and event.content.parts:
                for part in event.content.parts:
                    if (
                        part.function_call
                        and part.function_call.name == "adk_request_input"
                    ):
                        hitl_paused = True
                        logger.warning(
                            "HITL GATE: Workflow paused awaiting human approval for message %s (session %s)",
                            message_id,
                            session.id,
                        )

            if isinstance(event.output, dict) and "decision_by" in event.output:
                final_outcome = event.output

        if final_outcome:
            logger.info(
                "Workflow completed for message %s: status=%s, decision_by=%s",
                message_id,
                final_outcome.get("status"),
                final_outcome.get("decision_by"),
            )

        saved_session = await runner.session_service.get_session(
            app_name=adk_app.name, user_id=normalized_sub, session_id=session.id
        )
        result = {
            "status": "success",
            "session_id": session.id,
            "expense_id": saved_session.state.get("expense_id"),
            "dev_ui_url": "/dev-ui/?"
            + urlencode(
                {"app": adk_app.name, "userId": normalized_sub, "session": session.id}
            ),
            "user_id": normalized_sub,
            "message_id": message_id,
            "hitl_paused": hitl_paused,
            "outcome": final_outcome,
        }
        await get_store().finish_delivery(delivery_id, result)
        return result

    except ValueError as e:
        await get_store().finish_delivery(delivery_id)
        raise HTTPException(status_code=500, detail="Expense workflow failed") from e
    except Exception as e:
        await get_store().finish_delivery(delivery_id)
        logger.error(
            "Workflow failure for message %s: %s", message_id, type(e).__name__
        )
        raise HTTPException(status_code=500, detail="Expense workflow failed") from e


# Main execution on port 8080
if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    logger.info("Starting ambient expense agent on port %d...", port)
    uvicorn.run(app, host="0.0.0.0", port=port)
