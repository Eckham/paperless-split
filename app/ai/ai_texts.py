"""Short request texts for the AI per language, complementing the prompts in prompts/<language>/.

The prompts (system texts) are files in the language's folder; this module holds the texts the service assembles
per request: page captions, the task, the page profiles as text for the ordering. Field names and values of the
structured answers (role, top edge, confidence …) are the same in every language, they control the service.
New language: add an entry with the same keys (tests/test_messages.py checks this).
"""

from __future__ import annotations

from typing import Any

from ..messages import DEFAULT

AI_TEXTS: dict[str, dict[str, str]] = {
    "de": {
        "page": "Seite {n}",
        "first_page": "Seite 1 ist die erste Seite des Stapels.",
        "not_first_page": (
            "Seite {first} ist nicht die erste Seite des Stapels, die Seiten davor siehst du hier nicht."
        ),
        "judge": "Beurteile die Seiten {first} bis {last}. {direction}",
        "page_profiles": "Erstelle je einen Steckbrief für diese Seiten: {numbers}.",
        "arrange": "Der Stapel hat {count} Seiten mit Inhalt. {hint}Die Steckbriefe in der jetzigen Reihenfolge:"
        "\n\n{profiles}\n\nGib die Seitennummern in Lesereihenfolge zurück.",
        # For batches from a duplex scanner: what the sheet numbers in the profiles mean (sorter.sheet_numbers)
        "sheet_hint": (
            "Der Stapel kommt vom Dokumentenscanner, der in einem Durchlauf beide Seiten eines Blatts liest. Zwei "
            "Seiten mit derselben Blattnummer sind dann Vorder- und Rückseite desselben Blatts Papier: Sie gehören "
            "zusammen und liegen direkt hintereinander, offen ist nur, welche der beiden zuerst kommt. Lag ein Bündel "
            "falsch herum im Einzug, liegt es als Ganzes rückwärts: Die Blätter kommen in umgekehrter Reihenfolge, und "
            "bei jedem Blatt liegt die Rückseite vorn. Liegt in einem Abschnitt bei den Blättern, bei denen es "
            "eindeutig ist (Seitenangabe, Briefkopf, Textlauf), die Rückseite vorn, kehre deshalb den ganzen "
            "Abschnitt um, Blatt für Blatt und Seite für Seite, auch die Blätter, deren Rückseite für sich allein "
            "nichts verrät. Liegt nur bei einem einzelnen Blatt die Rückseite vorn, tausche nur dessen beide Seiten. "
            "Blätter mit nur einer Seite haben eine leere Rückseite. Passt der Inhalt bei mehreren Blättern gar nicht "
            "zusammen, wurde einseitig gescannt: Dann sagen die Blattnummern nichts."
        ),
        # One line per profile (sorter.describe)
        "profile_page": "Seite {n}",
        "profile_sheet": " (Blatt {sheet})",
        "role": "Rolle",
        "sender": "Absender",
        "document_type": "Art",
        "date": "Datum",
        "identifiers": "Kennzeichen",
        "page_label": "Seitenangabe",
        "starts": "beginnt mit „{text}“",
        "starts_mid": "beginnt mitten im Text mit „{text}“",
        "ends": "endet mit „{text}“",
        "ends_mid": "endet mitten im Text mit „{text}“",
    },
    "en": {
        "page": "Page {n}",
        "first_page": "Page 1 is the first page of the batch.",
        "not_first_page": ("Page {first} is not the first page of the batch; you cannot see the pages before it here."),
        "judge": "Assess pages {first} to {last}. {direction}",
        "page_profiles": "Create one profile for each of these pages: {numbers}.",
        "arrange": "The batch has {count} pages with content. {hint}The profiles in the current order:"
        "\n\n{profiles}\n\nReturn the page numbers in reading order.",
        "sheet_hint": (
            "The batch comes from the document scanner, which reads both sides of a sheet in one pass. Two pages "
            "with the same sheet number are then the front and back of the same sheet of paper: they belong together "
            "and lie directly one after the other; the only open question is which of the two comes first. If a "
            "bundle was placed in the feeder the wrong way round, the whole bundle lies in reverse: the sheets come "
            "in reverse order, and for every sheet the back side comes first. So if, in a section, the back side "
            "comes first on the sheets where this is clear (page number, letterhead, flow of text), reverse the "
            "whole section, sheet by sheet and page by page, including the sheets whose back side reveals nothing "
            "on its own. If only a single sheet has its back side first, swap just its two pages. Sheets with only "
            "one page have a blank back side. If the content does not fit together at all across several sheets, "
            "the batch was scanned single-sided: then the sheet numbers mean nothing."
        ),
        "profile_page": "Page {n}",
        "profile_sheet": " (sheet {sheet})",
        "role": "Role",
        "sender": "Sender",
        "document_type": "Type",
        "date": "Date",
        "identifiers": "Reference",
        "page_label": "Page number",
        "starts": "begins with “{text}”",
        "starts_mid": "begins mid-text with “{text}”",
        "ends": "ends with “{text}”",
        "ends_mid": "ends mid-text with “{text}”",
    },
}


def ai_text(language: str, key: str, **values: Any) -> str:
    """A request text in the language; if the language is missing, the text of the default language."""
    template = AI_TEXTS.get(language, AI_TEXTS[DEFAULT])[key]
    return template.format(**values) if values else template
