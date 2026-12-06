"""Initialize the ledger and ADK session schemas using a migration identity."""

import asyncio

from dotenv import load_dotenv

load_dotenv()

from app.app_utils.services import get_session_service  # noqa: E402
from expense_agent.database import get_store  # noqa: E402


async def initialize():
    store = get_store()
    sessions = get_session_service()
    try:
        await store.initialize()
        await sessions.list_sessions(app_name="app", user_id="__schema_init__")
    finally:
        await store.engine.dispose()
        await sessions.close()


if __name__ == "__main__":
    asyncio.run(initialize())
