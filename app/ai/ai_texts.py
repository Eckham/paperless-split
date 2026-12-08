"""Short request texts for the AI per language, complementing the prompts.

Prompts (system texts) and request texts both live in the language's folder, `locales/<language>/`: the prompts as
`*.md`, the texts the service assembles per request in `ai.json` (page captions, the task, the page profiles as
text for the ordering). Field names and values of the structured answers (role, top edge, confidence …) are the
same in every language, they control the service. New language: an ai.json with the same keys
(tests/test_messages.py checks this).
"""

from __future__ import annotations

from typing import Any

from ..locales import LANGUAGES, REFERENCE
from ..messages import DEFAULT


def ai_text(language: str, key: str, **values: Any) -> str:
    """A request text in the language (unknown language: the default language; missing entry: English)."""
    texts = LANGUAGES[language if language in LANGUAGES else DEFAULT].ai
    template = texts.get(key) or LANGUAGES[REFERENCE].ai[key]
    return template.format(**values) if values else template
