# Working with batches

Prefer watching? The [video walkthrough](https://youtu.be/qKxcZUF309A) explains what PaperlessSplit does and how the web interface works.

A **batch** is one stack of paper that went through the scanner in one go and contains many documents. A document
must never be spread over two batches.

## Scanning from the browser

"New batch" → "From the scanner". The server drives the feeder itself; there is nothing to press at the device.

1. Remove staples and divide the folder into **bundles** of at most as many sheets as the feeder holds, always at a
   document boundary.
2. Insert a bundle, "Scan front sides". The pages appear as thumbnails as they arrive. Clicking a thumbnail shows
   the page large (arrow keys browse, Esc closes).
3. Turn the whole stack over without re-sorting, insert it again, "Scan back sides". The back side of the last
   sheet comes first; that is the normal case and preselected.
4. The service compares the page counts at once. If they match, continue with "Scan next bundle" or
   "Done, analyse".

| Situation | What to do |
|---|---|
| Paper jam or "Cancel" | The scanned pages are kept. Insert the remaining sheets, "Continue scanning" appends |
| Fewer back sides than front sides | Usually a double feed: "Rescan back sides". If the rest is still in the feeder: "Scan more back sides" |
| More back sides than front sides | A double feed among the front sides: "Discard bundle" and scan both sides again |
| "There is no paper in the feeder" | Insert the sheets as far as they will go and start again |

Only the last bundle can be changed. A batch you have started stays in the overview as "Scanning" and can be
continued later. In one-sided mode there is no "back sides" step; every pass is appended.

Colour or greyscale and 300 or 200 dpi are chosen per batch. The scanner delivers one JPEG per page; it is
embedded into the PDF unchanged and arrives in Paperless that way.

### From the flatbed

Whatever does not fit through the feeder (stapled, till receipts, ID cards, delicate items) goes on the glass:
"Scan from flatbed" scans one page and appends it. A flatbed bundle keeps its pages **in reading order**: first
the front side, then turn the sheet over if needed and scan the back side as the next page. Bundles from the feeder
and from the flatbed can be mixed in one batch. The scan is always A4; crop smaller items afterwards.

### Cropping

In the large view of a page (while scanning and in the review), "Crop" opens a frame that you drag by its handles
or move. "Detect content" places it around the printed area, "Remove crop" shows the whole page again.

A crop **hides, it does not remove**: in the PDF the page is limited to the cutout, viewers and Paperless show
only that, but the image data of the margin stays in the file. It is not suitable for redacting.

## Uploading PDFs

For stacks that already exist as PDF: "New batch" → "Upload PDF files". Two-sided means two files (front sides,
then the back sides after turning the stack over), one-sided means one or more files in scan order. If front and
back have different page counts, the feeder usually pulled two sheets at once: rescan that pass.

If you like, put a separator sheet between two documents (a patch-T sheet or a blank coloured sheet). The AI
recognises it from the image, marks it for deletion and splits there with confidence.

## From a document scanner (inbox folder)

A duplex document scanner that scans to a network folder needs nothing done in the interface:
see [scanners.md](scanners.md). About ten seconds after the transfer ends, the file becomes a batch
"Scan <date time>" marked "From the inbox folder". Preparation and analysis run by themselves.

**Rename the batch:** the pen next to the name opens the name field. The name becomes the note "Source" in
Paperless, so ideally it is the name of the paper folder. This works until the import starts.

If a bundle lay in the feeder the wrong way round, it arrives backward as a whole: the last sheet first and, on
two-sided sheets, the back side before the front side; the pages may be upside down as well. "Sort pages (AI)"
in the review fixes that; there is no need to scan again.

## The review

- **Scissors** between two pages: split there. "Merge with previous document" removes a split.
- **Click a page:** preview on the right with rotate, delete, move and split.
- **Uncertain spots** are marked yellow. "Split is correct" or "Belongs together" confirms the suggestion.
  "Uncertain only" hides everything else.
- **Drag:** drop a page on another page to insert it before that one; drop it on "to the end" to append it to the
  document.
- **Blank pages and separator sheets** are greyed out and not imported. "Restore" brings them back.
- **Title:** a provisional title. If it is empty, the document is called "<batch> – Document n".
- **Do not import:** the document stays in the batch but does not go to Paperless.
- **Enlarge:** click the preview, the button or the key `V`. The same keys and buttons work there.
- **Wide view:** in windows from 1700 px, the button "Wide view" (key `B`) uses the whole width: document list on
  the left, the page at full window height in the middle, its tools on the right.
- Changes are saved after a short pause. Undo works until you leave the page.

Keyboard: `←` `→` change page, `T` split, `R` rotate, `G` straightening on/off, `K` contrast, `Del` delete,
`V` enlarge, `Ctrl+Z` undo, `Ctrl+Y` redo, Shift+click marks a range, `B` wide view.

### Straightening and contrast

Pages that were fed in at an angle are straightened during preparation, without AI, measured on the text lines
(for a skew of 0.3° to 5°). The preview then says "Straightened by 0.9°"; "Straightening off" or `G` shows and
imports the page as it came from the scanner. In the PDF the page is only displayed rotated; the image data
stays unchanged.

Pages with faint print (dot-matrix printers, carbon copies on coloured paper) are detected the same way and
their contrast is raised. The key `K` switches between **White** (text darker, paper white; the default),
**Paper colour** (only the text darker) and **Off**. Again only the display changes: the image gets an
instruction in the PDF, the data stays as scanned.

### Sorting pages (AI)

The button puts the whole batch into reading order by content and turns upside-down or sideways pages upright.
It is meant for batches that got mixed up: inserted the wrong way round, sheets shuffled, one sheet in the wrong
place. Sorting **never runs by itself**, only when you press the button after looking at the batch.

- A section that lies backward as a whole (page numbers 48, 47, 46 …) is reversed by the service itself, across
  all sheets and documents.
- Moved and rotated pages carry a mark; clicking the page names the reason in the preview.
- **Undo sorting** restores the state before completely: order, rotations, split points and titles.
- Split points and titles are discarded by the sort and suggested again. Crops, straightening, contrast and
  deleted pages stay.
- If the AI finds nothing to change or fails, the batch stays as it was.
- **Sorting only a range:** "From this page" and "Up to this page" in the preview mark a contiguous range;
  Shift+click on a second page is quicker. The button is then called "Sort range (AI)". The AI reads, orders and
  rotates only those pages, and suggests split points only there.
- The AI is cautious: attachments filed behind their main document stay where they are, and a page whose place
  the content does not show clearly stays put. Check the result at the marks.

### Splitting a batch in two

"Split batch before this page" turns one batch into two, for instance to import a finished part already. A
confirmation says how many pages stay, how many go and what the new batch is called. The pages keep their page
numbers. **This cannot be undone**, and an earlier AI sort can no longer be undone afterwards either.

## Import

If tags for a classifier are configured (`TAG_MANUAL`, `TAG_AUTO`), you choose before the start:

| Choice | Tag | Effect |
|---|---|---|
| Review suggestions one by one | `TAG_MANUAL` | you confirm the classifier's suggestions |
| Classify automatically | `TAG_AUTO` | the classifier applies its suggestions without asking |
| Do not classify | none | the documents only land in the inbox of Paperless |

Every document gets the note "Source: <batch name>". If Paperless rejects a document as a duplicate, the list
shows it with a link to the existing document. After an error a single document can be retried. Once the import
has started, the split is fixed. Imported batches are deleted after 30 days.

## Privacy and costs

For the split suggestions, downscaled images of all non-blank pages go to the configured AI provider: by default
the Anthropic API, otherwise the service or the Ollama server you set
([configuration.md](configuration.md#ai-provider)). "Settings" names where they go. The originals stay on your
server. The overview shows the cost per batch, "Settings" the total. A cost limit per batch
(`SPLIT_MAX_COST_USD`, default 2 $) stops the analysis; the batch can then still be split by hand.

"Sort pages (AI)" sends the same downscaled images again (rotated pages twice) and then, as text, what the AI
read on each page (sender, date, numbers, first and last words). It uses the same model and the same cost limit.

Measured in November 2026 on real household paperwork with `claude-haiku-5-5` at effort `high`: about 0.03 US
cents per page for splitting and about 0.1 cents per page for sorting. `claude-sonnet-5-5` cost about fifteen
times as much per page and found the same split points in a small sample. There are no measurements for other
providers; with a model that has no price (Ollama) no cost is counted and the cost limit does not apply.
