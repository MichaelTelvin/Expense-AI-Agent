"""Provider selection and configuration must fail closed without network calls."""

import pytest
from pydantic import ValidationError

from expense_agent import config
from expense_agent.schemas import ExpenseReport, RiskAssessment


def test_native_model_default(monkeypatch):
    monkeypatch.delenv("EXPENSE_MODEL_BACKEND", raising=False)
    monkeypatch.delenv("EXPENSE_MODEL", raising=False)
    assert config.build_model() == config.DEFAULT_MODEL


def test_litellm_model_and_endpoint(monkeypatch):
    monkeypatch.setenv("EXPENSE_MODEL_BACKEND", "litellm")
    monkeypatch.setenv("EXPENSE_MODEL", "openai/local-model")
    monkeypatch.setenv("EXPENSE_MODEL_API_BASE", "http://localhost:11434/v1")
    model = config.build_model()
    assert model.model == "openai/local-model"
    assert model._additional_args["api_base"] == "http://localhost:11434/v1"


@pytest.mark.parametrize(
    "backend,model", [("unknown", "x"), ("gemini", ""), ("litellm", "")]
)
def test_invalid_model_configuration(monkeypatch, backend, model):
    monkeypatch.setenv("EXPENSE_MODEL_BACKEND", backend)
    monkeypatch.setenv("EXPENSE_MODEL", model)
    with pytest.raises(ValueError):
        config.build_model()


@pytest.mark.parametrize("threshold", ["nan", "inf", "-1", "0", "invalid"])
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        config.parse_threshold(threshold)


def test_expense_text_is_bounded():
    with pytest.raises(ValidationError):
        ExpenseReport(
            amount=1,
            submitter="x",
            category="x",
            description="x" * 10001,
            date="2026-01-01",
        )


def test_risk_contract_rejects_extra_fields():
    with pytest.raises(ValidationError):
        RiskAssessment(risk_level="LOW", alert_summary="ok", decision="approved")
