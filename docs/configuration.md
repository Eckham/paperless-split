# Configuration

All settings are environment variables. `docker-compose.yml` reads them from `.env`; `.env.example` is the
template. After a change run `docker compose up -d`.

## Required

| Variable | Meaning |
|---|---|
| `PAPERLESS_BASE_URL` | address of paperless-ngx as the container reaches it |
| `PAPERLESS_API_TOKEN` | API token of the Paperless user, see [paperless-setup.md](paperless-setup.md) |
| `ANTHROPIC_API_KEY` | Anthropic API key |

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
| `SPLIT_MODEL` | `claude-haiku-5-5` | model for split and sort suggestions |
| `SPLIT_EFFORT` | `high` | thinking effort: `low`, `medium`, `high`, `xhigh`, `max` |
| `PRICE_INPUT_USD_PER_MTOK`, `PRICE_OUTPUT_USD_PER_MTOK` | list price | price per million tokens. Required for models other than `claude-haiku-5-5` and `claude-sonnet-5-5`, otherwise the service does not start |
| `SPLIT_WINDOW` | `20` | pages per request |
| `SPLIT_OVERLAP` | `2` | pages two consecutive requests share |
| `SPLIT_IMAGE_PX` | `1000` | long edge of the page images sent to the model |
| `SPLIT_MAX_COST_USD` | `2.00` | cost limit per batch. The analysis stops there; the batch can still be split by hand |
| `PROMPT_DIR` | built in | folder with the prompts per language, for trying your own |

Before switching the model or the effort, `tools/compare_split.py` and `tools/compare_sort.py` measure settings
against batches whose split you have already confirmed. They change nothing but cost API credit; the usage is in
the head of each file.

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
