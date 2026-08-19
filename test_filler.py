import asyncio

from playwright.async_api import async_playwright

from src.schemas.mapping import FieldMapping, MappingResult
from src.services.extractor import extract_form_schema
from src.services.filler import fill_form_fields


HTML = """
<form>
  <label for="full-name">Full Name *</label>
  <input id="full-name" name="name" type="text" required>

  <label for="email">Email Address</label>
  <input id="email" name="email" type="email">

  <label for="country">Country</label>
  <select id="country" name="country">
    <option value="">Select country</option>
    <option value="IN">India</option>
    <option value="US">United States</option>
  </select>

  <fieldset>
    <legend>Do you need sponsorship?</legend>
    <label><input type="radio" name="sponsorship" value="yes"> Yes</label>
    <label><input type="radio" name="sponsorship" value="no"> No</label>
  </fieldset>

  <fieldset>
    <legend>Confirm review before submit</legend>
    <label><input type="checkbox" name="review" value="yes"> I will review before submitting</label>
  </fieldset>

  <label for="why">Why this role?</label>
  <textarea id="why" name="why"></textarea>

  <input id="apply-submit" type="submit" value="Apply">
</form>
"""


async def main() -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        await page.set_content(HTML)

        schema = await extract_form_schema(page)
        assert "apply-submit" not in {field.id for field in schema.fields}

        mapping = MappingResult(
            mappings=[
                FieldMapping(field_id="full-name", value="Aditya Gupta", confident=True),
                FieldMapping(field_id="email", value="aditya@example.com", confident=True),
                FieldMapping(field_id="country", value="IN", confident=True),
                FieldMapping(field_id="sponsorship", value="no", confident=True),
                FieldMapping(field_id="review", value="yes", confident=True),
                FieldMapping(
                    field_id="why",
                    value=None,
                    confident=False,
                    reason="Open-ended question requires review.",
                ),
            ]
        )

        result = await fill_form_fields(page, schema, mapping)

        assert result.filled_count == 5
        assert result.skipped_count == 1
        assert result.failed_count == 0
        assert await page.input_value("#full-name") == "Aditya Gupta"
        assert await page.input_value("#email") == "aditya@example.com"
        assert await page.input_value("#country") == "IN"
        assert await page.is_checked('input[name="sponsorship"][value="no"]')
        assert await page.is_checked('input[name="review"][value="yes"]')
        assert await page.input_value("#why") == ""

        await browser.close()

    print("Filler contract checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
