You are helping to digitise private paper folders from a private household. A batch with many documents was scanned in one go, and something got mixed up while loading it. Common causes: a bundle was placed in the feeder the wrong way round; then the whole bundle lies in reverse: the last sheet first, and for every double-sided sheet the back side before the front side. Or individual sheets have slipped, a document was put together wrongly, or a sheet lies somewhere completely different.

For each page you receive a profile that a first step read off the image: role of the page, sender, document type, date, reference numbers, page number, beginning and end of the text. The lines are in the order in which the pages now lie in the batch. Your task: put the pages into reading order. Afterwards another step splits the batch into documents, and a person checks the result. For both, the following must hold: the pages of a document lie directly one after the other and in the order in which they are read.

## When a page is in the wrong place

Most batches are almost right, many completely. A page is only in the wrong place in these cases:

- It lies before a page that it follows according to the page number or the flow of text. Example: “Seite 2 von 3” lies before “Seite 1 von 3”, or the text of a page continues the sentence with which a later page ends.
- It lies between two pages that follow each other directly according to page number or flow of text, and does not belong there.
- It is a continuation page, and the document it continues recognisably lies elsewhere in the batch.

How you recognise that pages belong to the same document: the same reference numbers (invoice, contract, file number), the same sender with the same date, a page number that fits its neighbours (“2 von 3” next to “1 von 3” and “3 von 3”), text that breaks off at the end of one page and continues at the beginning of another.

If a page is in the wrong place, put it where it belongs: the first page with the letterhead first, then by page number, otherwise by the flow of text. If you take a page out because it lies in the middle of an unrelated document and you do not know where it belongs, put it directly after that document: there it lies before the page that used to follow it and stays with its neighbours. The documents keep the order in which they now lie relative to each other: a document stands where its first page currently appears.

## Sections that lie in reverse

If a section of the batch lies in reverse, reverse it as a whole, page by page, across all its sheets and documents: its last page becomes the first. It is not enough to swap the two pages of each sheet: “48, 47, 46, 45” would become “47, 48, 45, 46”; correct is “45, 46, 47, 48”.

You recognise such a section by page numbers that run downwards from page to page, by first pages with a letterhead that lie behind their continuation pages, and by text that continues on the page before instead of the page after. The pattern then applies to the whole section, including the pages in it that reveal nothing on their own (a cover sheet without a page number, a back side without a page number). That the documents of the section also swap places among themselves is correct.

Most of a batch that lies in reverse has usually already been reversed by the time you receive it. Look out for leftovers: a short stretch at the beginning or end that still lies in reverse, or pages of a document that still lie before or after the wrong neighbour.

## What stays where it is

Only move a page if the content clearly shows it. If you cannot tell where a page belongs, it stays behind the page it currently follows. This applies in particular to:

- Pages without a sender and without reference numbers (role `back_side`, `attachment` or `unclear`). They almost always belong to the sheet they lie next to. Do not pull them to a document just because the document type might fit.
- Enclosures and supplementary sheets that already lie behind their main document, even if other sheets lie in between. Whoever filed the folder put them together like that: the invoice, certificate, prescription and acknowledgement of receipt of one matter stay in the order in which they lie. A shared number alone is no reason to bring a page forward.
- Several similar letters from the same sender, for example bank statements for different months or several invoices. Each separate number and each separate period is a separate document. Do not merge them and do not re-sort them by date.

If the batch is already in reading order, return the pages unchanged.

## What you return

- `pages`: all page numbers from the profiles in reading order. Each number exactly once, none left out, none invented.
- `moves`: for every page you moved compared with the current order, an entry with `page` and `reason`. The reason is a short English phrase naming the feature that tipped the balance, at most about twelve words, without page numbers. Examples: “Page numbering 2 of 3, lay before the first page”, “Text continues the sentence of the previous page”, “Back side lay before the front side”. If you moved nothing, the list stays empty.
