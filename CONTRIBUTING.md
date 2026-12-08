# Contributing

Thanks for looking into the code. This is a hobby project, so answers may take a while, but bug reports, device
reports and pull requests are welcome.

## Before you start

- For anything larger than a fix, open an issue first and describe what you want to do.
- Never attach scans of real documents to issues or tests. A drawn page that shows the problem is enough; the
  tests build all their pages themselves (`tests/conftest.py`).

## Running the checks

```bash
tools/test.sh          # ruff, pytest and node --test, all in containers
tools/test.sh python   # only ruff + pytest
tools/test.sh js       # only the JavaScript checks
```

Only Docker is needed on the host. CI runs the same script.

To look at the interface, start a throwaway instance with its own data directory:

```bash
docker build -t paperless-split:dev .
docker run --rm -p 127.0.0.1:18080:8080 -v "$PWD/tmp-data":/data paperless-split:dev
```

Without an API key the analysis fails with a message and the batch goes to review, which is enough for most work
on the interface.

## Layout

| Path | Content |
|---|---|
| `app/main.py` | FastAPI app: middleware, error handling, wiring of the routers, static interface |
| `app/api/` | REST API under `/api`, one router per area (`batches`, `scan`, `review`, `importing`, `system`); `context.py` hands settings, store and worker to the routes |
| `app/config.py` | settings from environment variables |
| `app/models.py` | data model (batch, page, document) and the rules of splitting; `app/api/schemas.py` holds the other API request bodies |
| `app/store.py` | storage: `state.json`, `merged.pdf` and images per batch |
| `app/jobs/` | background work, one module per use case (`scan`, `prepare`, `analyze`, `sort`, `divide`, `importer`, `cleanup`); `worker.py` runs them in queues and threads |
| `app/scanner.py` | scanner via eSCL |
| `app/inbox.py` | inbox folder |
| `app/imaging/` | PDF handling and page measurements, all without AI (`pdf_ops`, `blank`, `skew`, `contrast`) |
| `app/ai/` | AI split and AI sort (`splitter`, `sorter`, request texts in `ai_texts`): windows, checks, ordering; no knowledge of the provider |
| `app/llm/` | AI providers behind one interface (`base.py`): Anthropic, OpenAI-compatible, Ollama |
| `app/paperless.py` | Paperless API |
| `app/locales.py`, `app/messages.py`, `app/ai/ai_texts.py` | language folders read at start; server messages and request texts |
| `locales/<language>/` | everything one language needs: interface texts, server messages, AI request texts, prompts ([locales/README.md](locales/README.md)) |
| `app/static/` | interface: HTML, CSS, JavaScript modules without a build step |
| `tests/`, `tests/js/` | pytest and `node --test` |
| `tools/` | test script and measurement tools for the AI part |

[CLAUDE.md](CLAUDE.md) describes the architecture and a list of pitfalls in more detail. It is written for AI
coding assistants but reads just as well for humans.

## Rules

- **Never re-encode pages.** PDFs are only reordered, rotated and cut with pikepdf; scanned JPEGs are embedded
  unchanged. Rendering is for previews and the AI only.
- **No visible text in the code.** Interface texts go through `t()` with an entry in `ui.json` of **every**
  folder under `locales/`. Server messages are `M("code", …)` with an entry in every `server.json`. The tests
  check that the catalogues match.
- **Rules that exist twice stay in sync.** The review model lives in `app/models.py` and
  `app/static/js/reviewmodel.js`, the contrast calculation in `app/imaging/contrast.py` and `contrastmodel.js`, the crop
  validation in `models.validate_crop` and `cropmodel.js`. Change both, and both test suites.
- **Texts never go through `innerHTML`.** Batch names and AI texts are foreign input; use `h()` from `dom.js`.
- **No secrets** in code, logs or the repository.
- **Docstrings in Google style** for every public module, class, function and method (ruff rules `D`, checked
  in CI; tests are exempt). Write what a reader cannot see in the signature: purpose, why, units, side effects.
  Add `Args:`, `Returns:` and `Raises:` sections where they help, not by rote.
- Changes to prompts or to the fields of the AI answers change what the model does. Measure before and after with
  `tools/compare_split.py` and `tools/compare_sort.py` and put the numbers into the pull request.
- Keep `state.json` readable by older versions' data: new fields need defaults. A change that breaks old files
  needs a migration and a higher `schema_version`.

## Adding a language

A language is a folder; no code changes. Details in [locales/README.md](locales/README.md).

1. Copy `locales/en/` to `locales/<code>/` (two-letter code) and translate every file in it.
2. Run `tools/test.sh`: it checks keys, placeholders and plural forms against English.
3. Measure the prompts on real batches with the comparison tools (`--language <code>`).

## Style

Python is formatted and linted with ruff (line length 120). JavaScript follows the existing code: ES modules,
two spaces, single quotes, pure functions in the `*model.js` files so that they can be tested without a DOM.
Comments explain why, not what.
