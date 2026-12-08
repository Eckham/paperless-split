"""Multilingual support: language folders (locales/), messages, request texts, prompts per language, API."""

from __future__ import annotations

import json
import re
import shutil
import string
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import locales
from app.ai.ai_texts import ai_text
from app.ai.sorter import PageProfile, describe
from app.config import Settings
from app.main import create_app
from app.messages import DEFAULT, LANGUAGES, TEXTS, M, Message, language_from, message_from, text, translate
from app.models import Batch
from app.store import Store
from tests.test_api import HEADERS, FakeWorker, upload_pdf

APP = Path(__file__).resolve().parent.parent / "app"
PROMPTS = locales.ROOT
FOLDERS = locales.LANGUAGES


def placeholders(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


# --- Catalogues -------------------------------------------------------------


def test_every_language_folder_is_a_language() -> None:
    assert set(LANGUAGES) == set(FOLDERS) >= {"de", "en"}
    for code, folder in FOLDERS.items():
        assert folder.name and folder.locale.lower().startswith(code), code
        assert folder.title_examples, code


@pytest.mark.parametrize("language", sorted(FOLDERS))
def test_every_language_has_every_message_with_the_same_placeholders(language: str) -> None:
    reference = FOLDERS[locales.REFERENCE].server
    texts = FOLDERS[language].server
    assert set(texts) == set(reference)
    for code, template in reference.items():
        assert texts[code].strip(), code
        assert placeholders(texts[code]) == placeholders(template), code


def test_every_code_in_use_is_in_the_catalogue() -> None:
    in_use = set()
    for file in APP.rglob("*.py"):
        in_use |= set(re.findall(r'\bM\(\s*"([a-z_.]+)"', file.read_text(encoding="utf-8")))
    assert in_use, "keine Meldungen gefunden"
    assert in_use - set(TEXTS) == set()


def test_ai_texts_have_the_same_keys_and_placeholders_in_every_language() -> None:
    reference = FOLDERS[locales.REFERENCE].ai
    for folder in FOLDERS.values():
        assert set(folder.ai) == set(reference), folder.code
        for key, template in reference.items():
            assert placeholders(folder.ai[key]) == placeholders(template), f"{folder.code}: {key}"
    assert ai_text("xx", "page", n=3) == "Seite 3"  # unknown language: default language


def test_a_missing_entry_falls_back_to_english(monkeypatch) -> None:
    monkeypatch.setitem(TEXTS, "page.missing", {"en": TEXTS["page.missing"]["en"]})
    assert text("page.missing", "de") == "This page does not exist."
    monkeypatch.delitem(FOLDERS["de"].ai, "page")
    assert ai_text("de", "page", n=3) == "Page 3"


def test_a_language_is_only_a_folder(tmp_path: Path) -> None:
    for code in ("de", "en"):
        shutil.copytree(PROMPTS / code, tmp_path / code)
    shutil.copytree(PROMPTS / "en", tmp_path / "xx")
    meta = json.loads((tmp_path / "xx" / "language.json").read_text(encoding="utf-8"))
    (tmp_path / "xx" / "language.json").write_text(json.dumps({**meta, "name": "Test"}), encoding="utf-8")
    (tmp_path / "notes").mkdir()  # not a language folder
    found = locales.load(tmp_path)
    assert list(found) == ["de", "en", "xx"]
    assert found["xx"].name == "Test" and found["xx"].server == FOLDERS["en"].server
    assert found["xx"].name_of("de") == "German"
    # A language that does not list the name of another uses that language's own name
    assert replace(FOLDERS["de"], language_names={}).name_of("en") == "English"


def test_the_reference_language_must_exist(tmp_path: Path) -> None:
    shutil.copytree(PROMPTS / "de", tmp_path / "de")
    with pytest.raises(ValueError, match="reference"):
        locales.load(tmp_path)
    (tmp_path / "en").mkdir()
    (tmp_path / "en" / "language.json").write_text('{"name": "English"}', encoding="utf-8")
    with pytest.raises(ValueError, match="locale"):
        locales.load(tmp_path)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_language_has_all_prompts(language: str, settings: Settings) -> None:
    names = {p.name for p in (PROMPTS / DEFAULT).glob("*.md")}
    assert names == {"split_prompt.md", "sort_profile_prompt.md", "sort_order_prompt.md"}
    assert {p.name for p in (PROMPTS / language).glob("*.md")} == names
    for name in names:
        file = (PROMPTS / language / name).read_text("utf-8")
        loaded = settings.prompt(name.removesuffix(".md"), language)
        # the loaded prompt is the file, except for the placeholders for the title language
        assert loaded[:200] == file[:200] and "{title_" not in loaded
        if "{title_" not in file:
            assert loaded == file


def test_prompts_keep_the_values_of_the_answer() -> None:
    """Field names and values of the structured answers control the service and are the same in every language."""
    for name in ("split_prompt.md", "sort_profile_prompt.md", "sort_order_prompt.md"):
        values = {s: set(re.findall(r"`([a-z_]+)`", (PROMPTS / s / name).read_text("utf-8"))) for s in LANGUAGES}
        assert all(values[s] == values[DEFAULT] for s in LANGUAGES), name


def test_titles_follow_the_instance_language_in_every_prompt(settings: Settings) -> None:
    german_instance = replace(settings, default_language="de")
    english_instance = replace(settings, default_language="en")
    assert "**in German**" in german_instance.prompt("split_prompt", "en")
    assert "„Rechnung Stadtwerke" in german_instance.prompt("split_prompt", "en")
    assert "auf Deutsch" in german_instance.prompt("split_prompt", "de")
    assert "**in English**" in english_instance.prompt("split_prompt", "en")
    assert "auf Englisch" in english_instance.prompt("split_prompt", "de")
    assert "short English phrase" in english_instance.prompt("split_prompt", "en")
    for instance in (german_instance, english_instance):
        for language in LANGUAGES:
            assert "{title_" not in instance.prompt("split_prompt", language)


def test_prompt_of_a_missing_language_is_the_default(settings: Settings, tmp_path: Path) -> None:
    (tmp_path / "de").mkdir()
    (tmp_path / "de" / "split_prompt.md").write_text("german", encoding="utf-8")
    assert replace(settings, prompt_dir=tmp_path).prompt("split_prompt", "en") == "german"


# --- Messages ---------------------------------------------------------------


def test_message_in_both_languages_and_as_text() -> None:
    m = M("scan.limit", max=400)
    assert m.text("de") == "Die Grenze von 400 Seiten je Stapel ist erreicht."
    assert m.text("en") == "The limit of 400 pages per batch has been reached."
    assert str(m) == m.text("de")
    with pytest.raises(KeyError):
        M("gibt.es.nicht")


def test_nested_message_follows_the_language() -> None:
    m = M("import.note_missing", error=M("paperless.unreachable"))
    assert m.text("en") == "Imported, but the source note is missing: Paperless cannot be reached."
    # This is how it is stored in state.json and how it comes back out
    saved = json.loads(m.model_dump_json())
    assert translate({"a": [saved]}, "en") == {"a": [m.text("en")]}
    assert text("import.note_missing", "en", error=saved["values"]["error"]) == m.text("en")


def test_ai_messages_name_the_provider() -> None:
    ollama = M("ai.unreachable", provider=M("ai.provider.ollama"))
    assert ollama.text("de") == "Die Ollama-API ist nicht erreichbar."
    assert ollama.text("en") == "The Ollama API cannot be reached."
    other = M("ai.timeout", provider=M("ai.provider.compatible", host="llm.example.org"))
    assert other.text("en") == "The AI API at llm.example.org did not respond in time (timeout)."


def test_ai_messages_stored_before_there_were_providers_still_read() -> None:
    # state.json of an older batch: the message has no value for the provider, it meant the Anthropic API
    stored = {"code": "ai.unreachable", "values": {}}
    assert translate(stored, "de") == "Die Anthropic-API ist nicht erreichbar."
    assert translate({"code": "ai.http", "values": {"status": 529}}, "en") == (
        "The Anthropic API reports an error (HTTP 529)."
    )
    assert "ANTHROPIC_API_KEY" in translate({"code": "ai.no_key", "values": {}}, "en")
    # A value that is given wins over the default
    assert "OPENAI_API_KEY" in M("status.no_key", variable="OPENAI_API_KEY").text("de")


def test_translate_leaves_other_things_alone() -> None:
    data = {"code": "kein.code", "values": {}}, {"code": "scan.limit"}, "Text", 3, None
    assert translate(list(data), "en") == list(data)


def test_message_from_exception() -> None:
    assert message_from(ValueError(M("page.missing"))) == M("page.missing")
    assert message_from(ValueError("fremder Text")) == "fremder Text"


def test_language_from_header() -> None:
    assert language_from("en") == "en" and language_from("EN-gb") == "en" and language_from("de-DE") == "de"
    assert language_from("fr") == DEFAULT and language_from("") == DEFAULT and language_from(None) == DEFAULT


def test_description_of_the_profiles_per_language() -> None:
    profile = PageProfile(
        page=1, top_edge="top", blank_or_separator=False, sender="Stadtwerke", document_type="", date="",
        identifiers="", page_label="", role="attachment", opening_words="Sehr geehrte", closing_words="",
        starts_mid_text=True, ends_mid_text=False,
    )  # fmt: skip
    assert (
        describe([profile], {0: 1})
        == "Seite 1 (Blatt 1) | Rolle: attachment | Absender: Stadtwerke | beginnt mitten im Text mit „Sehr geehrte“"
    )
    assert (
        describe([profile], {0: 1}, "en")
        == "Page 1 (sheet 1) | Role: attachment | Sender: Stadtwerke | begins mid-text with “Sehr geehrte”"
    )


# --- API --------------------------------------------------------------------


@pytest.fixture
def client(settings: Settings):
    settings = replace(settings, paperless_api_token="", anthropic_api_key="", scanner_url="")
    with TestClient(create_app(settings, FakeWorker())) as c:
        yield c, Store(settings.data_dir)


def test_api_errors_in_the_language_of_the_request(client) -> None:
    c, _ = client
    empty = {"name": " ", "mode": "single"}
    assert c.post("/api/batches", headers=HEADERS, data=empty).json()["detail"] == "Bitte einen Stapelnamen angeben."
    english = c.post("/api/batches", headers={**HEADERS, "X-Language": "en"}, data=empty)
    assert english.status_code == 422 and english.json()["detail"] == "Please enter a batch name."
    # Responses before the route (guard) and unknown batches as well
    assert c.post("/api/batches", headers={"X-Language": "en"}, data=empty).json()["detail"].startswith("Requests are")
    assert (
        c.get("/api/batches/abc", headers={"X-Language": "en"}).json()["detail"]
        == "This batch does not exist (any more)."
    )
    assert c.get("/api/gibtsnicht", headers={"X-Language": "en"}).json()["detail"] == "Unknown API path."


def test_pdf_error_names_the_file_in_english(client) -> None:
    c, _ = client
    reply = c.post(
        "/api/batches",
        headers={**HEADERS, "X-Language": "en"},
        data={"name": "x", "mode": "single"},
        files=[("files", ("Urlaub.jpg", b"JFIF kein pdf", "image/jpeg"))],
    )
    assert reply.status_code == 422 and reply.json()["detail"] == "“Urlaub.jpg” is not a PDF file."


def test_batch_gets_the_language_of_the_interface(client, tmp_path: Path) -> None:
    c, store = client
    c.headers["X-Language"] = "en"
    sid = upload_pdf(c, tmp_path, [1, 3], [4, 2]).json()["id"]
    assert store.load(sid).language == "en"
    del c.headers["X-Language"]
    sid = upload_pdf(c, tmp_path, [1, 3], [4, 2]).json()["id"]
    assert store.load(sid).language == "de"


def test_stored_messages_in_the_language_of_the_request(client, tmp_path: Path) -> None:
    c, store = client
    sid = upload_pdf(c, tmp_path, [1, 3], [4, 2]).json()["id"]
    with store.edit(sid) as batch:
        batch.ai.error = M("ai.truncated", hint=M("ai.hint_split"))
    english = c.get(f"/api/batches/{sid}", headers={"X-Language": "en"}).json()
    assert english["ai"]["error"] == "The AI's response was cut off. Please reduce SPLIT_WINDOW."
    assert english["metrics"]["ai_error"] == english["ai"]["error"]
    german = c.get(f"/api/batches/{sid}").json()
    assert german["ai"]["error"] == "Die Antwort der KI wurde abgeschnitten. Bitte SPLIT_WINDOW verkleinern."
    assert c.get("/api/batches", headers={"X-Language": "en"}).json()[0]["ai_error"] == english["ai"]["error"]


def test_old_batches_with_german_text_still_load(client, tmp_path: Path) -> None:
    c, store = client
    sid = upload_pdf(c, tmp_path, [1, 3], [4, 2]).json()["id"]
    file = store.data_dir / "batches" / sid / "state.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    data.pop("language")
    data["error"] = "Alter Text"
    data["ai"]["error"] = "Alte Meldung"
    file.write_text(json.dumps(data), encoding="utf-8")
    batch = store.load(sid)
    assert isinstance(batch, Batch) and batch.language == "de" and batch.ai.error == "Alte Meldung"
    assert c.get(f"/api/batches/{sid}", headers={"X-Language": "en"}).json()["ai"]["error"] == "Alte Meldung"


def test_message_stays_a_message_when_saved(client, tmp_path: Path) -> None:
    c, store = client
    sid = upload_pdf(c, tmp_path, [1, 3], [4, 2]).json()["id"]
    with store.edit(sid) as batch:
        batch.error = M("pdf.no_scans")
    assert isinstance(store.load(sid).error, Message)


def test_interface_learns_the_languages_and_fetches_their_texts(client) -> None:
    c, _ = client
    languages = c.get("/api/config").json()["languages"]
    assert {"code": "de", "name": "Deutsch", "locale": "de-DE"} in languages
    assert [entry["code"] for entry in languages] == list(FOLDERS)
    reply = c.get("/api/locales/de")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-cache"
    assert reply.json()["header"]["batches"] == "Stapel"
    assert c.get("/api/locales/zz").status_code == 404
    assert c.get("/api/locales/..%2Fen").status_code == 404
