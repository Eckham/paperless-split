"""Messages of the server in several languages.

A message for the user is a `Message` (code and values), not a finished text. That way it can be stored
(state.json, inbox-rejected.json) and translated into the language of the request only when it is delivered
(`translate`, called by the response class in app/main.py). `str(message)` is the text in the default language:
logs, exceptions and older places that expect text stay readable.

Exceptions carry the message as their first argument (`raise ValueError(M("scan.limit", max=400))`);
`message_from(error)` gets it back out. Foreign texts (a message from Paperless or from the scanner) are values
inside it and stay untranslated. Stored fields of type `Text` may also be plain strings: batches from before
multilingual support hold the German text there.

The texts are in `locales/<language>/server.json` (app/locales.py). New message: add the code with its text to
the server.json of every language (tests/test_messages.py checks this).
"""

from __future__ import annotations

import contextvars
import os
from typing import Any

from pydantic import BaseModel, Field

from .locales import LANGUAGES as _FOLDERS
from .locales import REFERENCE

# Languages the service knows: one folder each in locales/ (app/locales.py)
LANGUAGES = tuple(_FOLDERS)
# Language of the instance (DEFAULT_LANGUAGE): logs, requests without a language header, and what goes to
# Paperless. English unless set otherwise. Read here as well as in config.py, because messages need it at import.
DEFAULT = os.environ.get("DEFAULT_LANGUAGE", "").strip().lower()[:2]
if DEFAULT not in LANGUAGES:
    DEFAULT = REFERENCE
# Name of the language in the language itself, for prompts and settings
NAMES = {code: language.name for code, language in _FOLDERS.items()}

# Language of the current request (set by the middleware in app/main.py from the header X-Language)
current_language: contextvars.ContextVar[str] = contextvars.ContextVar("current_language", default=DEFAULT)


def language_from(value: str | None) -> str:
    """A known language from a header or a setting, otherwise the default language."""
    short = (value or "").strip().lower()[:2]
    return short if short in LANGUAGES else DEFAULT


# Code → text per language, from locales/<language>/server.json. Placeholders as in str.format: {name}.
# The codes are those of the reference language; a language without an entry gets the reference text.
TEXTS: dict[str, dict[str, str]] = {
    code: {language: folder.server[code] for language, folder in _FOLDERS.items() if code in folder.server}
    for code in _FOLDERS[REFERENCE].server
}


# Values a stored message may lack because it is older than the placeholder: before there was a choice of
# provider, every AI message meant the Anthropic API.
DEFAULT_VALUES: dict[str, Any] = {
    "provider": {"code": "ai.provider.anthropic", "values": {}},
    "variable": "ANTHROPIC_API_KEY",
}


class Message(BaseModel):
    """A message for the user: a code from TEXTS and values for the placeholders.

    Values may be messages themselves (for instance the reason behind "Imported, but …"); they are inserted
    in the same language.
    """

    code: str
    values: dict[str, Any] = Field(default_factory=dict)

    def text(self, language: str = DEFAULT) -> str:
        """The message in `language`, or in the default language if there is no text for it."""
        return text(self.code, language, **self.values)

    def __str__(self) -> str:
        return self.text(DEFAULT)


# A stored field with a message: code and values, or (older batches, foreign texts) plain text
Text = str | Message


def M(code: str, **values: Any) -> Message:  # short because it appears in many places
    """Creates a message from a code in TEXTS and values for its placeholders.

    Raises:
        KeyError: The code does not exist, so a typo shows up at once and not only when the text is shown.
    """
    if code not in TEXTS:
        raise KeyError(f"Unknown message code: {code}")
    return Message(code=code, values=values)


def _value(value: Any, language: str) -> Any:
    if isinstance(value, Message):
        return value.text(language)
    if _is_message(value):
        return text(value["code"], language, **value["values"])
    return value


def text(code: str, language: str = DEFAULT, **values: Any) -> str:
    """Text for a message code in `language`, with the placeholders filled in."""
    entry = TEXTS[code]
    template = entry.get(language) or entry[REFERENCE]
    return template.format_map(_Values(language, {k: _value(v, language) for k, v in values.items()}))


class _Values(dict):
    """The values of a message; a placeholder without a value gets its default (DEFAULT_VALUES), if it has one."""

    def __init__(self, language: str, values: dict[str, Any]) -> None:
        super().__init__(values)
        self._language = language

    def __missing__(self, key: str) -> Any:
        if key not in DEFAULT_VALUES:
            raise KeyError(key)
        return _value(DEFAULT_VALUES[key], self._language)


def _is_message(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and obj.keys() == {"code", "values"}
        and isinstance(obj["values"], dict)
        and obj["code"] in TEXTS
    )


def translate(obj: Any, language: str) -> Any:
    """Replaces every message ({"code", "values"} or Message) in a JSON structure with its text."""
    if isinstance(obj, Message):
        return obj.text(language)
    if _is_message(obj):
        return text(obj["code"], language, **obj["values"])
    if isinstance(obj, dict):
        return {k: translate(v, language) for k, v in obj.items()}
    if isinstance(obj, list):
        return [translate(v, language) for v in obj]
    return obj


def without_filename(message: Text) -> Text:
    """A PDF message that says "The file" instead of the file name (the interface shows the name before it)."""
    if isinstance(message, Message) and isinstance(message.values.get("file"), Message):
        return Message(code=message.code, values={**message.values, "file": M("pdf.the_file")})
    return message


def with_filenames(message: Text, names: dict[str, str]) -> Text:
    """A PDF message with the name the user knows instead of the internal one (names: internal → known)."""
    if isinstance(message, Message):
        file = message.values.get("file")
        if isinstance(file, Message) and file.values.get("name") in names:
            new = M("pdf.file_name", name=names[file.values["name"]])
            return Message(code=message.code, values={**message.values, "file": new})
    return message


def message_from(error: BaseException) -> Text:
    """The message of an exception: the message it was raised with, otherwise its text."""
    if error.args and isinstance(error.args[0], Message):
        return error.args[0]
    return str(error)
