"""Use isolated storage for tests; never inherit a production database URL."""

import os
import tempfile
from pathlib import Path

import pytest_asyncio

# Existing tests exercise trusted ADK routes; production defaults are tested separately.
os.environ["ENABLE_TRUSTED_INTERFACES"] = "1"

_storage = tempfile.TemporaryDirectory(prefix="expense-security-tests-")
os.environ["EXPENSE_DB_DISABLE_POOL"] = "1"
os.environ["EXPENSE_DATABASE_URL"] = os.getenv(
    "EXPENSE_TEST_DATABASE_URL",
    f"sqlite+aiosqlite:///{Path(_storage.name) / 'expenses.sqlite3'}",
)

from expense_agent.database import get_store  # noqa: E402


@pytest_asyncio.fixture(autouse=True)
async def initialized_database():
    await get_store().initialize()
