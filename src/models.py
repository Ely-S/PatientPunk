"""Pydantic models for validating LLM responses."""
from typing import Literal

from pydantic import BaseModel, Field, StrictBool, ValidationInfo, field_validator


class SideEffectReport(BaseModel):
    """One side effect and its explicitly reported severity, when stated."""

    effect: str  # the author's words for the side effect, e.g. "insomnia"
    severity: Literal[
        "mild",
        "moderate",
        "severe",
        "life_threatening",
    ] | None = None


class ClassificationResult(BaseModel):
    """Validated sentiment classification from LLM."""
    sentiment: Literal["positive", "negative", "mixed", "neutral"]
    signal: Literal["strong", "moderate", "weak", "n/a"]
    personal_use: StrictBool = False
    side_effects: list[SideEffectReport] = Field(default_factory=list)
    # Why a negative report is negative; None for every other sentiment.
    negative_reason: Literal["harm", "no_effect", "unclear"] | None = Field(default=None, validate_default=True)

    @field_validator("negative_reason", mode="before")
    @classmethod
    def _only_for_negatives(cls, value: object, info: ValidationInfo) -> object:
        """A stray reason on another sentiment is dropped, and a negative without one is "unclear",
        so this field alone never costs a report its classification. A listed side effect is harm."""
        if info.data.get("sentiment") != "negative":
            return None
        if info.data.get("side_effects"):
            return "harm"
        return value if value in ("harm", "no_effect") else "unclear"
