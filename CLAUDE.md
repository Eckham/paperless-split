# CLAUDE.md – PaperlessSplit

Service that splits scanned stacks of paper into documents with the help of an AI model, lets a person review the
result and imports the documents into paperless-ngx. Purpose and usage: [README.md](README.md) and
[docs/](docs/). Contribution rules: [CONTRIBUTING.md](CONTRIBUTING.md).

## Rules

- **Before every commit:** `tools/test.sh` (ruff, pytest, node --test; everything runs in containers).
- **Language:** code, comments and documentation are English. Public names get a Google-style docstring (ruff `D`).
  The interface is multilingual (German, English): no visible text is hard-coded. Everything a language needs is
  in its folder `locales/<code>/`: interface texts (`ui.json`, used via `t()` from `app/static/js/i18n.js`),
  server messages (`server.json`, used as `M("code", …)`), AI request texts (`ai.json`) and the prompts (`*.md`).
  A new text goes into **every** folder. The tests check that all catalogues match English.
- **Never re-encode pages:** PDFs are only reordered, rotated and divided with pikepdf, scanned JPEGs are embedded
  unchanged. Rendering is for previews and the AI only. Deskewing only rotates the display of the page (rotation
  matrix around the page content), contrast enhancement only sets a `/Decode` array on the image object.
- **No secrets** in code, logs or git. `.env` is ignored, the template is `.env.example`.
- **Stored state stays readable:** new fields in `app/models.py` need defaults. A breaking change needs a
  migration and a higher `schema_version`.
- **AI changes are measured:** prompts and the fields of the structured answers steer the model. Before and after
  a change run `tools/compare_split.py` and `tools/compare_sort.py` (they cost API credit).

## Architecture in brief

- State per batch as `state.json` (`app/store.py`), no database. One uvicorn worker, four background threads
  (`jobs.Worker`): preparation/analysis, import, scanner and inbox folder.
- Status sequence: (`scan` →) `preparing` → `analyzing` → `review` → `importing` → `imported`; `failed` only if the
  preparation fails. If the AI fails, the batch still goes to `review` (`ai.error` set).
- **Scanning** (`source = "scanner"`): `app/scanner.py` speaks eSCL, `jobs.scan_side` fetches the pages as JPEG
  into the last bundle (`batch.scan`). Front and back sides are interleaved per bundle; the PDF is only built in
  the preparation (`pdf_ops.pdf_from_jpegs`, JPEG embedded unchanged). A new bundle only comes into being on the
  server with the next scan (`models.scan_begin`); "Next bundle" is only a state of the view until then. The rule
  for "bundle complete" exists in `app/models.py` and in `app/static/js/scanmodel.js`.
- **Flatbed:** a bundle with `flatbed = true` keeps its pages in reading order under `front`, never has back sides
  and is not interleaved (`jobs.scan_pages`).
- **Inbox folder** (`source = "inbox"`, `app/inbox.py`): `Inbox.check` (every 5 s from the worker) turns every
  settled file into a batch in mode `single` and copies it for that (not move: a crash halfway must not cost the
  scan). Upload and inbox create batches via `Store.create_from_files`. Rejected files move to `rejected/`, the
  ledger is `inbox-rejected.json`.
- **Review model:** a page with `doc_start = true` starts a document and carries its `title` and `excluded`. The
  first page always starts. The same rules apply in the browser (`reviewmodel.js`) and on the server
  (`app/models.py`): change both and both test suites. The review keeps its state in the browser and saves the
  whole page list via `PUT /api/batches/{id}/review`; the server only checks that these are exactly the pages of
  the batch.
- **Deskew** (`skew` = measured angle in degrees counter-clockwise, `deskew` = apply): `app/imaging/skew.py` measures in
  the preparation on the preview image (projection profile, Pillow only). `merged.pdf` stays untouched. Skewed
  pages have two previews: `large`/`thumb` deskewed, `large_raw`/`thumb_raw` as scanned. In the PDF
  `pdf_ops.straighten` wraps the page content in a rotation matrix at import. The crop refers to the deskewed
  page: rotate first, then set the boxes.
- **Contrast** (`faint` = measurements or `null`, `contrast` = `white` | `paper` | `off`): `app/imaging/contrast.py`
  measures on the preview image, only for pages that are scanned images (`pdf_ops.contrast_pages`). Blank pages
  and skew are measured on the enhanced image. The stretch is linear per channel between black and white point
  (`contrast.levels`), in four places with the same numbers: blank/skew/AI image (`contrast.apply`), preview in
  the browser (SVG filter from `contrastfilter.js`, numbers from `contrastmodel.js`) and PDF (`pdf_ops.enhance`).
  Whoever changes the calculation changes `contrast.py`, `contrastmodel.js` and both test suites.
- **Crop** (`crop` = `[left, top, right, bottom]` in fractions 0–1): refers to the page as the preview shows it,
  i.e. **before** the user's rotation. Validated in two places (`models.validate_crop`, `cropmodel.js`). In the
  PDF `pdf_ops.create_document` only limits `MediaBox` and `CropBox`; the image data stays.
- **AI providers** (`app/llm/`): `AI_PROVIDER` picks one of three adapters behind the interface in `base.py`
  (`Provider.ask` for one request with a structured answer, `check` for the settings page). `splitter` and
  `sorter` build requests from neutral parts (`TextPart`, `ImagePart`) and never see an SDK. `anthropic_api.py`:
  `client.beta.messages.parse(output_format=…)`. `openai_api.py`: `client.chat.completions.parse(response_format=…)`
  for the OpenAI API and compatible servers. `ollama_api.py`: plain `httpx` against `/api/chat` with `format` =
  JSON schema. Every adapter translates the errors of its API into `AiError` with a message that names the
  provider (`ai.provider.*`).
  The interface learns about the provider from `/api/config` and `/api/status` (`ai_provider`, `ai_host`,
  `ai_free`, `connections.ai.kind`); every text that depends on it comes from `app/static/js/aimodel.js`.
- **AI split** (`app/ai/splitter.py`): the batch is asked in overlapping windows; in the overlap the later window
  wins except for its first page.
- **AI sort** (`app/ai/sorter.py`, only on request from the review): (1) a profile per page from the image, in
  windows of at most 8 pages, read concurrently; (2) the same once more, rotated, for pages that are not upright;
  (3) one request with only the text of all profiles for the order. Between (2) and (3) the service itself
  reverses sections that lie backward according to the profiles (`sorter.backward_sections`).
  `POST /api/batches/{id}/sort` saves the state (`jobs.begin_sort` → `batch.sort.before*`) and sets the status to
  `analyzing` with `progress.step = "sorting"`; there is no batch status of its own. `jobs.sort_batch` runs in the
  analysis thread and afterwards calls `analyze_batch`. Deleted pages stay behind the page they were behind
  (`sorter.slot_in`). `…/sort/undo` restores pages, suggestion and AI state.
- **Sorting a range:** the same route with `{from_page, to_page}`; `jobs.range_of` turns that into the pages in
  between (`sort.page_range`, empty = whole batch). Afterwards `analyze_batch` judges only the range
  (`sort.analysis_pending`); the last non-deleted page before it goes into the request as context, its verdict is
  discarded.
- **Dividing a batch:** `POST /api/batches/{id}/divide` with `{before_page}` (`jobs.divide_batch`), before that
  `GET …/divide?before_page=` for the confirmation. The pages keep their numbers, so the new batch gets the whole
  `merged.pdf` as a hard link and the images of its pages (`Store.branch_off`). There is no merging back.
- **Import:** `jobs.import_batch` creates `documents/NNN.pdf`, uploads, polls the Paperless task and attaches the
  note. Creating, uploading and polling run without the batch lock; the result is recorded briefly under the lock.
- **Languages:** `app/locales.py` finds the language folders at start (English is the reference and must be
  complete; a missing entry elsewhere falls back to it). The interface knows no language by name: it gets the list
  from `/api/config` (`languages`), picks one (`i18n.js`: remembered in `localStorage`, else
  `navigator.languages`, else English), fetches its `ui.json` from `/api/locales/{code}` before drawing, and sends
  it with every request in the header `X-Language`. The middleware puts it into the context variable `messages.current_language`; the response class `LocalizedResponse` and the
  handler for `HTTPException` replace every message (`{"code", "values"}`) with its text. So `state.json` holds
  codes instead of texts. `DEFAULT_LANGUAGE` is the language of the instance: logs, requests without the header,
  batches from the inbox folder, and everything that goes to Paperless (titles, note). `batch.language` is the
  language of the AI reasons.
- Writing API calls need the header `X-Requested-With` and, if sent, an `Origin` that is the app's own (or listed
  in `ALLOWED_ORIGINS`).

## Pitfalls

- **Anthropic SDK 2.x and OpenAI SDK 3.x** build on `httpx2`, not `httpx`. The Paperless client and the Ollama
  adapter use `httpx`; both are installed. Build SDK exceptions in tests with `httpx2.Request`.
- **Providers differ in what a request may carry.** Only Anthropic gets an output limit (`max_tokens`) and always
  an effort. The OpenAI adapter sends `reasoning_effort` only if `SPLIT_EFFORT` is set and no output limit at all:
  compatible servers and models without reasoning reject parameters they do not know. The ladder of efforts for
  the retry of the ordering request comes from `Provider.effort_levels`; an effort outside it is asked once.
- **Ollama, context:** the adapter uses the native API because only it takes `options.num_ctx`; the
  OpenAI-compatible endpoint ignores it. A prompt longer than the context is cut off without an error, the adapter
  can only warn in the log when prompt and answer fill the context. Images go with a message as a whole, so every
  page travels as its own user message ("Page n" plus image).
- **Ollama, load:** requests run one at a time (`llm.base.CONCURRENCY`); the first one also loads the model, hence
  the long timeout.
- **Messages stored before there were providers** carry no `provider` value. `messages.DEFAULT_VALUES` fills it in
  with the Anthropic API when such a message is rendered; a default must not have placeholders that default
  again.
- **A model without a price** (`Settings.ai_free`: Ollama, or both prices 0) costs nothing, so the cost limit
  never applies; its analyses are still counted in the ledger.
- **Models:** no forced tool call, no `temperature`, no `thinking: disabled` with the current models. Haiku models
  have no server-side fallback; `app/ai/splitter.py` leaves `fallbacks` and the beta header out there. Prices per
  model are in `MODEL_PRICES` (`app/config.py`); a model without an entry needs both `PRICE_*` variables.
- **Truncated answers:** if a structured answer breaks off at the output limit, `client.beta.messages.parse`
  already fails while parsing the JSON; you never see `stop_reason`. `splitter.ask_model` turns that into an
  `AiError`. Thinking counts towards the output limit: profiles for 20 pages at effort `high` did not fit into
  16,000 tokens, hence `sorter.WINDOW_MAX`. A truncated read window is halved and asked again; the ordering
  request is repeated with one level less effort and starts at `medium` above `ORDER_FULL_UP_TO` pages.
- **Divided batches:** page numbers of a batch are no longer consecutive from 1, and `merged.pdf` contains more
  pages than `batch.pages`. Nothing may infer the pages of the batch from the page count of the file. The parts
  share files as hard links: never overwrite a batch file in place, always write anew and rename.
- **Dividing and sorting:** the saved state of a sort covers all pages, so `divide_batch` discards it in the old
  batch.
- **Range, suggestion and restart:** `sort.analysis_pending` makes sure a restart in the middle of the range
  analysis judges only the range again; without it `analyze_batch` would discard all split points.
- **AI sort, orientation:** the model reliably recognises upside-down printed pages but takes handwritten forms
  without running text for upright either way. Hence `sorter.batch_rotation`: if at least two thirds of the pages
  need the same rotation, the rest is read rotated as well and follows the batch if the model considers it
  upright that way too.
- **AI sort, sheets:** only for batches from the inbox folder does the ordering request learn which pages are
  front and back of one sheet (pages 2n-1 and 2n of the file, `sorter.sheet_numbers`). With two passes the pair
  depends on the interleaving and may itself be the mistake.
- **AI sort, backward sections:** a bundle put into a duplex feeder the wrong way round arrives page by page in
  reverse. Evidence between neighbouring pages (`sorter.evidence`): page numbers that fall or rise by one, and on
  the same sheet any direction or the role. "2, 1" and "1, 2" between two sheets do not count. A section is
  reversed from three pieces of evidence more for than against (`REVERSE_THRESHOLD`). The ordering request numbers
  pages and sheets from 1 as they lie after the reversal and translates the answer back.
- **pypdfium2 is not thread-safe:** render only in the analysis thread. Thumbnails while scanning are therefore
  made by Pillow directly from the JPEG.
- **eSCL quirks** (seen on an HP M277dw): with an empty feeder the device answers the job with 201 and aborts it
  itself, so query the feeder first. `NextDocument` blocks until the sheet is scanned and reports 404 when the
  feeder is empty. The job's `Location` may name another port: use only the path.
- **Deskew, sign:** an angle that PIL rotates counter-clockwise with `rotate()` is the matrix
  `[cos sin -sin cos]` in the PDF, with and without the page's `/Rotate`. `skew.measure` deliberately searches 1°
  beyond `DESKEW_MAX_DEG`, otherwise a page at 7° would be "half" deskewed by 5°.
- **Contrast, `/Decode` outside 0 to 1:** the values are outside on purpose; viewers clamp the result. Checked
  with pdfium, Ghostscript, pdf.js and OCRmyPDF.
- **pikepdf repairs truncated PDFs** and then reports only the pages that are there. Whether a file is complete is
  told by the end marker `%%EOF` (`inbox.has_eof_marker`), not by the page count.
- **Import, document PDF:** `import_batch` creates `documents/NNN.pdf` only if the file is missing (same content
  → Paperless recognises a second upload as a duplicate). Therefore `create_document` writes `.tmp` first and
  renames, and the file is deleted when Paperless aborts the processing.
- **Deleting during work:** `Store.delete` refuses (`BatchBusy`, 409) while a document is `waiting` or `running`.
  During preparation and analysis deleting is allowed; a thread that still saves an image afterwards recreates
  the directory without `state.json`. `Store.__init__` removes such directories at the next start.
- **Inbox after a crash:** a batch remembers size and modification time of its source file (`source_stamp`). If
  the same file is still in the folder after a crash, it is only removed.
- **Size limit:** `MAX_UPLOAD_MB` applies to every writing API call, up front with `Content-Length`, while
  reading the body without it (`main.SizeLimit`).
- **Order of routes:** `/api/batches/{id}/pages/{page}/content` must come before the general image route
  `/pages/{page}/{kind}` (both in `app/api/batches.py`), and the catch-all route for unknown API paths in
  `app/main.py` after all routers.
- **Paperless profile** (`/api/profile/`) names no user; the version is in the header `X-Version`.
- **Interface, redrawing:** the batch overview is rebuilt every 4 s and stands still while a name field is open.
  The left column of the scan view is only rebuilt when its state changes. The lightbox (`lightbox.js`) is a
  `<dialog>` outside the redrawn areas and is only updated. Otherwise focus and clicks get lost.
- **Interface, texts:** `Element.append()` does not flatten lists and writes `null` as text; use `h()` or
  `appendTo()` from `dom.js`. Never set texts via `innerHTML`: batch names and AI texts are foreign input. Do not
  fix texts when a module loads (they would keep the language from the start); fetch them with `t()` when drawing.
- **Wide view:** CSS alone does the layout, triggered by the class `wideview` on `body`. The limit of 1700 px
  exists three times: in both `@media` rules and as `MIN_WIDTH_PX` in `widemodel.js`.
- **DOM names look like words:** `alt`, `lang`, `kind`, `tag` and friends are HTML and API names, not
  identifiers to rename or translate.
- **Looking at the interface without a desktop:** start a test container with its own data directory, then drive
  headless Chromium through the DevTools protocol (`chromium --headless --remote-debugging-port=9222`) from a
  `node` container with `--network host`. `confirm()` halts the page: answer `Page.javascriptDialogOpening` with
  `Page.handleJavaScriptDialog`.

## Known gaps

- The English prompts have been measured on a small sample only; other languages not at all.
- The OpenAI-compatible and the Ollama provider ran against a real local vision model (27B, served by llama.cpp)
  on a few confirmed batches only: split and sort end to end, answers valid, quality not measured on a larger
  sample. Not tested against the OpenAI API itself. Prompts, window sizes and `OLLAMA_NUM_CTX` are not tuned for
  local models. Request cost of a truncated answer is not counted for any provider.
- Sorting: for one-sided letters without page numbers there is no evidence for a backward section. Above roughly
  120 non-blank pages the ordering request may hit the output limit even at reduced effort.
- Scanning has been tested on one eSCL device. Paper jams and cancelling mid-scan are covered by the fake device
  in `tests/conftest.py` only.
- A crop is not a redaction: the image data of the margin stays in the file.
- No built-in authentication; see [SECURITY.md](SECURITY.md).
