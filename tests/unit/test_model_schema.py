"""Transport schemas preserve strict runtime validation across provider adapters."""

from google.adk.models.llm_request import LlmRequest
from google.genai import types

from expense_agent.agent import configure_risk_schema, risk_reviewer
from expense_agent.schemas import RiskAssessment


def test_native_json_schema_avoids_legacy_schema_protobuf(monkeypatch):
    monkeypatch.setattr(risk_reviewer, "model", "gemini-test")
    request = LlmRequest(
        config=types.GenerateContentConfig(response_schema=RiskAssessment)
    )
    configure_risk_schema(None, request)
    assert request.config.response_schema is None
    assert request.config.response_json_schema["additionalProperties"] is False


def test_litellm_keeps_its_provider_schema_conversion(monkeypatch):
    from google.adk.models.lite_llm import LiteLlm

    monkeypatch.setattr(risk_reviewer, "model", LiteLlm(model="openai/synthetic"))
    request = LlmRequest(
        config=types.GenerateContentConfig(response_schema=RiskAssessment)
    )
    configure_risk_schema(None, request)
    assert request.config.response_schema is RiskAssessment
    assert request.config.response_json_schema is None
