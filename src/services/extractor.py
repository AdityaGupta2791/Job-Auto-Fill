import logging
from playwright.async_api import Page
from src.schemas.form import FormSchema, FormField

logger = logging.getLogger(__name__)

# Injection JavaScript script that extracts interactive form fields from DOM.
EXTRACTOR_JS = """
() => {
    const fields = [];
    const elements = Array.from(document.querySelectorAll('input, select, textarea'));

    function cssEscape(value) {
        if (window.CSS && typeof window.CSS.escape === 'function') {
            return window.CSS.escape(String(value));
        }
        return String(value).replace(/[^a-zA-Z0-9_-]/g, '\\\\$&');
    }

    function escapeAttr(value) {
        return String(value).replace(/\\\\/g, '\\\\\\\\').replace(/"/g, '\\\\"');
    }

    function cleanText(text) {
        return (text || '')
            .replace(/\\s+/g, ' ')
            .replace(/[*:]/g, '')
            .trim();
    }

    function isPlaceholderOption(text) {
        return /^(select|choose|please select|--)/i.test(cleanText(text));
    }

    function isVisible(el) {
        if (!el) return false;
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 && rect.height === 0) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        return true;
    }

    function isUniqueSelector(selector) {
        try {
            return document.querySelectorAll(selector).length === 1;
        } catch (_) {
            return false;
        }
    }

    function buildDomPath(el) {
        const parts = [];
        let current = el;

        while (current && current.nodeType === Node.ELEMENT_NODE && current !== document.body) {
            const tag = current.tagName.toLowerCase();

            if (current.id) {
                parts.unshift(`#${cssEscape(current.id)}`);
                break;
            }

            let part = tag;
            const parent = current.parentElement;
            if (parent) {
                const sameTagSiblings = Array.from(parent.children)
                    .filter(child => child.tagName === current.tagName);
                if (sameTagSiblings.length > 1) {
                    part += `:nth-of-type(${sameTagSiblings.indexOf(current) + 1})`;
                }
            }

            parts.unshift(part);
            current = parent;
        }

        return parts.join(' > ');
    }

    function buildSelector(el) {
        const tag = el.tagName.toLowerCase();

        if (el.id) {
            return `#${cssEscape(el.id)}`;
        }

        const stableAttrs = ['data-testid', 'data-test', 'data-qa', 'aria-label'];
        for (const attr of stableAttrs) {
            const value = el.getAttribute(attr);
            if (!value) continue;

            const selector = `${tag}[${attr}="${escapeAttr(value)}"]`;
            if (isUniqueSelector(selector)) {
                return selector;
            }
        }

        if (el.name) {
            let selector = `${tag}[name="${escapeAttr(el.name)}"]`;

            if ((el.type === 'radio' || el.type === 'checkbox') && el.value) {
                selector += `[value="${escapeAttr(el.value)}"]`;
            }

            return selector;
        }

        return buildDomPath(el);
    }

    function buildFieldId(el, selector) {
        return el.id || el.name || el.getAttribute('data-testid') || el.getAttribute('data-qa') || selector;
    }

    function labelFromAriaLabelledBy(el) {
        const labelledBy = el.getAttribute('aria-labelledby');
        if (!labelledBy) return '';

        return labelledBy
            .split(/\\s+/)
            .map(id => document.getElementById(id))
            .filter(Boolean)
            .map(labelEl => labelEl.innerText || labelEl.textContent || '')
            .join(' ');
    }

    function getElementLabel(el) {
        let labelText = '';

        if (el.id) {
            const associatedLabel = document.querySelector(`label[for="${escapeAttr(el.id)}"]`);
            if (associatedLabel) {
                labelText = associatedLabel.innerText || associatedLabel.textContent || '';
            }
        }

        if (!labelText) {
            const parentLabel = el.closest('label');
            if (parentLabel) {
                labelText = parentLabel.innerText || parentLabel.textContent || '';
            }
        }

        if (!labelText) {
            labelText = el.getAttribute('aria-label') || '';
        }

        if (!labelText) {
            labelText = labelFromAriaLabelledBy(el);
        }

        if (!labelText && el.placeholder) {
            labelText = el.placeholder;
        }

        if (!labelText) {
            let sibling = el.previousElementSibling;
            while (sibling) {
                const text = sibling.innerText || sibling.textContent || '';
                if (cleanText(text)) {
                    labelText = text;
                    break;
                }
                sibling = sibling.previousElementSibling;
            }
        }

        return cleanText(labelText);
    }

    function getGroupLabel(group) {
        const firstEl = group.elements[0];
        let groupLabel = '';

        const fieldset = firstEl.closest('fieldset');
        if (fieldset) {
            const legend = fieldset.querySelector('legend');
            if (legend) groupLabel = legend.innerText || legend.textContent || '';
        }

        if (!groupLabel) {
            const roleGroup = firstEl.closest('[role="group"], [aria-labelledby]');
            if (roleGroup && roleGroup !== firstEl) {
                groupLabel = labelFromAriaLabelledBy(roleGroup);
            }
        }

        if (!groupLabel) {
            let parent = firstEl.parentElement;
            for (let i = 0; i < 4; i++) {
                if (!parent) break;

                const candidates = Array.from(parent.children)
                    .filter(child => !group.elements.some(groupEl => child === groupEl || child.contains(groupEl)))
                    .map(child => child.innerText || child.textContent || '')
                    .map(cleanText)
                    .filter(Boolean);

                if (candidates.length > 0) {
                    groupLabel = candidates[0];
                    break;
                }

                parent = parent.parentElement;
            }
        }

        return cleanText(groupLabel || firstEl.getAttribute('aria-label') || group.name);
    }

    const groups = {};

    for (const el of elements) {
        if (!isVisible(el)) continue;
        if (el.disabled) continue;
        if (['hidden', 'submit', 'button', 'reset', 'image'].includes(el.type)) continue;

        // Group radio buttons and checkboxes by name
        if ((el.type === 'radio' || el.type === 'checkbox') && el.name) {
            if (!groups[el.name]) {
                groups[el.name] = {
                    type: el.type,
                    elements: [],
                    name: el.name
                };
            }
            groups[el.name].elements.push(el);
            continue;
        }

        const labelText = getElementLabel(el);
        if (!labelText) continue;

        const selector = buildSelector(el);
        const required = el.required || el.getAttribute('aria-required') === 'true' || false;

        let options = null;
        if (el.tagName === 'SELECT') {
            options = Array.from(el.options)
                .map(option => ({
                    label: cleanText(option.text),
                    value: option.value || cleanText(option.text),
                    selector: null
                }))
                .filter(option => option.label && !isPlaceholderOption(option.label));
        }

        fields.push({
            id: buildFieldId(el, selector),
            selector: selector,
            name: el.name || null,
            tag: el.tagName.toLowerCase(),
            type: el.type || 'text',
            label: labelText,
            required: required,
            options: options
        });
    }

    // Process radio/checkbox groups
    for (const name in groups) {
        const group = groups[name];
        const firstEl = group.elements[0];
        const groupSelector = `input[type="${escapeAttr(group.type)}"][name="${escapeAttr(name)}"]`;
        const groupLabel = getGroupLabel(group);

        const options = [];
        let required = false;

        for (const el of group.elements) {
            if (el.required || el.getAttribute('aria-required') === 'true') {
                required = true;
            }

            let optionLabel = '';
            if (el.id) {
                const label = document.querySelector(`label[for="${escapeAttr(el.id)}"]`);
                if (label) optionLabel = label.innerText || label.textContent || '';
            }
            if (!optionLabel) {
                const parentLabel = el.closest('label');
                if (parentLabel) optionLabel = parentLabel.innerText || parentLabel.textContent || '';
            }
            if (!optionLabel) {
                let sibling = el.nextElementSibling;
                if (sibling && (sibling.tagName === 'LABEL' || sibling.tagName === 'SPAN')) {
                    optionLabel = sibling.innerText || sibling.textContent || '';
                }
            }
            if (!optionLabel) {
                optionLabel = el.value || '';
            }

            optionLabel = cleanText(optionLabel);
            if (optionLabel) {
                options.push({
                    label: optionLabel,
                    value: el.value || optionLabel,
                    selector: buildSelector(el)
                });
            }
        }

        if (!groupLabel) continue;

        fields.push({
            id: name,
            selector: groupSelector,
            name: name,
            tag: 'input',
            type: group.type,
            label: groupLabel,
            required: required,
            options: options.length > 0 ? options : null
        });
    }
    
    return fields;
}
"""

async def extract_form_schema(page: Page) -> FormSchema:
    """
    Scrapes form input controls from the DOM using browser injection and returns a FormSchema.
    
    Args:
        page (Page): Playwright async page object.
        
    Returns:
        FormSchema: Pydantic FormSchema containing a list of FormField objects.
    """
    logger.info("Injecting DOM extraction script...")
    try:
        raw_fields = await page.evaluate(EXTRACTOR_JS)
        fields = [FormField(**f) for f in raw_fields]
        logger.info(f"Successfully extracted {len(fields)} fields from page.")
        return FormSchema(fields=fields)
    except Exception as e:
        logger.error(f"Failed to extract form schema: {e}")
        raise RuntimeError(f"Form schema extraction failed: {e}") from e
