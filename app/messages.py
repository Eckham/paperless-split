"""Messages of the server in several languages.

A message for the user is a `Message` (code and values), not a finished text. That way it can be stored
(state.json, inbox-rejected.json) and translated into the language of the request only when it is delivered
(`translate`, called by the response class in app/main.py). `str(message)` is the text in the default language:
logs, exceptions and older places that expect text stay readable.

Exceptions carry the message as their first argument (`raise ValueError(M("scan.limit", max=400))`);
`message_from(error)` gets it back out. Foreign texts (a message from Paperless or from the scanner) are values
inside it and stay untranslated. Stored fields of type `Text` may also be plain strings: batches from before
multilingual support hold the German text there.

New message: add the code here with a text in every language from LANGUAGES (tests/test_messages.py checks this).
"""

from __future__ import annotations

import contextvars
import os
from typing import Any

from pydantic import BaseModel, Field

LANGUAGES = ("de", "en")
# Language of the instance (DEFAULT_LANGUAGE): logs, requests without a language header, and what goes to
# Paperless. English unless set otherwise. Read here as well as in config.py, because messages need it at import.
DEFAULT = os.environ.get("DEFAULT_LANGUAGE", "").strip().lower()[:2]
if DEFAULT not in LANGUAGES:
    DEFAULT = "en"
# Name of the language in the language itself, for prompts and settings
NAMES = {"de": "Deutsch", "en": "English"}

# How a prompt in one language names the language of the titles, and example titles in that language. Titles go
# to Paperless and are therefore always written in the language of the instance.
TITLE_LANGUAGE = {
    "de": {"de": "Deutsch", "en": "Englisch"},
    "en": {"de": "German", "en": "English"},
}
TITLE_EXAMPLES = {
    "de": "„Rechnung Stadtwerke Musterstadt 03/2019“, „Kontoauszug Musterbank 4/2019“",
    "en": "“Invoice Stadtwerke Musterstadt 03/2019”, “Bank statement Musterbank 4/2019”",
}

# Language of the current request (set by the middleware in app/main.py from the header X-Language)
current_language: contextvars.ContextVar[str] = contextvars.ContextVar("current_language", default=DEFAULT)


def language_from(value: str | None) -> str:
    """A known language from a header or a setting, otherwise the default language."""
    short = (value or "").strip().lower()[:2]
    return short if short in LANGUAGES else DEFAULT


# Code → text per language. Placeholders as in str.format: {name}.
TEXTS: dict[str, dict[str, str]] = {
    # --- General, API -----------------------------------------------------
    "api.too_large": {
        "de": "Die Dateien sind größer als {mb} MB.",
        "en": "The files are larger than {mb} MB.",
    },
    "api.origin": {
        "de": "Aufruf von dieser Herkunft nicht erlaubt.",
        "en": "Requests from this origin are not allowed.",
    },
    "api.ui_only": {
        "de": "Aufruf nur über die Oberfläche erlaubt.",
        "en": "Requests are only allowed from the web interface.",
    },
    "api.unknown_path": {"de": "Unbekannter API-Pfad.", "en": "Unknown API path."},
    "api.not_found": {"de": "Nicht gefunden.", "en": "Not found."},
    "batch.missing": {"de": "Diesen Stapel gibt es nicht (mehr).", "en": "This batch does not exist (any more)."},
    "batch.wrong_state": {
        "de": "Das geht im aktuellen Zustand des Stapels nicht.",
        "en": "This is not possible in the batch's current state.",
    },
    "batch.name_missing": {"de": "Bitte einen Stapelnamen angeben.", "en": "Please enter a batch name."},
    "batch.rename_too_late": {
        "de": "Nach dem Start der Übernahme lässt sich der Stapel nicht mehr umbenennen.",
        "en": "The batch can no longer be renamed once the import has started.",
    },
    "batch.busy": {
        "de": "Der Stapel wird gerade an Paperless übergeben. Löschen geht erst, wenn alle Dokumente durch sind.",
        "en": "The batch is being imported into Paperless. It can be deleted once all documents are through.",
    },
    "page.missing": {"de": "Diese Seite gibt es nicht.", "en": "This page does not exist."},
    # --- Upload, PDF ----------------------------------------------------
    "upload.two_files": {
        "de": "Bitte je eine PDF-Datei für Vorder- und Rückseiten wählen.",
        "en": "Please choose one PDF file each for the front and back sides.",
    },
    "upload.one_file": {
        "de": "Bitte mindestens eine PDF-Datei wählen.",
        "en": "Please choose at least one PDF file.",
    },
    "upload.mode": {"de": "Unbekannter Scan-Modus.", "en": "Unknown scan mode."},
    "upload.too_many_pages": {
        "de": "Der Stapel hat {pages} Seiten, erlaubt sind höchstens {max}.",
        "en": "The batch has {pages} pages, at most {max} are allowed.",
    },
    "pdf.not_a_pdf": {"de": "{file} ist keine PDF-Datei.", "en": "{file} is not a PDF file."},
    "pdf.password": {"de": "{file} ist passwortgeschützt.", "en": "{file} is password-protected."},
    "pdf.unreadable": {"de": "{file} lässt sich nicht als PDF lesen.", "en": "{file} cannot be read as a PDF."},
    "pdf.empty": {"de": "{file} enthält keine Seiten.", "en": "{file} contains no pages."},
    # File name in the quotation marks of the language; in the inbox folder it says "The file" instead (pdf.the_file)
    "pdf.file_name": {"de": "„{name}“", "en": "“{name}”"},
    "pdf.page_count": {
        "de": "Vorderseiten: {front} Seiten, Rückseiten: {back} Seiten. Wahrscheinlich hat der Einzug zwei Blätter "
        "gleichzeitig eingezogen. Bitte den Durchlauf mit der fehlenden Seite neu scannen und beide Dateien "
        "erneut hochladen.",
        "en": "Front sides: {front} pages, back sides: {back} pages. The feeder probably pulled in two sheets at "
        "once. Please rescan the pass with the missing page and upload both files again.",
    },
    "pdf.no_scans": {"de": "Es gibt keine gescannten Seiten.", "en": "There are no scanned pages."},
    "pdf.not_a_jpeg": {"de": "„{file}“ ist kein JPEG-Bild.", "en": "“{file}” is not a JPEG image."},
    "pdf.scan_unreadable": {
        "de": "Die gescannte Seite „{file}“ ist nicht lesbar.",
        "en": "The scanned page “{file}” cannot be read.",
    },
    "pdf.color_space": {
        "de": "Die gescannte Seite „{file}“ hat einen unerwarteten Farbraum ({mode}).",
        "en": "The scanned page “{file}” has an unexpected colour space ({mode}).",
    },
    "pdf.the_file": {"de": "Die Datei", "en": "The file"},
    # --- Inbox folder ---------------------------------------------------
    "inbox.not_a_pdf": {
        "de": "Die Datei ist kein PDF. Am Gerät als Dateiformat „PDF“ wählen.",
        "en": "The file is not a PDF. Choose “PDF” as the file format on the device.",
    },
    "inbox.incomplete": {
        "de": "Die Datei ist unvollständig angekommen (das Dateiende fehlt).",
        "en": "The file arrived incomplete (the end of the file is missing).",
    },
    "inbox.too_many_pages": {
        "de": "Die Datei hat {pages} Seiten, erlaubt sind höchstens {max} je Stapel.",
        "en": "The file has {pages} pages, at most {max} per batch are allowed.",
    },
    "inbox.not_configured": {
        "de": "Es ist kein Eingangsordner eingerichtet.",
        "en": "No inbox folder is set up.",
    },
    # --- Scanning -------------------------------------------------------
    "scan.no_scanner": {
        "de": "Es ist kein Scanner eingerichtet (SCANNER_URL).",
        "en": "No scanner is set up (SCANNER_URL).",
    },
    "scan.not_scanning": {
        "de": "Dieser Stapel wird nicht (mehr) gescannt.",
        "en": "This batch is not being scanned (any more).",
    },
    "scan.no_scan": {"de": "Dieser Stapel wird nicht gescannt.", "en": "This batch is not being scanned."},
    "scan.already_running": {"de": "Der Scanner läuft schon.", "en": "The scanner is already running."},
    "scan.still_running": {"de": "Der Scanner läuft noch.", "en": "The scanner is still running."},
    "scan.limit": {
        "de": "Die Grenze von {max} Seiten je Stapel ist erreicht.",
        "en": "The limit of {max} pages per batch has been reached.",
    },
    "scan.other_batch": {
        "de": "Der Scanner arbeitet gerade für einen anderen Stapel.",
        "en": "The scanner is currently working for another batch.",
    },
    "scan.not_running": {"de": "Es läuft kein Scan.", "en": "No scan is running."},
    "scan.restarted": {
        "de": "Der Scan wurde durch einen Neustart des Dienstes unterbrochen.",
        "en": "The scan was interrupted by a restart of the service.",
    },
    "scan.unexpected": {
        "de": "Der Scan ist an einem unerwarteten Fehler gescheitert (siehe Log).",
        "en": "The scan failed with an unexpected error (see log).",
    },
    "scan.flatbed_empty": {
        "de": "Der Scanner hat vom Vorlagenglas keine Seite geliefert.",
        "en": "The scanner did not deliver a page from the flatbed.",
    },
    "scan.no_sheet": {
        "de": "Der Scanner hat kein Blatt eingezogen. Liegt Papier im Einzug?",
        "en": "The scanner did not pull in a sheet. Is there paper in the feeder?",
    },
    "scan.ended_early": {
        "de": "Der Scanner hat den Durchlauf vorzeitig beendet ({reason}).",
        "en": "The scanner ended the pass early ({reason}).",
    },
    "preparation.unexpected": {
        "de": "Die Vorbereitung ist an einem unerwarteten Fehler gescheitert (siehe Log).",
        "en": "Preparation failed with an unexpected error (see log).",
    },
    "scan.feeder_fix": {
        "de": "{message} Bitte beheben und erneut starten.",
        "en": "{message} Please fix it and start again.",
    },
    "scan.cancelled": {"de": "Der Scan wurde abgebrochen.", "en": "The scan was cancelled."},
    "scan.flatbed_front_only": {
        "de": "Vom Vorlagenglas kommen die Seiten in Lesereihenfolge, ohne eigene Rückseiten.",
        "en": "Pages from the flatbed come in reading order, without separate back sides.",
    },
    "scan.feeder_bundle_open": {
        "de": "Das Bündel aus dem Einzug ist noch nicht vollständig. Bitte erst abschließen oder verwerfen.",
        "en": "The bundle from the feeder is not complete yet. Please finish or discard it first.",
    },
    "scan.simplex": {"de": "Dieser Stapel wird einseitig gescannt.", "en": "This batch is scanned single-sided."},
    "scan.flatbed_no_back": {
        "de": "Zu einem Bündel vom Vorlagenglas gibt es keine Rückseiten.",
        "en": "A bundle from the flatbed has no back sides.",
    },
    "scan.front_first": {"de": "Bitte zuerst die Vorderseiten scannen.", "en": "Please scan the front sides first."},
    "scan.back_complete": {
        "de": "Es sind schon so viele Rückseiten wie Vorderseiten gescannt.",
        "en": "As many back sides as front sides have already been scanned.",
    },
    "scan.sides_mismatch": {
        "de": "Vorder- und Rückseiten des Bündels passen nicht zusammen. Bitte erst die Rückseiten neu scannen "
        "oder das Bündel verwerfen.",
        "en": "The front and back sides of the bundle do not match. Please rescan the back sides first or discard "
        "the bundle.",
    },
    "scan.nothing_scanned": {"de": "Es ist noch keine Seite gescannt.", "en": "No page has been scanned yet."},
    "scan.bundle_incomplete": {
        "de": "Bündel {no} ist unvollständig: {front} Vorderseiten, {back} Rückseiten.",
        "en": "Bundle {no} is incomplete: {front} front sides, {back} back sides.",
    },
    "scan.nothing_to_discard": {
        "de": "Es gibt kein Bündel, das verworfen werden kann.",
        "en": "There is no bundle that can be discarded.",
    },
    "scan.single_page_flatbed_only": {
        "de": "Einzelne Seiten lassen sich nur in einem Bündel vom Vorlagenglas verwerfen.",
        "en": "Single pages can only be discarded in a bundle from the flatbed.",
    },
    # Messages of the device (app/scanner.py)
    "scanner.timeout": {
        "de": "Der Scanner hat nicht rechtzeitig geantwortet.",
        "en": "The scanner did not respond in time.",
    },
    "scanner.unreachable": {
        "de": "Der Scanner ist nicht erreichbar. Ist das Gerät eingeschaltet und im Netz?",
        "en": "The scanner cannot be reached. Is the device switched on and connected to the network?",
    },
    "scanner.http": {
        "de": "Der Scanner meldet HTTP {status} für {path}.",
        "en": "The scanner reports HTTP {status} for {path}.",
    },
    "scanner.too_large": {
        "de": "Die Antwort des Scanners ist unerwartet groß.",
        "en": "The scanner's response is unexpectedly large.",
    },
    "scanner.unreadable": {
        "de": "Die Antwort des Scanners ist nicht lesbar.",
        "en": "The scanner's response cannot be read.",
    },
    "scanner.no_job": {
        "de": "Der Scanner hat keinen Auftrag zurückgemeldet.",
        "en": "The scanner did not return a job.",
    },
    "scanner.busy": {
        "de": "Der Scanner ist gerade belegt. Bitte kurz warten und erneut starten.",
        "en": "The scanner is busy. Please wait a moment and start again.",
    },
    "scanner.no_paper": {"de": "Im Einzug liegt kein Papier.", "en": "There is no paper in the feeder."},
    "scanner.not_accepting": {
        "de": "Der Scanner nimmt den Auftrag nicht an ({condition}).",
        "en": "The scanner does not accept the job ({condition}).",
    },
    "scanner.refused": {
        "de": "Der Scanner lehnt den Auftrag ab (HTTP {status}).",
        "en": "The scanner rejects the job (HTTP {status}).",
    },
    "scanner.not_a_jpeg": {
        "de": "Der Scanner hat kein JPEG-Bild geliefert.",
        "en": "The scanner did not deliver a JPEG image.",
    },
    "scanner.image_too_large": {
        "de": "Der Scanner hat ein unerwartet großes Bild geliefert.",
        "en": "The scanner delivered an unexpectedly large image.",
    },
    "scanner.page_http": {
        "de": "Der Scanner meldet HTTP {status} beim Abholen der Seite.",
        "en": "The scanner reports HTTP {status} while fetching the page.",
    },
    "scanner.stays_busy": {
        "de": "Der Scanner liefert keine Seite, er meldet dauerhaft „belegt“.",
        "en": "The scanner does not deliver a page, it keeps reporting “busy”.",
    },
    "scanner.cover_open": {"de": "Die Klappe des Einzugs ist offen.", "en": "The feeder cover is open."},
    "scanner.jam": {"de": "Papierstau im Einzug.", "en": "Paper jam in the feeder."},
    # --- Review, crop ---------------------------------------------------
    "review.not_in_review": {
        "de": "Der Stapel ist nicht (mehr) in der Prüfung.",
        "en": "The batch is not in review (any more).",
    },
    "review.pages_mismatch": {
        "de": "Die Seitenliste passt nicht zum Stapel.",
        "en": "The page list does not match the batch.",
    },
    "analysis.review_only": {
        "de": "Die Analyse lässt sich nur während der Prüfung neu starten.",
        "en": "The analysis can only be restarted during review.",
    },
    "crop.four_values": {
        "de": "Ein Zuschnitt braucht vier Werte: links, oben, rechts, unten.",
        "en": "A crop needs four values: left, top, right, bottom.",
    },
    "crop.outside": {
        "de": "Der Zuschnitt liegt nicht innerhalb der Seite.",
        "en": "The crop is not within the page.",
    },
    "crop.too_small": {"de": "Der Zuschnitt ist zu klein.", "en": "The crop is too small."},
    # --- AI -------------------------------------------------------------
    # {provider} is the name of the service, itself a message (ai.provider.*). Batches stored before there was
    # a choice of provider lack the value: see DEFAULT_VALUES.
    "ai.provider.anthropic": {"de": "Anthropic-API", "en": "Anthropic API"},
    "ai.provider.openai": {"de": "OpenAI-API", "en": "OpenAI API"},
    "ai.provider.ollama": {"de": "Ollama-API", "en": "Ollama API"},
    "ai.provider.compatible": {"de": "KI-API unter {host}", "en": "AI API at {host}"},
    "ai.no_key": {
        "de": "Für die {provider} ist kein Schlüssel hinterlegt ({variable} in der .env).",
        "en": "No key is configured for the {provider} ({variable} in .env).",
    },
    "ai.no_address": {
        "de": "Für die {provider} ist keine Adresse hinterlegt ({variable} in der .env).",
        "en": "No address is configured for the {provider} ({variable} in .env).",
    },
    "ai.unexpected_analysis": {
        "de": "Die KI-Analyse ist an einem unerwarteten Fehler gescheitert (siehe Log).",
        "en": "The AI analysis failed with an unexpected error (see log).",
    },
    "ai.unexpected_sort": {
        "de": "Die Sortierung ist an einem unerwarteten Fehler gescheitert (siehe Log).",
        "en": "Sorting failed with an unexpected error (see log).",
    },
    "ai.truncated_or_unreadable": {
        "de": "Die Antwort der KI wurde abgeschnitten oder ist nicht lesbar. {hint}",
        "en": "The AI's response was cut off or cannot be read. {hint}",
    },
    "ai.truncated": {
        "de": "Die Antwort der KI wurde abgeschnitten. {hint}",
        "en": "The AI's response was cut off. {hint}",
    },
    "ai.hint_split": {"de": "Bitte SPLIT_WINDOW verkleinern.", "en": "Please reduce SPLIT_WINDOW."},
    "ai.hint_read": {
        "de": "Schon eine einzelne Seite war zu viel: Bitte sie prüfen und einen Bereich ohne sie sortieren.",
        "en": "Even a single page was too much: please check it and sort a range without it.",
    },
    "ai.hint_order": {
        "de": "Das geschah auch mit weniger Denktiefe. Bitte einen kleineren Bereich markieren und sortieren.",
        "en": "This also happened with less thinking effort. Please mark a smaller range and sort it.",
    },
    "ai.key_invalid": {
        "de": "Der Schlüssel für die {provider} ist ungültig.",
        "en": "The key for the {provider} is invalid.",
    },
    "ai.no_permission": {
        "de": "Der Schlüssel für die {provider} darf dieses Modell nicht nutzen.",
        "en": "The key for the {provider} is not allowed to use this model.",
    },
    "ai.model_missing": {"de": "Das Modell „{model}“ gibt es nicht.", "en": "The model “{model}” does not exist."},
    "ai.no_vision": {
        "de": "Das Modell „{model}“ kann keine Bilder lesen. Bitte ein Bildmodell eintragen (SPLIT_MODEL).",
        "en": "The model “{model}” cannot read images. Please set a vision model (SPLIT_MODEL).",
    },
    "ai.rate_limit": {
        "de": "Die {provider} meldet zu viele Anfragen (Rate-Limit). Bitte später neu starten.",
        "en": "The {provider} reports too many requests (rate limit). Please start again later.",
    },
    "ai.request_rejected": {
        "de": "Die {provider} hat die Anfrage abgelehnt: {message}",
        "en": "The {provider} rejected the request: {message}",
    },
    "ai.http": {
        "de": "Die {provider} meldet einen Fehler (HTTP {status}).",
        "en": "The {provider} reports an error (HTTP {status}).",
    },
    "ai.timeout": {
        "de": "Die {provider} hat nicht rechtzeitig geantwortet (Zeitüberschreitung).",
        "en": "The {provider} did not respond in time (timeout).",
    },
    "ai.unreachable": {"de": "Die {provider} ist nicht erreichbar.", "en": "The {provider} cannot be reached."},
    "ai.refused": {
        "de": "Die KI hat die Analyse dieser Seiten abgelehnt.",
        "en": "The AI declined to analyse these pages.",
    },
    "ai.unreadable": {
        "de": "Die Antwort der KI hat nicht die verlangte Form.",
        "en": "The AI's response does not have the requested form.",
    },
    "ai.no_answer": {
        "de": "Die KI hat keine auswertbare Antwort geliefert.",
        "en": "The AI did not deliver a usable response.",
    },
    "ai.verdicts_missing": {
        "de": "Die KI hat nicht für jede Seite genau ein Urteil geliefert.",
        "en": "The AI did not deliver exactly one verdict for every page.",
    },
    "ai.order_invalid": {
        "de": "Die KI hat eine Reihenfolge geliefert, in der Seiten fehlen oder doppelt vorkommen.",
        "en": "The AI returned an order in which pages are missing or occur twice.",
    },
    "ai.profiles_missing": {
        "de": "Die KI hat nicht für jede Seite genau einen Steckbrief geliefert.",
        "en": "The AI did not deliver exactly one profile for every page.",
    },
    "ai.cost_limit_analysis": {
        "de": "Die Kostengrenze für diesen Stapel ist erreicht, die Analyse wurde abgebrochen.",
        "en": "The cost limit for this batch has been reached, the analysis was stopped.",
    },
    "ai.cost_limit_sort": {
        "de": "Die Kostengrenze für diesen Stapel ist erreicht, die Sortierung wurde abgebrochen.",
        "en": "The cost limit for this batch has been reached, sorting was stopped.",
    },
    "ai.backward": {"de": "Abschnitt lag rückwärts im Stapel", "en": "Section was in reverse order in the batch"},
    # --- Sorting, dividing ------------------------------------------------
    "sort.range_mismatch": {
        "de": "Der markierte Bereich passt nicht zum Stapel.",
        "en": "The marked range does not match the batch.",
    },
    "sort.range_too_small": {
        "de": "Der Bereich braucht mindestens zwei Seiten, die nicht gelöscht sind.",
        "en": "The range needs at least two pages that are not deleted.",
    },
    "sort.review_only": {
        "de": "Sortieren lässt sich der Stapel nur während der Prüfung.",
        "en": "The batch can only be sorted during review.",
    },
    "sort.undo_review_only": {
        "de": "Die Sortierung lässt sich nur während der Prüfung zurücknehmen.",
        "en": "Sorting can only be undone during review.",
    },
    "sort.nothing_to_undo": {
        "de": "Für diesen Stapel gibt es keine Sortierung, die sich zurücknehmen lässt.",
        "en": "There is no sorting for this batch that can be undone.",
    },
    "sort.snapshot_mismatch": {
        "de": "Der gesicherte Stand passt nicht mehr zum Stapel.",
        "en": "The saved state no longer matches the batch.",
    },
    "divide.review_only": {
        "de": "Teilen lässt sich der Stapel nur während der Prüfung.",
        "en": "The batch can only be split during review.",
    },
    "divide.foreign_page": {
        "de": "Die Seite gehört nicht zu diesem Stapel.",
        "en": "The page does not belong to this batch.",
    },
    "divide.first_page": {
        "de": "Vor der ersten Seite lässt sich der Stapel nicht teilen.",
        "en": "The batch cannot be split before the first page.",
    },
    # --- Import, Paperless ----------------------------------------------
    "import.review_only": {
        "de": "Die Übernahme lässt sich nur aus der Prüfung starten.",
        "en": "The import can only be started from review.",
    },
    "import.no_documents": {
        "de": "Es gibt kein Dokument, das übernommen werden kann.",
        "en": "There is no document that can be imported.",
    },
    "import.unexpected": {
        "de": "Das Dokument ließ sich nicht übergeben (unerwarteter Fehler, siehe Log).",
        "en": "The document could not be imported (unexpected error, see log).",
    },
    "import.default_title": {"de": "{name} – Dokument {no}", "en": "{name} – Document {no}"},
    "import.note_label": {"de": "Herkunft", "en": "Source"},
    "batch.part": {"de": "Teil", "en": "Part"},
    "import.note_missing": {
        "de": "Importiert, aber die Herkunftsnotiz fehlt: {error}",
        "en": "Imported, but the source note is missing: {error}",
    },
    "import.not_in_time": {
        "de": "Paperless hat das Dokument nicht rechtzeitig verarbeitet. „Erneut versuchen“ prüft den Stand noch "
        "einmal.",
        "en": "Paperless did not process the document in time. “Try again” checks the status once more.",
    },
    "import.duplicate": {
        "de": "Von Paperless abgelehnt: Das Dokument ist bereits vorhanden.",
        "en": "Rejected by Paperless: the document already exists.",
    },
    "import.paperless_says": {"de": "Paperless meldet: {message}", "en": "Paperless reports: {message}"},
    "import.not_retryable": {
        "de": "Dieses Dokument lässt sich nicht erneut versuchen.",
        "en": "This document cannot be retried.",
    },
    "paperless.timeout": {
        "de": "Paperless hat nicht rechtzeitig geantwortet (Zeitüberschreitung).",
        "en": "Paperless did not respond in time (timeout).",
    },
    "paperless.unreachable": {"de": "Paperless ist nicht erreichbar.", "en": "Paperless cannot be reached."},
    "paperless.token": {
        "de": "Paperless lehnt den API-Token ab (401).",
        "en": "Paperless rejects the API token (401).",
    },
    "paperless.permission": {
        "de": "Dem Paperless-Benutzer fehlt ein Recht für {method} {path} (403).",
        "en": "The Paperless user lacks a permission for {method} {path} (403).",
    },
    "paperless.http": {
        "de": "Paperless meldet HTTP {status} für {method} {path}: {text}",
        "en": "Paperless reports HTTP {status} for {method} {path}: {text}",
    },
    "paperless.no_json": {
        "de": "Paperless hat für {path} keine lesbare Antwort geliefert (kein JSON).",
        "en": "Paperless did not deliver a readable response for {path} (no JSON).",
    },
    "paperless.tag_missing": {
        "de": "Der Tag „{name}“ existiert in Paperless nicht oder ist für den Benutzer nicht sichtbar.",
        "en": "The tag “{name}” does not exist in Paperless or is not visible to the user.",
    },
    "paperless.no_task": {
        "de": "Paperless hat beim Hochladen keine Task-ID geliefert.",
        "en": "Paperless did not return a task ID on upload.",
    },
    "paperless.processing_failed": {
        "de": "Paperless konnte das Dokument nicht verarbeiten.",
        "en": "Paperless could not process the document.",
    },
    # --- Settings, connections ------------------------------------------
    "status.no_token": {
        "de": "Kein API-Token hinterlegt (PAPERLESS_API_TOKEN).",
        "en": "No API token configured (PAPERLESS_API_TOKEN).",
    },
    "status.no_key": {
        "de": "Kein API-Schlüssel hinterlegt ({variable}).",
        "en": "No API key configured ({variable}).",
    },
    "status.no_address": {
        "de": "Keine Adresse hinterlegt ({variable}).",
        "en": "No address configured ({variable}).",
    },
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
    template = entry.get(language) or entry[DEFAULT]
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
