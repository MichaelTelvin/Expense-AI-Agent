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

"""Process-wide ADK session/artifact services shared by every serving surface.

Registered under ``shared://`` so the ADK web routes, the A2A path, and the
reasoning_engine adapter share one instance: a session created on any surface
is visible to the others.
"""

from __future__ import annotations

import functools
import os

from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.adk.cli.service_registry import get_service_registry
from google.adk.cli.utils.service_factory import create_session_service_from_options

SESSION_SERVICE_URI = "shared://session"
ARTIFACT_SERVICE_URI = "shared://artifact"

_AGENT_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


@functools.cache
def get_session_service():
    """Process-wide session service shared across every serving surface."""
    if uri := os.environ.get("SESSION_SERVICE_URI"):
        if os.getenv("K_SERVICE") and not uri.startswith("postgresql+asyncpg://"):
            raise ValueError("Cloud Run requires persistent PostgreSQL session storage")
        if uri.startswith("postgresql+asyncpg://"):
            return database_session_service(uri)
        return create_session_service_from_options(
            base_dir=_AGENT_DIR, session_service_uri=uri
        )
    if agent_engine_id := os.environ.get("GOOGLE_CLOUD_AGENT_ENGINE_ID"):
        from google.adk.sessions.vertex_ai_session_service import VertexAiSessionService

        return VertexAiSessionService(
            project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
            # Runtime-injected agent-engine region, not GOOGLE_CLOUD_LOCATION
            # (configured independently for model inference).
            location=os.environ.get("GOOGLE_CLOUD_AGENT_ENGINE_LOCATION")
            or os.environ.get("GOOGLE_CLOUD_LOCATION"),
            agent_engine_id=agent_engine_id,
        )
    uri = os.environ.get("EXPENSE_DATABASE_URL")
    if not uri:
        raise RuntimeError("Configure EXPENSE_DATABASE_URL for persistent sessions")
    if os.getenv("K_SERVICE") and not uri.startswith("postgresql+asyncpg://"):
        raise ValueError("Cloud Run requires persistent PostgreSQL session storage")
    return database_session_service(uri)


def database_session_service(uri):
    from google.adk.sessions import DatabaseSessionService
    from sqlalchemy.pool import NullPool

    options = {"pool_pre_ping": True, "hide_parameters": True}
    if os.getenv("EXPENSE_DB_DISABLE_POOL") == "1":
        options["poolclass"] = NullPool
    elif uri.startswith("postgresql+"):
        options.update(pool_size=5, max_overflow=0, pool_timeout=10)
    return DatabaseSessionService(db_url=uri, **options)


@functools.cache
def get_artifact_service():
    """Process-wide artifact service: GCS when a bucket is set, else in-memory."""
    if bucket := os.environ.get("LOGS_BUCKET_NAME"):
        return GcsArtifactService(bucket_name=bucket)
    return InMemoryArtifactService()


_registry = get_service_registry()
_registry.register_session_service("shared", lambda uri, **kw: get_session_service())
_registry.register_artifact_service("shared", lambda uri, **kw: get_artifact_service())
