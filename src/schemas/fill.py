from typing import Literal, Optional

from pydantic import BaseModel, Field


FillStatus = Literal["filled", "skipped", "failed"]


class FieldFillResult(BaseModel):
    field_id: str = Field(..., description="Corresponds exactly to FormField.id")
    label: str = Field(..., description="Human-readable field label")
    status: FillStatus = Field(..., description="Outcome of the deterministic fill attempt")
    reason: Optional[str] = Field(None, description="Skip or failure reason when relevant")


class FillResult(BaseModel):
    filled_count: int = Field(0, description="Number of fields successfully filled")
    skipped_count: int = Field(0, description="Number of fields intentionally skipped")
    failed_count: int = Field(0, description="Number of fields attempted but not filled")
    fields: list[FieldFillResult] = Field(default_factory=list)
