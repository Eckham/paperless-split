# Languages

Every language of PaperlessSplit is one folder here, named with its two-letter code (`de`, `en`, …). The service
finds the folders when it starts; nothing in the code lists them. English (`en/`) is the reference: it must be
complete, and a text missing in another language shows the English one.

## What is in a folder

| File | What it holds | Used by |
|---|---|---|
| `language.json` | `name` (the language in itself, for the switch), `locale` (dates and numbers, e.g. `de-DE`), `language_names` (the other languages in this language), `title_examples` (example document titles) | server and interface |
| `ui.json` | texts of the web interface, grouped by view | browser (`/api/locales/<code>`) |
| `server.json` | messages of the server (errors, states), one entry per code | `app/messages.py` |
| `ai.json` | short texts the service puts into AI requests | `app/ai/ai_texts.py` |
| `split_prompt.md`, `sort_profile_prompt.md`, `sort_order_prompt.md` | instructions for the AI model | `Settings.prompt` |

## Adding a language

1. Copy `en/` to a new folder with the two-letter code of the language and translate every file in it.
2. Run `tools/test.sh`. It checks that every file has the same keys and placeholders as English and that plural
   entries have every form the language needs.
3. The prompts steer the AI model. Measure them on real batches with `tools/compare_split.py --language <code>`
   and `tools/compare_sort.py --language <code>` before relying on them.

## Rules for translators

- **Placeholders** in braces (`{pages}`, `{name}`) stay exactly as they are; only their position may change.
- **Plurals** in `ui.json` are objects with one entry per form of the language (`one`, `other`; Polish also
  `few` and `many`, and so on, as `Intl.PluralRules` names them). `{n}` may be left out of the singular.
- **Prompts:** field names and values of the AI answers (written in backticks, e.g. `` `top_edge` ``) control the
  service and stay in English.
- **Titles go to Paperless** in the language of the instance (`DEFAULT_LANGUAGE`), whatever language the prompt
  is in. The prompts therefore use `{title_language}` (filled from `language_names`) and `{title_examples}`
  (filled from `title_examples` of the instance language).
- **File names in messages:** `pdf.file_name` puts the file name into the quotation marks of the language; in
  the inbox folder `pdf.the_file` replaces it.
- **AI providers in messages:** `{provider}` is the name of the service, itself a message (`ai.provider.*`).

## Terms

The English terms the interface uses, with the German ones they stand for:

| English | German |
|---|---|
| batch | Stapel |
| bundle | Bündel |
| split point | Trennstelle |
| review | Prüfen |
| import | Übernahme |
| inbox folder | Eingangsordner |
