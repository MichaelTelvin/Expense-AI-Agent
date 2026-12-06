"""Server-owned configuration; model selection never comes from request input."""

import math
import os
from typing import Final

from dotenv import load_dotenv

load_dotenv()
DEFAULT_MODEL: Final[str] = "gemini-3.1-flash-lite"


def parse_threshold(value: str) -> float:
    threshold = float(value)
    if not math.isfinite(threshold) or not 0 < threshold <= 1_000_000_000_000:
        raise ValueError("APPROVAL_THRESHOLD must be finite, positive and at most 1e12")
    return threshold


APPROVAL_THRESHOLD: Final[float] = parse_threshold(
    os.getenv("APPROVAL_THRESHOLD", "100")
)
MODEL: Final[str] = os.getenv("EXPENSE_MODEL", DEFAULT_MODEL)


def build_model(prefix: str = "EXPENSE"):
    """Use native Gemini or ADK's LiteLLM adapter for provider-qualified models.

    Judges may independently select EVAL_JUDGE_MODEL/BACKEND/API_BASE. An unset
    judge option inherits the expense option. Credentials use provider-standard
    environment variables and are never passed through workflow state.
    """

    def option(suffix, default):
        return os.getenv(f"{prefix}_{suffix}", os.getenv(f"EXPENSE_{suffix}", default))

    backend = option("MODEL_BACKEND", "gemini").strip().lower()
    model = option("MODEL", DEFAULT_MODEL).strip()
    if not model:
        raise ValueError(f"{prefix}_MODEL must not be empty")
    if backend == "gemini":
        return model
    if backend == "litellm":
        from google.adk.models.lite_llm import LiteLlm

        options = {"timeout": 60, "num_retries": 2}
        if api_base := option("MODEL_API_BASE", "").strip():
            options["api_base"] = api_base
        return LiteLlm(model=model, **options)
    raise ValueError(f"{prefix}_MODEL_BACKEND must be gemini or litellm")
