# JobAutoFill — Product Requirements Document

**Status:** Draft v1, ready for implementation
**Build environment:** Google Antigravity (Gemini-backed coding agent)

---

## 1. Overview

**What this is:** JobAutoFill is a personal automation tool that fills out online job application forms automatically using resume/profile data and an LLM, then stops and hands control back to the developer for manual review and submission. It is not a mass-application tool — every application is reviewed and submitted by a human before it goes anywhere.

**Who's building it, and why this matters for implementation decisions:** A solo developer (student), building this as a personal project to cut down the tedium of repetitive job-application form-filling. Budget-conscious — running on the Gemini API's free tier plus a student Google AI Pro subscription, so **LLM call efficiency is a real constraint, not a nice-to-have.** The implementation is being written by Antigravity's coding agent from this document; the developer will supply real profile data and API keys but is delegating the actual code to the agent.

**Environment already set up:**
- Python virtual environment created
- `browser-use` installed
- `.env` file created with `GEMINI_API_KEY` already populated

---

## 2. Goals and non-goals

**Goals**
- Given a job posting URL and a stored profile, open the page, read the application form, and fill in the known fields automatically.
- Handle open-ended/custom questions with a drafted answer, clearly marked for review.
- Always stop before the final submit action — the human clicks submit, never the tool.
- Keep LLM usage to the minimum calls necessary (target: **1–2 calls per application**), because this runs on free/limited Gemini quota.

**Non-goals (explicitly out of scope for v1)**
- No automatic submission, ever, under any configuration or flag.
- No mass-applying / spamming many postings unattended.
- No attempt to defeat CAPTCHAs, bot-detection, or anti-automation measures.
- No support for every ATS platform on day one — start narrow (see §8), expand later.

---

## 3. Core design principle — read this before writing any code

The naive way to build this is to point `browser-use`'s full autonomous agent loop at the page and let it decide, click by click, what to do with every field. **Do not do this by default.** It works, but it burns many LLM calls per application — the loop re-sends page context on every step — spending budget on reasoning the developer could have supplied once, upfront.

**The actual design:** separate *deciding what goes in each field* (needs an LLM, do it once) from *actually operating the browser* (mechanical, no LLM needed). The LLM touches the pipeline in exactly two places. Everywhere else is plain, deterministic Playwright code.

---

## 4. Architecture / pipeline

```
1. Extract form fields        Playwright reads the DOM                [no LLM]
2. Map to profile              1 Gemini call → structured JSON         [LLM call #1]
3. Fill known fields           Playwright fills from that JSON         [no LLM]
4. Draft open-ended answers    1 more batched Gemini call, if needed   [LLM call #2]
5. Stop for review             Pause / screenshot, human takes over    [no LLM]
6. Human submits                Manual action, outside the tool         —
```

Steps 1 and 3 never "ask" the model anything — they execute a plan already decided in step 2. Step 4 only runs for fields the mapper flagged low-confidence, or that are clearly free text.

---

## 5. Tech stack

- **Language:** Python (async)
- **Browser control:** Playwright directly for extraction and filling. `browser-use` is installed and available, but its full agent loop is intentionally **not** the mechanism for steps 1 and 3 — see §3.
- **LLM:** Gemini API via the `google-genai` Python SDK
  - Mapping call (step 2): `gemini-3.5-flash-lite` — cheap, high-quota, good fit for structured/classification-shaped output.
  - Open-answer drafting (step 4): step up to full `gemini-3.5-flash` (or whatever is newest at build time) where writing quality matters more than in the mapping step.
  - **Note for the agent:** Google's structured-output SDK surface has been moving quickly through 2026 (a newer "Interactions API" now exists alongside the traditional `generate_content` + `response_schema` pattern). Verify current syntax against `ai.google.dev` before finalizing — don't trust any single cached example, including the sketch in §7.2, without checking.
- **Config:** `.env` with `GEMINI_API_KEY` (already created).

---

## 6. Data model — applicant profile

Structured once, by hand, reused on every run. Do **not** re-derive this from a raw resume/PDF on every call — slower, more expensive, and less reliable than reading a fixed structured file. The developer will populate this with real data; treat empty strings below as placeholders to be filled in, not defaults to ship with.

```json
{
  "personal": {
    "full_name": "",
    "email": "",
    "phone": "",
    "location": "",
    "linkedin": "",
    "github": "",
    "portfolio": ""
  },
  "work_authorization": {
    "authorized": true,
    "needs_sponsorship": false
  },
  "education": [
    { "school": "", "degree": "", "field": "", "end_date": "" }
  ],
  "experience": [
    { "company": "", "title": "", "start": "", "end": "", "summary": "" }
  ],
  "skills": [],
  "default_answers": {
    "why_this_role": "generic paragraph, tailored per application at runtime",
    "salary_expectation": "",
    "notice_period": ""
  }
}
```

---

## 7. Component specs

### 7.1 Extractor — `extract_form_schema(page)`
No LLM. Reads every `input`, `select`, and `textarea` on the page and returns id, tag, type, label (from associated `<label>`, `aria-label`, or placeholder), and options (for selects). Drops anything with no discoverable label.

```python
async def extract_form_schema(page):
    fields = await page.eval_on_selector_all(
        "input, select, textarea",
        """els => els.map(el => ({
            id: el.id || el.name,
            tag: el.tagName.toLowerCase(),
            type: el.type || null,
            label: el.labels?.[0]?.innerText || el.getAttribute('aria-label') || el.placeholder || null,
            options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text) : null
        }))"""
    )
    return [f for f in fields if f["label"]]
```

### 7.2 Mapper — one structured LLM call
Input: the profile (§6) plus the extracted schema (§7.1). Output: a `field_id → value` mapping, with a confidence flag per field so low-confidence and open-ended fields route to §7.4 instead of being guessed at.

```python
from google import genai
from pydantic import BaseModel

class FieldMapping(BaseModel):
    field_id: str
    value: str
    confident: bool  # false = flag for review / route to open-answer drafting

class MappingResult(BaseModel):
    mappings: list[FieldMapping]

client = genai.Client()  # reads GEMINI_API_KEY from .env

response = client.models.generate_content(
    model="gemini-3.5-flash-lite",
    contents=f"""Applicant profile:\n{profile_json}\n\nForm fields:\n{schema_json}\n\nReturn the value for each field from the profile. Set confident=false instead of guessing on anything ambiguous or open-ended.""",
    config={"response_mime_type": "application/json", "response_schema": MappingResult},
)
result = MappingResult.model_validate_json(response.text)
```

*(Verify this against current Gemini docs before implementing — see the note in §5.)*

### 7.3 Filler
No LLM. Iterate `result.mappings`; for each, call `page.fill()` (text inputs/textareas) or `page.select_option()` (selects) depending on the field's type from §7.1.

### 7.4 Open-answer drafter
Collect every field where `confident == false`, or that's clearly free text (e.g. "why do you want to work here"). Batch them into a **single** follow-up call — not one call per question — using the profile's `default_answers` as a starting point and the job posting's own text as context for tailoring.

### 7.5 Review gate — non-negotiable
After filling, the tool stops. No further action happens automatically. At minimum: bring the filled page into view (or take a screenshot) so the developer can check it, and clearly surface which fields were low-confidence. **The submit button is never clicked by the tool, under any flag, setting, or configuration.**

---

## 8. Non-functional requirements

- **LLM call budget:** target 1–2 Gemini calls per application. This is the entire point of the architecture in §3–4 — if an implementation needs more than this, it's the wrong approach for this project, not just a tuning problem.
- **Target platforms, in order:** start with Greenhouse and Lever postings — their forms are close to standard HTML, and the extractor in §7.1 should handle them without site-specific code. Workday is explicitly phase 2: it uses custom components and a multi-page review/submit flow a generic extractor won't handle cleanly.
- **Rate limits:** Gemini's free-tier request limits have changed multiple times through 2026 and should not be hardcoded anywhere in the code — check the live limit for the project in AI Studio rather than assuming a fixed number. Antigravity's own agent quota (used to *build* this project) is separate from the Gemini API quota the *tool itself* calls at runtime — don't conflate the two.
- **Platform terms of service:** automated form-filling may fall outside some ATS platforms' terms of use. The review gate in §7.5 is the primary mitigation for a personal-use build like this; worth revisiting before any expansion beyond individual use.

---

## 9. Explicit anti-patterns

- Using `browser-use`'s full autonomous agent loop to decide field-by-field what to type, live, on every application.
- Auto-submitting under any circumstance.
- Sending the raw resume (text or PDF) to the LLM on every run instead of the structured `profile.json`.
- One LLM call per form field or per open-ended question instead of batching.
- Hardcoding today's Gemini free-tier request numbers anywhere in the code.

---

## 10. Build order

1. Write `profile.json` by hand (§6) with real data — before any code.
2. Build and test the extractor (§7.1) in isolation against a real Greenhouse/Lever posting.
3. Build and test the mapper (§7.2) against the extractor's real output.
4. Build the filler (§7.3) and confirm it fills a live form correctly.
5. Add the open-answer drafter (§7.4).
6. Add the review gate (§7.5) and confirm nothing can submit automatically.
7. Wire 1→6 together; test end to end on one real application.
8. Expand: more field types, more ATS platforms, consider caching the schema→mapping pattern per ATS so repeat applications on the same platform can skip the mapping call.

---

## 11. Open questions for later

- Caching strategy for repeat applications on the same ATS platform.
- How to handle multi-page application flows beyond a single form (Workday-style).
- Whether to log/store past mappings for the developer's own reference.
