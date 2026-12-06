from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ExpenseReport(BaseModel):
    """Normalized expense report extracted from Pub/Sub or JSON payload."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    amount: float = Field(
        ...,
        ge=0,
        le=1_000_000_000_000,
        allow_inf_nan=False,
        description="Expense amount in USD",
    )
    submitter: str = Field(
        ..., max_length=320, description="Name or identifier of the submitter"
    )
    category: str = Field(
        ...,
        max_length=200,
        description="Expense category (e.g. travel, meals, supplies)",
    )
    description: str = Field(
        ..., max_length=10000, description="Description or business justification"
    )
    date: str = Field(
        ...,
        max_length=64,
        description="Date of expense occurrence (YYYY-MM-DD or ISO format)",
    )
    redacted_categories: list[str] = Field(
        default_factory=list,
        description="Categories of personal data redacted (e.g. SSN, CREDIT_CARD)",
    )
    security_flag: bool = Field(
        default=False,
        description="Flagged as a security event (e.g. prompt injection attempt)",
    )


class RiskAssessment(BaseModel):
    """Structured risk review produced by the LLM for expenses exceeding threshold."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    risk_level: Literal["LOW", "MEDIUM", "HIGH"] = Field(
        ..., description="Assessed risk level"
    )
    risk_factors: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="Key risk factors, anomalies, or compliance considerations found",
    )
    alert_summary: str = Field(
        ...,
        max_length=4000,
        description="Concise summary alert to present to the human decision-maker",
    )


class ApprovalDecision(BaseModel):
    """Expected schema for human input on resumption."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    decision: Literal["approved", "rejected"] = Field(
        ..., description="Manager decision: 'approved' or 'rejected'"
    )
    notes: str | None = Field(
        default=None,
        max_length=2000,
        description="Optional manager feedback or justification",
    )


class ExpenseOutcome(BaseModel):
    """Final recorded outcome for the expense."""

    expense: ExpenseReport
    status: Literal["AUTO_APPROVED", "APPROVED", "REJECTED"]
    decision_by: Literal["SYSTEM_AUTO_APPROVE", "HUMAN_MANAGER"]
    reason: str
    timestamp: str
    risk_assessment: RiskAssessment | None = None
    security_event: bool = Field(
        default=False,
        description="Indicates whether this expense triggered a security event",
    )
    redacted_categories: list[str] = Field(
        default_factory=list,
        description="Categories of PII redacted from the expense description",
    )
