from pydantic import BaseModel, Field
from typing import Optional, List

class FieldMapping(BaseModel):
    field_id: str = Field(..., description="Corresponds exactly to FormField.id")
    value: Optional[str] = Field(None, description="Value extracted from profile.json to fill in the field")
    confident: bool = Field(..., description="False if field is ambiguous, requires drafting, or matches preferences.never_guess")
    reason: Optional[str] = Field(None, description="Explanation for low confidence or why a value was selected/skipped")

class MappingResult(BaseModel):
    mappings: List[FieldMapping]
