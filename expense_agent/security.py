"""Authenticated request identity, separate from model arguments/session state."""

import contextlib
import hashlib
import hmac
import json
import os
from contextvars import ContextVar
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


@dataclass(frozen=True)
class Manager:
    identity: str
    subscriptions: frozenset[str]


class ManagerCredential(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    identity: str = Field(min_length=1, max_length=200)
    token_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    subscriptions: list[str] = Field(min_length=1)


_decision_actor: ContextVar[tuple[Manager, str] | None] = ContextVar(
    "decision_actor", default=None
)


def authenticate_manager(token: str) -> Manager:
    configured = TypeAdapter(list[ManagerCredential]).validate_python(
        json.loads(os.getenv("EXPENSE_MANAGER_CREDENTIALS", "[]"))
    )
    if len(token) < 32:
        raise PermissionError("Invalid manager credentials")
    digest = hashlib.sha256(token.encode()).hexdigest()
    for credential in configured:
        if hmac.compare_digest(digest, credential.token_sha256):
            return Manager(credential.identity, frozenset(credential.subscriptions))
    raise PermissionError("Invalid manager credentials")


@contextlib.contextmanager
def manager_decision(manager: Manager, expense_id: str):
    """Only trusted server/test code may establish this request-scoped identity."""
    token = _decision_actor.set((manager, expense_id))
    try:
        yield
    finally:
        _decision_actor.reset(token)


def require_manager(expense_id: str, subscription: str) -> Manager:
    actor = _decision_actor.get()
    if actor is None or actor[1] != expense_id:
        raise PermissionError("Authenticated expense-specific manager context required")
    manager = actor[0]
    if subscription not in manager.subscriptions:
        raise PermissionError("Manager is not authorized for this subscription")
    return manager
