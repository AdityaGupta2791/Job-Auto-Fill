import logging
from typing import Optional

from playwright.async_api import Page

from src.schemas.fill import FieldFillResult, FillResult
from src.schemas.form import FieldOption, FormField, FormSchema
from src.schemas.mapping import FieldMapping, MappingResult

logger = logging.getLogger(__name__)

TEXT_INPUT_TYPES = {
    "date",
    "datetime-local",
    "email",
    "month",
    "number",
    "password",
    "search",
    "tel",
    "text",
    "time",
    "url",
    "week",
}

BLOCKED_INPUT_TYPES = {"button", "file", "hidden", "image", "reset", "submit"}
TRUE_VALUES = {"1", "true", "yes", "y", "checked", "check", "agree", "accepted"}


async def fill_form_fields(
    page: Page,
    form_schema: FormSchema,
    mapping_result: MappingResult,
) -> FillResult:
    """
    Fill confident mappings into the active page with deterministic Playwright commands.

    This service never submits a form. It only writes values into fields represented
    by FormSchema and returns a report for the review gate.
    """
    fields_by_id = {field.id: field for field in form_schema.fields}
    mappings_by_id = {mapping.field_id: mapping for mapping in mapping_result.mappings}
    field_results: list[FieldFillResult] = []

    for field in form_schema.fields:
        mapping = mappings_by_id.get(field.id)
        if mapping is None:
            field_results.append(_skipped(field, "No mapping was provided."))
            continue

        if mapping.field_id not in fields_by_id:
            continue

        if not mapping.confident:
            field_results.append(_skipped(field, mapping.reason or "Low-confidence mapping."))
            continue

        if mapping.value is None or str(mapping.value).strip() == "":
            field_results.append(_skipped(field, "Confident mapping had no value."))
            continue

        try:
            await _fill_field(page, field, str(mapping.value).strip())
            field_results.append(
                FieldFillResult(
                    field_id=field.id,
                    label=field.label,
                    status="filled",
                )
            )
        except Exception as exc:
            logger.warning("Failed to fill field %s: %s", field.id, exc)
            field_results.append(
                FieldFillResult(
                    field_id=field.id,
                    label=field.label,
                    status="failed",
                    reason=str(exc),
                )
            )

    return _build_fill_result(field_results)


async def _fill_field(page: Page, field: FormField, value: str) -> None:
    tag = field.tag.lower()
    field_type = field.type.lower()

    if field_type in BLOCKED_INPUT_TYPES:
        raise ValueError(f"Unsupported or unsafe input type: {field.type}")

    if tag == "select":
        await page.select_option(field.selector, value=value)
        return

    if tag == "textarea" or field_type in TEXT_INPUT_TYPES:
        await page.fill(field.selector, value)
        return

    if field_type == "radio":
        option = _find_option(field, value)
        if option is None or option.selector is None:
            raise ValueError("No matching radio option selector found.")
        await page.check(option.selector)
        return

    if field_type == "checkbox":
        await _fill_checkbox(page, field, value)
        return

    raise ValueError(f"Unsupported field type: tag={field.tag}, type={field.type}")


async def _fill_checkbox(page: Page, field: FormField, value: str) -> None:
    option = _find_option(field, value)
    if option is not None and option.selector is not None:
        await page.check(option.selector)
        return

    if field.options and len(field.options) == 1 and value.strip().casefold() in TRUE_VALUES:
        option = field.options[0]
        if option.selector is None:
            raise ValueError("Checkbox option selector is missing.")
        await page.check(option.selector)
        return

    if not field.options and value.strip().casefold() in TRUE_VALUES:
        await page.check(field.selector)
        return

    raise ValueError("No matching checkbox option selector found.")


def _find_option(field: FormField, value: str) -> Optional[FieldOption]:
    if not field.options:
        return None

    normalized_value = value.strip().casefold()
    for option in field.options:
        candidates = [option.value, option.label]
        for candidate in candidates:
            if candidate is not None and str(candidate).strip().casefold() == normalized_value:
                return option

    return None


def _skipped(field: FormField, reason: str) -> FieldFillResult:
    return FieldFillResult(
        field_id=field.id,
        label=field.label,
        status="skipped",
        reason=reason,
    )


def _build_fill_result(field_results: list[FieldFillResult]) -> FillResult:
    return FillResult(
        filled_count=sum(1 for result in field_results if result.status == "filled"),
        skipped_count=sum(1 for result in field_results if result.status == "skipped"),
        failed_count=sum(1 for result in field_results if result.status == "failed"),
        fields=field_results,
    )
