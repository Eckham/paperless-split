# Configuration

All settings are environment variables. `docker-compose.yml` reads them from `.env`; `.env.example` is the
template. After a change run `docker compose up -d`.

## Required

| Variable | Meaning |
|---|---|
| `PAPERLESS_BASE_URL` | address of paperless-ngx as the container reaches it |
| `PAPERLESS_API_TOKEN` | API token of the Paperless user, see [paperless-setup.md](paperless-setup.md) |
| `ANTHROPIC_API_KEY` | Anthropic API key (with another [AI provider](#ai-provider): its settings instead) |

## Deployment

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | host port, bound to `127.0.0.1` |
| `DATA_PATH` | Docker volume | host directory for the data |
| `PUID`, `PGID` | `1000` | user and group the container runs as |
| `TZ` | UTC | time zone, e.g. `Europe/Berlin`; used for batch names and dates |
| `PAPERLESS_PUBLIC_URL` | = `PAPERLESS_BASE_URL` | address of Paperless for links in the browser |
| `ALLOWED_ORIGINS` | empty | origins that may send writing requests, comma-separated. Empty: only the address the page was loaded from |
| `DEFAULT_LANGUAGE` | `en` | language of the instance, `de` or `en`: document titles and the note in Paperless, batches from the inbox folder, logs, API responses without a language header. The interface follows each browser |

## AI

| Variable | Default | Meaning |
|---|---|---|
| `AI_PROVIDER` | `anthropic` | `anthropic`, `openai` or `ollama`, see [AI provider](#ai-provider) |
| `SPLIT_MODEL` | `claude-haiku-5-5` | model for split and sort suggestions. Required for `openai` and `ollama`, which have no default |
| `SPLIT_EFFORT` | `high` | thinking effort. Anthropic: `low`, `medium`, `high`, `xhigh`, `max`. Other providers: empty by default, which leaves it to the model |
| `PRICE_INPUT_USD_PER_MTOK`, `PRICE_OUTPUT_USD_PER_MTOK` | list price | price per million tokens. Required for every model except `claude-haiku-5-5` and `claude-sonnet-5-5`, otherwise the service does not start; `0` if the model costs nothing. With `ollama` the default is `0` |
| `AI_TIMEOUT_SECONDS` | 180, Ollama 600 | time one request may take |
| `SPLIT_WINDOW` | `20` | pages per request |
| `SPLIT_OVERLAP` | `2` | pages two consecutive requests share |
| `SPLIT_IMAGE_PX` | `1000` | long edge of the page images sent to the model |
| `SPLIT_MAX_COST_USD` | `2.00` | cost limit per batch. The analysis stops there; the batch can still be split by hand |
| `PROMPT_DIR` | built in (`/srv/locales`) | folder with the prompts per language (`<folder>/<language>/split_prompt.md` …), for trying your own |

Before switching the provider, the model or the effort, `tools/compare_split.py` and `tools/compare_sort.py`
measure settings against batches whose split you have already confirmed. They change nothing but cost API credit;
the usage is in the head of each file.

### AI provider

PaperlessSplit was developed and measured with the Anthropic API. The other two providers are **experimental**:
the prompts and the window sizes are tuned for Claude. Both have been tested with a local 27B vision model on a
few real batches: split and sort run end to end with valid answers, but the quality has not been measured on a
larger sample, and a local model needs several seconds per page. Whatever you choose, the model must be able to
read images and to answer in a given JSON schema. Before relying on a model, measure it with the tools above;
with a free model (both prices 0) they cost nothing.

**Anthropic** (default)

```
ANTHROPIC_API_KEY=sk-ant-...
```

**OpenAI, or any server that speaks the OpenAI Chat Completions API** (OpenRouter, LM Studio, vLLM, …)

| Variable | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | empty | API key. May stay empty for a local server behind `OPENAI_BASE_URL` |
| `OPENAI_BASE_URL` | the OpenAI API | base address of a compatible server, including `/v1` |

```
AI_PROVIDER=openai
OPENAI_API_KEY=sk-...
SPLIT_MODEL=gpt-5-mini
PRICE_INPUT_USD_PER_MTOK=0.25      # look the prices of your model up; they are not built in
PRICE_OUTPUT_USD_PER_MTOK=2.00
```

`SPLIT_EFFORT` is only sent when you set it (as `reasoning_effort`); models without reasoning reject it, and a
local server may accept only the levels its chat template knows (one model in the tests took `low`, `medium` and
`xhigh` and answered `high` with HTTP 500). No output limit is sent. The server must support structured outputs
(`response_format` with a JSON schema).

**Ollama** (a model on your own hardware)

| Variable | Default | Meaning |
|---|---|---|
| `OLLAMA_BASE_URL` | empty | address of the Ollama server as the container reaches it, e.g. `http://ollama:11434` |
| `OLLAMA_NUM_CTX` | `16384` | context size in tokens the server is asked for |

```
AI_PROVIDER=ollama
OLLAMA_BASE_URL=http://ollama:11434
SPLIT_MODEL=qwen2.5vl:7b           # any vision model you have pulled
SPLIT_WINDOW=6
```

- PaperlessSplit talks to Ollama's own API, not its OpenAI-compatible one, because only the former takes the
  context size. A prompt that does not fit into the context is cut off by Ollama **without an error**, and the
  model then judges pages it never saw. Every page image costs context; if the log warns that the context is
  full, raise `OLLAMA_NUM_CTX` (needs memory) or lower `SPLIT_WINDOW` and `SPLIT_IMAGE_PX`. The values above are
  starting points, not measured recommendations.
- "Settings" checks that the model exists and reports if it cannot read images.
- `SPLIT_EFFORT` becomes Ollama's `think`: a level the model knows (`low`, `medium`, `high`), or `off`/`on`.
  Empty leaves it to the model.
- Requests run one after the other, and no cost is counted; the cost limit therefore never applies.

## Import

| Variable | Default | Meaning |
|---|---|---|
| `TAG_MANUAL` | empty | tag for "review suggestions one by one", e.g. `paperless-gpt` |
| `TAG_AUTO` | empty | tag for "classify automatically", e.g. `paperless-gpt-auto` |
| `DEFAULT_TAG_MODE` | `none` | preselection in the import: `manual`, `auto` or `none` |
| `PAPERLESS_GPT_URL` | empty | link shown after the import when suggestions are to be reviewed |
| `NOTE_ENABLED` | `true` | attach the note "Source: <batch name>" to every document |
| `RETENTION_DAYS` | `30` | imported batches are deleted after this many days |

Without `TAG_MANUAL` and `TAG_AUTO` the import offers no choice and tags nothing.

## Scanner

| Variable | Default | Meaning |
|---|---|---|
| `SCANNER_URL` | empty | address of an eSCL/AirScan device, e.g. `http://192.0.2.31`. Empty hides scanning |
| `SCAN_DPI` | `300` | default resolution, `200` or `300` |
| `SCAN_COLOR` | `color` | default, `color` or `gray` |

## Inbox folder

| Variable | Default | Meaning |
|---|---|---|
| `INBOX_DIR` | empty | folder inside the container that is watched for PDFs. Empty switches the watcher off |
| `INBOX_SETTLE_SECONDS` | `10` | a file is taken once it has been unchanged for this long |
| `INBOX_SHARE` | empty | address of the share, only displayed in the settings |

## Page processing

| Variable | Default | Meaning |
|---|---|---|
| `BLANK_THRESHOLD` | `0.005` | share of dark area below which a page counts as blank |
| `DESKEW` | `true` | straighten pages scanned at an angle |
| `DESKEW_MIN_DEG`, `DESKEW_MAX_DEG` | `0.3`, `5` | range of the skew that is corrected |
| `CONTRAST` | `true` | raise the contrast of faint pages |
| `CONTRAST_MIN_GAIN` | `1.65` | from which possible gain a page counts as faint; higher means fewer pages |
| `MAX_UPLOAD_MB` | `500` | size limit of an upload |
| `MAX_PAGES` | `400` | page limit per batch |
