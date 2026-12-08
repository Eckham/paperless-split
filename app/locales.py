"""Languages of the service: one folder per language in locales/, found at start, not listed in code.

A language folder `locales/<code>/` holds:

- `language.json`: name of the language in itself, locale for formats, names of the other languages in this
  language (for the prompts) and example titles,
- `ui.json`: texts of the interface (fetched by the browser from /api/locales/<code>),
- `server.json`: messages of the server (app/messages.py),
- `ai.json`: request texts for the AI (app/ai/ai_texts.py),
- the prompts `*.md` (read by Settings.prompt, the folder can be replaced with PROMPT_DIR).

English is the reference: it must exist and be complete. Another language may lack an entry, its English text
applies then (the tests demand complete catalogues for every language that ships).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent / "locales"
REFERENCE = "en"
# Two letters, because the language is matched by its first two letters (header, browser, DEFAULT_LANGUAGE)
CODE = re.compile(r"^[a-z]{2}$")


@dataclass(frozen=True)
class Language:
    """One language folder, read."""

    code: str
    folder: Path
    name: str
    locale: str
    language_names: dict[str, str]
    title_examples: str
    server: dict[str, str]
    ai: dict[str, str]

    def name_of(self, code: str) -> str:
        """Name of the language `code` in this language; its own name if this language does not list it."""
        other = LANGUAGES.get(code)
        return self.language_names.get(code) or (other.name if other else code)


def _json(file: Path) -> dict[str, Any]:
    if not file.is_file():
        return {}
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{file} must hold a JSON object")
    return data


def _strings(file: Path) -> dict[str, str]:
    data = _json(file)
    wrong = [key for key, value in data.items() if not isinstance(value, str)]
    if wrong:
        raise ValueError(f"{file}: entries must be texts, not: {', '.join(wrong)}")
    return data


def read(folder: Path) -> Language:
    """Reads one language folder.

    Raises:
        ValueError: `language.json` lacks name or locale, or a catalogue is not an object of texts.
    """
    meta = _json(folder / "language.json")
    if not isinstance(meta.get("name"), str) or not isinstance(meta.get("locale"), str):
        raise ValueError(f"{folder / 'language.json'} needs the texts name and locale")
    return Language(
        code=folder.name,
        folder=folder,
        name=meta["name"],
        locale=meta["locale"],
        language_names=dict(meta.get("language_names") or {}),
        title_examples=str(meta.get("title_examples") or ""),
        server=_strings(folder / "server.json"),
        ai=_strings(folder / "ai.json"),
    )


def load(root: Path = ROOT) -> dict[str, Language]:
    """All language folders below `root`, sorted by code; folders without language.json are skipped.

    Raises:
        ValueError: The reference language is missing or a folder cannot be read.
    """
    found = {
        folder.name: read(folder)
        for folder in sorted(root.iterdir())
        if folder.is_dir() and CODE.match(folder.name) and (folder / "language.json").is_file()
    }
    if REFERENCE not in found:
        raise ValueError(f"{root} has no folder for the reference language {REFERENCE!r}")
    return found


LANGUAGES: dict[str, Language] = load()


def ui_catalog(code: str) -> bytes:
    """The interface texts of a language as they are in the file (ui.json)."""
    return (LANGUAGES[code].folder / "ui.json").read_bytes()
