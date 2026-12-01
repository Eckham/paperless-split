# What is stored where

There is no database. Everything is in the data directory (`/data` in the container):

```
batches/<id>/state.json     the batch: status, pages in reading order, split points, AI hints, documents
batches/<id>/merged.pdf     all pages after merging, never changed afterwards
batches/<id>/thumb/         thumbnails, one JPEG per page
batches/<id>/large/         preview images
batches/<id>/thumb_raw/, large_raw/   the same without deskewing, only for skewed pages
batches/<id>/documents/     the PDFs handed to Paperless
batches/<id>/scan/          while scanning: one JPEG per page, per bundle and side
costs.json                  AI costs per month; kept when batches are deleted
inbox-rejected.json         rejected files from the inbox folder (at most 50 entries)
tmp/                        uploads in progress
```

`state.json` is readable JSON. The most important fields:

| Field | Meaning |
|---|---|
| `schema_version` | version of this layout |
| `status` | `scan`, `preparing`, `analyzing`, `review`, `importing`, `imported`, `failed` |
| `source` | `upload`, `scanner` or `inbox`; for `inbox`, `source_file` names the file |
| `mode` | `two_pass` (front and back sides scanned separately) or `single` |
| `pages[]` | the pages in reading order |
| `pages[].id` | page number in `merged.pdf`, never changes |
| `pages[].doc_start` | a document starts with this page; it carries `title` and `excluded` |
| `pages[].removed`, `removed_reason` | marked for deletion: `blank`, `separator` or `manual` |
| `pages[].rotation` | additional clockwise rotation |
| `pages[].crop` | `[left, top, right, bottom]` in fractions of the page, or `null` |
| `pages[].skew`, `deskew` | measured skew in degrees and whether it is corrected |
| `pages[].faint`, `contrast` | measurements of faint print and the chosen enhancement: `white`, `paper`, `off` |
| `pages[].ai` | the AI's verdict on the spot before the page: `confidence`, `reason`, `ok` |
| `suggestion[]` | the pages as the AI suggested them, for "Reset to AI suggestion" |
| `documents[]` | fixed when the import starts: pages, rotations, crops, status, Paperless task and document ID |
| `sort` | the last AI sort: affected range, moved and rotated pages, the state before for undo, cost |
| `ai` | provider, model, tokens, cost and error of the last full analysis |
| `scan` | while scanning: bundles with their page counts, the current run and its outcome |

Messages are stored as a code with values (`{"code": "scan.cancelled", "values": {}}`) and translated when they
are delivered, so a batch can be read in either language.

Pages are never re-encoded. Rotation, crop, deskewing and contrast are applied when the document PDF is written:
as page rotation, as `MediaBox`/`CropBox`, as a rotation matrix around the page content and as a `/Decode` array
on the image. A crop hides the rest of the page; it does not remove it from the file and is not suitable for
redacting.

Batches divided with "Split batch" share `merged.pdf` and the images as hard links. Their page numbers are
therefore not consecutive from 1.
