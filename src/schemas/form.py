from typing import Optional, List

from pydantic import BaseModel, Field


class FieldOption(BaseModel):
    label: str = Field(..., description="Human-readable option label shown on the page")
    value: Optional[str] = Field(None, description="Browser value for select/radio/checkbox option")
    selector: Optional[str] = Field(None, description="CSS selector for radio/checkbox options")


class FormField(BaseModel):
    id: str = Field(..., description="Stable field identifier used by the mapper")
    selector: str = Field(..., description="CSS selector used by the filler to locate the field")
    name: Optional[str] = Field(None, description="HTML name attribute when available")
    tag: str = Field(..., description="HTML tag: 'input', 'select', 'textarea'")
    type: str = Field("text", description="HTML input type attribute (e.g. email, tel, file, radio, checkbox)")
    label: str = Field(..., description="Clean, human-readable text label associated with the field")
    required: bool = Field(False, description="Whether the field is marked as mandatory")
    options: Optional[List[FieldOption]] = Field(None, description="Available choices for selects or radio/checkbox groups")


class FormSchema(BaseModel):
    fields: List[FormField]
