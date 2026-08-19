# JobAutoFill — Module-wise Architecture Breakdown

This document provides the technical design, data contracts, and operational flow for each module in the JobAutoFill platform.

---

## 1. System Architecture Overview

JobAutoFill is designed around a **unidirectional data pipeline** that separates form comprehension (non-interactive and interactive LLM processes) from web page interaction (Playwright automation).

```
   [Job URL]
       │
       ▼
┌──────────────┐
│  Playwright  │ ◄─── Launches browser, navigates to application form page
└──────┬───────┘
       │
       ▼
┌──────────────┐
│  Extractor   │ ◄─── Parses DOM (inputs, select, textarea, options)
└──────┬───────┘      [Playwright Only - No LLM]
       │
       ├────────────── FormSchema (Pydantic Schema)
       ▼
┌──────────────┐
│    Mapper    │ ◄─── Pairs FormSchema with ApplicantProfile & Preferences
└──────┬───────┘      [Gemini 3.5 Flash Lite - LLM Call #1]
       │
       ├────────────── MappingResult (Pydantic Schema)
       ▼
┌──────────────┐
│    Filler    │ ◄─── Fills confident fields back into the active browser DOM
└──────┬───────┘      [Playwright Only - No LLM]
       │
       ├────────────── Unmapped / Low-confidence Fields
       ▼
┌──────────────┐
│   Drafter    │ ◄─── Generates custom paragraphs for open-ended questions
└──────┬───────┘      [Gemini 3.5 Flash - LLM Call #2]
       │
       ▼
┌──────────────┐
│ Review Gate  │ ◄─── Halts page, displays filling report, hands control to user
└──────────────┘      [Console Interface & Browser Window Stay Active]
```

---

## 2. Shared Data Contracts (Schemas)

All data exchanged between modules is strictly typed using Pydantic models to ensure decoupled execution and simple testing.

### 2.1 Form Extraction Contract (`src/schemas/form.py`)
```python
from pydantic import BaseModel, Field
from typing import Optional, List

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
```

### 2.2 LLM Mapping Contract (`src/schemas/mapping.py`)
```python
from pydantic import BaseModel, Field
from typing import Optional, List

class FieldMapping(BaseModel):
    field_id: str = Field(..., description="Corresponds exactly to FormField.id")
    value: Optional[str] = Field(None, description="Value extracted from profile.json to fill in the field")
    confident: bool = Field(..., description="False if field is ambiguous, requires drafting, or matches preferences.never_guess")
    reason: Optional[str] = Field(None, description="Explanation for low confidence or why a value was skipped/selected")

class MappingResult(BaseModel):
    mappings: List[FieldMapping]
```

---

## 3. Module Specifications

### 3.1 Extractor Module (`src/services/extractor.py`)
*   **Responsibility**: Scan the page for interactive inputs, clean up labels, group radios, and build a `FormSchema`.
*   **Aesthetic/Technical Choice**: JS evaluation is preferred over parsing raw HTML strings. Raw HTML lacks runtime properties (computed visibility, dynamic options, standard labels parent matching).
*   **Grouping Rules**:
    *   Find all `input`, `select`, `textarea` tags.
    *   Filter out `type="hidden"`, `display: none`, and invisible components.
    *   Group elements of `type="radio"` or `type="checkbox"` with identical `name` properties under a single `FormField` representation. Collect their values/labels into the `options` field.

### 3.2 Mapper Module (`src/services/mapper.py`)
*   **Responsibility**: Take `FormSchema`, `profile.json`, and `preferences.json` and generate `MappingResult`.
*   **LLM Model**: `gemini-3.5-flash-lite`.
*   **Strict Rules Enforcement**:
    *   If a field label matches any string/category in `preferences.application_rules.never_guess`, `confident` must be set to `false`.
    *   If there is no logical match in `profile.json` for a required field, set `confident = false`.
*   **Prompt Boundary**:
    *   Send a compact schema to the LLM: field id, tag, type, label, required, and choice labels/values.
    *   Do not send browser selectors to the LLM; selectors are only for deterministic filler code.
*   **Post-LLM Safety Normalization**:
    *   Ignore mappings for unknown field ids.
    *   Add missing fields back as `confident = false`.
    *   Downgrade invalid choice values to `confident = false`.
    *   Downgrade file uploads until explicit file handling exists.

### 3.3 Filler Module (`src/services/filler.py`)
*   **Responsibility**: Receive `MappingResult` and execute deterministic page commands.
*   **Browser Control**: Playwright automation.
*   **Handling Logic**:
    *   `confident == True`: Fill the element (`page.fill`, `page.select_option`, or `page.check`).
    *   `confident == False`: Skip element (do not input anything). Keep reference of skipped fields.
*   **Safety Boundary**:
    *   Never call `submit`, click buttons, press Enter to submit, or interact with submit/reset/button inputs.
    *   File uploads remain skipped until explicit resume-file handling is designed.
    *   Return a `FillResult` report with filled/skipped/failed counts for the review gate.

### 3.4 Drafter Module (`src/services/drafter.py`)
*   **Responsibility**: Batch-compile all unmapped or low-confidence questions (`confident == False`) and generate tailored answers.
*   **LLM Model**: `gemini-3.5-flash` (higher quality writing).
*   **Input Context**: Job description page text, profile summary/experience, and default answers.
*   **Output**: Map of `field_id -> drafted_text`. Fills these draft answers into the browser but visually Highlights them (e.g. yellow background or terminal warnings) for review.

### 3.5 Review Gate Module (`src/services/gatekeeper.py`)
*   **Responsibility**: Stop execution, display execution report, and hand over control to the user.
*   **Safeguard**: Explicitly raises an error and halts script if any programmatic form submit is attempted.
*   **User CLI Dashboard**:
    *   Success: 12 fields filled.
    *   Pending Review: 2 fields drafted (Why this role, Salary expectations).
    *   Action Needed: Please review the browser window, complete manual steps, and click Apply manually.

---

## 4. Scalability and Future Expansion
1.  **Multiple ATS Drivers**: Workday, Greenhouse, and Lever have distinct layout structures. We can create abstract classes `BaseExtractor` and `BaseFiller` to specialize automation steps per provider if simple selectors fail.
2.  **Schema Caching**: Mappings can be cached under `docs/cache/` (mapping `FormSchema` hash -> `FieldMapping`). Repeat applications on Greenhouse can bypass LLM call #1 if the layout is identical.
