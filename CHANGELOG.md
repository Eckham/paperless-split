# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.1] - 2026-12-11

- Updated: anthropic 2.18.0, fastapi 0.165.2, openai 3.66.0, pikepdf 10.18.4
- The image is now based on Python 3.15 (was 3.13)

## [0.3.0] - 2026-12-08

- Every language is now one folder, `locales/<code>/`, with interface texts, server messages, AI request texts and
  prompts. A new language needs no code change: copy `locales/en/`, translate, done. The language switch in the
  header shows whatever languages the server has. A text missing in a language shows the English one
- Changed: the built-in prompts moved from `prompts/<language>/` to `locales/<language>/`. Whoever sets
  `PROMPT_DIR` is not affected (same layout below it). `GET /api/config` names the languages (`languages`), new
  route `GET /api/locales/{code}` for the interface texts
- `tools/compare_split.py` and `tools/compare_sort.py` keep the prices from `PRICE_*_USD_PER_MTOK` as long as
  the setting names the configured model; before, they refused every model without a built-in price. The JSON
  output of `compare_split.py` names the deviation `deviation`
- Documentation: the OpenAI-compatible and the Ollama provider have been tested with a local vision model on real
  batches; both stay experimental
- Internal: the code is grouped into packages (`app/api/` with one router per area, `app/jobs/` with one module
  per use case, `app/imaging/`, `app/ai/`), and every public name has a docstring checked by ruff

## [0.2.0] - 2026-12-01

- Other AI providers besides Anthropic, chosen with `AI_PROVIDER`: `openai` for the OpenAI API and every server
  that speaks its Chat Completions dialect (`OPENAI_BASE_URL`), and `ollama` for a local model. Both are
  **experimental**: they are tested against fakes only and not yet measured on real batches. Existing
  installations keep running unchanged. See [docs/configuration.md](docs/configuration.md#ai-provider)
- The settings name the provider, where the page images go, and whether the model can be used; a model without a
  price shows no cost
- Changed: AI error messages name the provider. `GET /api/status` reports the AI connection as `connections.ai`
  (was `connections.anthropic`) and, like `GET /api/config`, names the provider (`ai_provider`, `ai_host`,
  `ai_free`). `state.json` gains `ai.provider`
- Updated dependencies (anthropic 2.14, fastapi 0.165, httpx 0.29, pikepdf 10.18.3, pydantic 2.14.4, uvicorn 0.55)
  and the GitHub Actions used for CI and releases

## [0.1.0] - 2026-12-01

First public release.

- Batches from three sources: scanning from the browser via eSCL/AirScan (feeder and flatbed), PDF upload, and an
  inbox folder for document scanners
- Interleaving of front and back sides scanned in two passes, with detection of double feeds
- AI suggestions for split points (Anthropic API) with a cost limit per batch
- Review with rotate, delete, move, crop, undo/redo, keyboard operation and a wide view
- Blank page detection, deskewing and contrast enhancement for faint print, all lossless and without AI
- AI sort on request: reading order and upright pages, for the whole batch or a marked range, with undo
- Dividing a batch in two
- Import into paperless-ngx with optional tags for a classifier, a source note, duplicate handling and retry
- German and English interface, messages and prompts
