"""Transactional decision ledger. PostgreSQL in production; SQLite for tests."""

import datetime
import functools
import os
import uuid

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    MetaData,
    String,
    Table,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from expense_agent.schemas import ExpenseOutcome, ExpenseReport, RiskAssessment

metadata = MetaData()
deliveries = Table(
    "expense_deliveries",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("fingerprint", String(64), nullable=False),
    Column("status", String(16), nullable=False),
    Column("response", JSON),
    CheckConstraint("status IN ('PROCESSING', 'COMPLETED', 'FAILED')"),
)

expenses = Table(
    "expense_records",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("app_name", String(128), nullable=False),
    Column("user_id", String(512), nullable=False),
    Column("session_id", String(128), nullable=False),
    Column("expense", JSON, nullable=False),
    Column("risk", JSON),
    Column("status", String(16), nullable=False),
    CheckConstraint("status IN ('PROCESSING', 'PENDING', 'DECIDED')"),
)
decisions = Table(
    "expense_decisions",
    metadata,
    Column(
        "expense_id", String(36), ForeignKey("expense_records.id"), primary_key=True
    ),
    Column("actor", String(200), nullable=False),
    Column("outcome", JSON, nullable=False),
)


class DeliveryUnfinished(RuntimeError):
    """An earlier delivery cannot safely be replayed automatically."""


class DecisionConflict(ValueError):
    """A conflicting decision or missing pending approval."""


class Store:
    def __init__(self, url):
        if not url.startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
            raise ValueError(
                "Use postgresql+asyncpg for production or sqlite+aiosqlite for tests"
            )
        if os.getenv("K_SERVICE") and not url.startswith("postgresql+asyncpg://"):
            raise ValueError("Cloud Run requires persistent PostgreSQL storage")
        options = {"pool_pre_ping": True, "hide_parameters": True}
        if os.getenv("EXPENSE_DB_DISABLE_POOL") == "1":
            options["poolclass"] = NullPool
        elif url.startswith("postgresql+"):
            options.update(pool_size=5, max_overflow=0, pool_timeout=10)
        if url.startswith("postgresql+"):
            options["connect_args"] = {
                "timeout": 10,
                "server_settings": {"statement_timeout": "15000"},
            }
        self.engine = create_async_engine(url, **options)

    async def initialize(self):
        """Initial schema migration; run before serving, not per decision."""
        async with self.engine.begin() as conn:
            if self.engine.dialect.name == "postgresql":
                await conn.execute(text("SELECT pg_advisory_xact_lock(735184902)"))
            await conn.run_sync(metadata.create_all)
            if self.engine.dialect.name == "sqlite":
                for operation in ("UPDATE", "DELETE"):
                    await conn.execute(
                        text(
                            f"CREATE TRIGGER IF NOT EXISTS immutable_decisions_{operation.lower()} "
                            f"BEFORE {operation} ON expense_decisions BEGIN "
                            "SELECT RAISE(ABORT, 'Decision audit records are immutable'); END"
                        )
                    )
            else:
                await conn.execute(
                    text("""
                    CREATE OR REPLACE FUNCTION forbid_expense_audit_mutation() RETURNS trigger
                    LANGUAGE plpgsql AS $$ BEGIN
                      RAISE EXCEPTION 'Decision audit records are immutable';
                    END $$
                """)
                )
                await conn.execute(
                    text(
                        "DROP TRIGGER IF EXISTS immutable_decisions ON expense_decisions"
                    )
                )
                await conn.execute(
                    text("""
                    CREATE TRIGGER immutable_decisions BEFORE UPDATE OR DELETE ON expense_decisions
                    FOR EACH ROW EXECUTE FUNCTION forbid_expense_audit_mutation()
                """)
                )
                await conn.execute(
                    text(
                        "DROP TRIGGER IF EXISTS immutable_decisions_truncate ON expense_decisions"
                    )
                )
                await conn.execute(
                    text("""
                    CREATE TRIGGER immutable_decisions_truncate BEFORE TRUNCATE ON expense_decisions
                    FOR EACH STATEMENT EXECUTE FUNCTION forbid_expense_audit_mutation()
                """)
                )

    async def claim_delivery(self, delivery_id, fingerprint):
        """Deduplicate deliveries across workers before starting a workflow.

        Unfinished deliveries require reconciliation: replaying a workflow after
        an ambiguous crash could duplicate an expense or a decision.
        """
        if self.engine.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as inbox_insert
        else:
            from sqlalchemy.dialects.sqlite import insert as inbox_insert
        async with self.engine.begin() as conn:
            result = await conn.execute(
                inbox_insert(deliveries)
                .values(id=delivery_id, fingerprint=fingerprint, status="PROCESSING")
                .on_conflict_do_nothing(index_elements=[deliveries.c.id])
            )
            if result.rowcount == 1:
                return None
            row = (
                (
                    await conn.execute(
                        select(deliveries).where(deliveries.c.id == delivery_id)
                    )
                )
                .mappings()
                .one()
            )
            if row["fingerprint"] != fingerprint:
                raise DecisionConflict("Delivery ID reused with different expense data")
            if row["status"] != "COMPLETED":
                raise DeliveryUnfinished(
                    "Delivery is processing or requires reconciliation"
                )
            return row["response"]

    async def finish_delivery(self, delivery_id, response=None):
        async with self.engine.begin() as conn:
            await conn.execute(
                update(deliveries)
                .where(
                    deliveries.c.id == delivery_id, deliveries.c.status == "PROCESSING"
                )
                .values(
                    status="COMPLETED" if response is not None else "FAILED",
                    response=response,
                )
            )

    async def create_expense(self, expense, *, app_name, user_id, session_id):
        expense = ExpenseReport.model_validate(expense)
        expense_id = str(uuid.uuid4())
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(expenses).values(
                    id=expense_id,
                    app_name=app_name,
                    user_id=user_id,
                    session_id=session_id,
                    expense=expense.model_dump(),
                    status="PROCESSING",
                )
            )
        return expense_id

    async def get(self, expense_id):
        async with self.engine.connect() as conn:
            row = (
                (
                    await conn.execute(
                        select(expenses).where(expenses.c.id == expense_id)
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise LookupError("Expense not found")
            decision = (
                (
                    await conn.execute(
                        select(decisions).where(decisions.c.expense_id == expense_id)
                    )
                )
                .mappings()
                .first()
            )
            return dict(row) | {"decision": dict(decision) if decision else None}

    async def mark_pending(self, expense_id, risk):
        risk = RiskAssessment.model_validate(risk)
        async with self.engine.begin() as conn:
            result = await conn.execute(
                update(expenses)
                .where(
                    expenses.c.id == expense_id,
                    expenses.c.status == "PROCESSING",
                )
                .values(status="PENDING", risk=risk.model_dump())
            )
            if result.rowcount != 1:
                raise DecisionConflict("Expense is not awaiting review")

    async def record(
        self,
        expense_id,
        *,
        actor,
        status,
        reason,
        expected_status,
        user_id,
        session_id,
        app_name,
    ):
        """A compare-and-set plus unique audit key serializes competing decisions."""
        async with self.engine.begin() as conn:
            row = (
                (
                    await conn.execute(
                        select(expenses).where(expenses.c.id == expense_id)
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise LookupError("Expense not found")
            if (row["app_name"], row["user_id"], row["session_id"]) != (
                app_name,
                user_id,
                session_id,
            ):
                raise PermissionError(
                    "Expense does not belong to this workflow session"
                )
            required_stage = "PROCESSING" if status == "AUTO_APPROVED" else "PENDING"
            if expected_status != required_stage:
                raise PermissionError(
                    "Decision cannot bypass the required approval stage"
                )
            if status != "AUTO_APPROVED":
                from expense_agent.security import require_manager

                manager = require_manager(expense_id, row["user_id"])
                if manager.identity != actor:
                    raise PermissionError(
                        "Decision actor does not match authenticated manager"
                    )
            existing = (
                (
                    await conn.execute(
                        select(decisions).where(decisions.c.expense_id == expense_id)
                    )
                )
                .mappings()
                .first()
            )
            if existing:
                saved = existing["outcome"]
                if (
                    existing["actor"] == actor
                    and saved["status"] == status
                    and saved["reason"] == reason
                ):
                    return saved
                raise DecisionConflict("An immutable decision already exists")
            expense = ExpenseReport.model_validate(row["expense"])
            from expense_agent.config import APPROVAL_THRESHOLD

            if status == "AUTO_APPROVED" and (
                expense.amount >= APPROVAL_THRESHOLD
                or expense.security_flag
                or actor != "SYSTEM_AUTO_APPROVE"
            ):
                raise PermissionError("This expense requires a manager decision")
            outcome = ExpenseOutcome(
                expense=expense,
                status=status,
                decision_by="SYSTEM_AUTO_APPROVE"
                if status == "AUTO_APPROVED"
                else "HUMAN_MANAGER",
                reason=reason,
                timestamp=datetime.datetime.now(datetime.UTC).isoformat(),
                risk_assessment=RiskAssessment.model_validate(row["risk"])
                if row["risk"]
                else None,
                security_event=expense.security_flag,
                redacted_categories=expense.redacted_categories,
            ).model_dump()
            result = await conn.execute(
                update(expenses)
                .where(
                    expenses.c.id == expense_id,
                    expenses.c.status == expected_status,
                )
                .values(status="DECIDED")
            )
            if result.rowcount != 1:
                raise DecisionConflict("Expense is not pending or another decision won")
            await conn.execute(
                insert(decisions).values(
                    expense_id=expense_id, actor=actor, outcome=outcome
                )
            )
            return outcome


@functools.cache
def store_for_url(url):
    return Store(url)


def get_store():
    url = os.environ.get("EXPENSE_DATABASE_URL")
    if not url:
        raise RuntimeError(
            "EXPENSE_DATABASE_URL must point to persistent PostgreSQL storage"
        )
    return store_for_url(url)
