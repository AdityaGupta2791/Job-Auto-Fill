import json
import logging
import os
from typing import Any, Mapping, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types

from src.schemas.form import FormField, FormSchema
from src.schemas.mapping import FieldMapping, MappingResult

logger = logging.getLogger(__name__)

DEFAULT_MAPPER_MODEL = "gemini-3.5-flash-lite"
MAPPER_MODEL_ENV = "JOB_AUTOFILL_MAPPER_MODEL"

MAPPER_SYSTEM_INSTRUCTION = """
You map job application form fields to an applicant profile.
Return JSON only. Never invent missing information. Never submit applications.
If a field is ambiguous, sensitive, open-ended, or listed in never_guess rules,
set confident=false, value=null, and explain why in reason.
"""


def build_mapping_prompt(
    form_schema: FormSchema,
    profile: Mapping[str, Any],
    preferences: Optional[Mapping[str, Any]] = None,
) -> str:
    """Build the compact prompt used for the single mapper LLM call."""
    payload = {
        "applicant_profile": profile,
        "application_preferences": preferences or {},
        "form_schema": _schema_for_prompt(form_schema),
        "rules": [
            "Return one mapping for every form_schema.fields item.",
            "field_id must exactly match the input field id.",
            "For select, radio, and checkbox fields, use the exact option value when confident.",
            "For text inputs and textareas, use only values present in the profile/preferences.",
            "For file upload fields, set confident=false unless an explicit file path is provided.",
            "For custom writing questions, salary, notice period, work authorization, visa, sponsorship, government ID, demographics, or references, set confident=false unless explicitly safe in the profile.",
            "If unsure, mark confident=false instead of guessing.",
        ],
    }

    return json.dumps(payload, ensure_ascii=False, indent=2)


def map_form_fields(
    form_schema: FormSchema,
    profile: Mapping[str, Any],
    preferences: Optional[Mapping[str, Any]] = None,
    *,
    client: Optional[genai.Client] = None,
    model: Optional[str] = None,
) -> MappingResult:
    """
    Map extracted form fields to applicant data with one structured Gemini call.

    The returned result is normalized so downstream filler code only receives
    known field IDs and unsafe/invalid mappings are downgraded to review.
    """
    load_dotenv()

    selected_model = model or os.getenv(MAPPER_MODEL_ENV) or DEFAULT_MAPPER_MODEL
    prompt = build_mapping_prompt(form_schema, profile, preferences)
    gemini_client = client or genai.Client()

    logger.info("Mapping %s fields with model %s", len(form_schema.fields), selected_model)
    response_text = _generate_mapping_json(gemini_client, selected_model, prompt)
    result = parse_mapping_result(response_text)
    return normalize_mapping_result(result, form_schema)


def parse_mapping_result(response_text: str) -> MappingResult:
    """Parse the structured LLM response into the mapper contract."""
    return MappingResult.model_validate_json(_strip_json_fence(response_text))


def normalize_mapping_result(result: MappingResult, form_schema: FormSchema) -> MappingResult:
    """
    Keep mapper output aligned with the extracted schema and fail closed.

    Unknown field IDs are ignored. Missing or invalid mappings are returned as
    low-confidence fields so the review gate can surface them later.
    """
    fields_by_id = {field.id: field for field in form_schema.fields}
    mappings_by_id: dict[str, FieldMapping] = {}

    for mapping in result.mappings:
        if mapping.field_id not in fields_by_id:
            logger.warning("Ignoring mapping for unknown field id: %s", mapping.field_id)
            continue
        if mapping.field_id not in mappings_by_id:
            mappings_by_id[mapping.field_id] = mapping

    normalized = []
    for field in form_schema.fields:
        mapping = mappings_by_id.get(field.id)
        if mapping is None:
            normalized.append(
                FieldMapping(
                    field_id=field.id,
                    value=None,
                    confident=False,
                    reason="Mapper did not return this field.",
                )
            )
            continue

        normalized.append(_validate_mapping_for_field(field, mapping))

    return MappingResult(mappings=normalized)


def _generate_mapping_json(client: genai.Client, model: str, prompt: str) -> str:
    if hasattr(client, "interactions"):
        interaction = client.interactions.create(
            model=model,
            input=prompt,
            system_instruction=MAPPER_SYSTEM_INSTRUCTION,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": MappingResult.model_json_schema(),
            },
            store=False,
        )
        return interaction.output_text

    response = client.models.generate_content(
        model=model,
        contents=f"{MAPPER_SYSTEM_INSTRUCTION}\n\n{prompt}",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=MappingResult,
        ),
    )
    return response.text


def _schema_for_prompt(form_schema: FormSchema) -> dict[str, Any]:
    fields = []
    for field in form_schema.fields:
        field_payload: dict[str, Any] = {
            "id": field.id,
            "tag": field.tag,
            "type": field.type,
            "label": field.label,
            "required": field.required,
        }

        if field.options:
            field_payload["options"] = [
                {"label": option.label, "value": option.value}
                for option in field.options
            ]

        fields.append(field_payload)

    return {"fields": fields}


def _validate_mapping_for_field(field: FormField, mapping: FieldMapping) -> FieldMapping:
    value = _clean_value(mapping.value)

    if field.type == "file":
        return _downgrade_mapping(
            mapping,
            "File upload requires explicit file handling and review.",
        )

    if mapping.confident and value is None:
        return _downgrade_mapping(mapping, "Confident mapping had no value.")

    if mapping.confident and field.options:
        option_value = _match_option_value(field, value)
        if option_value is None:
            return _downgrade_mapping(
                mapping,
                "Mapped value did not match one of the available options.",
            )
        value = option_value

    return mapping.model_copy(update={"value": value})


def _match_option_value(field: FormField, value: Optional[str]) -> Optional[str]:
    if value is None or not field.options:
        return None

    normalized_value = value.strip().casefold()
    for option in field.options:
        candidates = [option.value, option.label]
        for candidate in candidates:
            if candidate is not None and str(candidate).strip().casefold() == normalized_value:
                return str(option.value or option.label)

    return None


def _clean_value(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None

    cleaned = str(value).strip()
    return cleaned or None


def _downgrade_mapping(mapping: FieldMapping, reason: str) -> FieldMapping:
    full_reason = reason if not mapping.reason else f"{reason} {mapping.reason}"
    return mapping.model_copy(update={"value": None, "confident": False, "reason": full_reason})


def _strip_json_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped

    lines = stripped.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]

    return "\n".join(lines).strip()
