import json
import logging

from src.schemas.form import FieldOption, FormField, FormSchema
from src.services.mapper import (
    build_mapping_prompt,
    normalize_mapping_result,
    parse_mapping_result,
)


def build_sample_schema() -> FormSchema:
    return FormSchema(
        fields=[
            FormField(
                id="name",
                selector="#name",
                name="name",
                tag="input",
                type="text",
                label="Full Name",
                required=True,
            ),
            FormField(
                id="country",
                selector="#country",
                name="country",
                tag="select",
                type="select-one",
                label="Country",
                required=True,
                options=[
                    FieldOption(label="India", value="IN"),
                    FieldOption(label="United States", value="US"),
                ],
            ),
            FormField(
                id="resume",
                selector="#resume",
                name="resume",
                tag="input",
                type="file",
                label="Resume",
                required=True,
            ),
            FormField(
                id="why",
                selector="#why",
                name="why",
                tag="textarea",
                type="textarea",
                label="Why this role?",
                required=False,
            ),
        ]
    )


def main() -> None:
    logging.getLogger("src.services.mapper").setLevel(logging.CRITICAL)

    schema = build_sample_schema()
    raw_response = json.dumps(
        {
            "mappings": [
                {
                    "field_id": "name",
                    "value": " Aditya Gupta ",
                    "confident": True,
                    "reason": None,
                },
                {
                    "field_id": "country",
                    "value": "India",
                    "confident": True,
                    "reason": None,
                },
                {
                    "field_id": "resume",
                    "value": "resume.pdf",
                    "confident": True,
                    "reason": None,
                },
                {
                    "field_id": "unknown",
                    "value": "ignored",
                    "confident": True,
                    "reason": None,
                },
            ]
        }
    )

    result = normalize_mapping_result(parse_mapping_result(raw_response), schema)

    assert len(result.mappings) == 4
    assert result.mappings[0].value == "Aditya Gupta"
    assert result.mappings[1].value == "IN"
    assert result.mappings[2].confident is False
    assert result.mappings[3].confident is False

    prompt = build_mapping_prompt(
        schema,
        {"personal": {"full_name": "Aditya Gupta"}},
        {"automation_preferences": {}},
    )
    payload = json.loads(prompt)
    assert "selector" not in payload["form_schema"]["fields"][0]
    assert payload["form_schema"]["fields"][1]["options"][0] == {
        "label": "India",
        "value": "IN",
    }

    print("Mapper contract checks passed.")


if __name__ == "__main__":
    main()
