# Troubleshooting

`docker compose logs --tail=50` shows what the service is doing. "Settings" → "Check connections" tests Paperless
and the AI provider.

| Symptom | Cause and remedy |
|---|---|
| Every action fails with "Requests from this origin are not allowed" | The address in the browser differs from the host the app sees, usually because of a proxy that rewrites the host. Set `ALLOWED_ORIGINS` to the address in the browser |
| Settings: Paperless "Not connected" | The container cannot reach `PAPERLESS_BASE_URL`: wrong address or no common Docker network, see [installation.md](installation.md) |
| Import: "Paperless rejects the API token (401)" | Token missing or user deleted: [paperless-setup.md](paperless-setup.md), step 2 |
| Import: "… lacks a permission … (403)" | Check the permissions of the user, step 1. For the note, the user needs change permission on the document, step 4 |
| Import: "The tag … does not exist in Paperless or is not visible" | Create the tag or grant the user view permission on it |
| Document "Duplicate" | Paperless already knows the content. The link opens the existing document. Nothing to do |
| Document stays at "not processed in time" | Paperless was busy. "Try again" only asks for the state and does not upload twice |
| "Paperless reports: … No space left on device" | The disk of the Paperless host is full. Free space, then "Try again": after an error in Paperless the document is uploaded anew |
| Batch stays in "Preparing" or "AI analysis running" | Look at the log. After a restart of the container the service resumes unfinished batches by itself |
| "AI analysis failed" | Read the message (key, rate limit, timeout, cost limit). In the review, "Restart AI analysis" or split by hand |
| "The AI's response was cut off" | Lower `SPLIT_WINDOW`; when sorting, mark a smaller range |
| "The AI's response does not have the requested form" (OpenAI-compatible, Ollama) | The model or the server does not keep to the JSON schema. Use a model that supports structured outputs; with a compatible server check that it supports `response_format` with a JSON schema |
| "The AI did not deliver exactly one verdict for every page" with Ollama | Usually the prompt did not fit into the context and was cut off (the log warns "context … is full"). Raise `OLLAMA_NUM_CTX` or lower `SPLIT_WINDOW` |
| "The model … cannot read images" | `SPLIT_MODEL` names a text-only model. Pull and set a vision model |
| Ollama: "did not respond in time" | The first request also loads the model. Raise `AI_TIMEOUT_SECONDS`, lower `SPLIT_WINDOW` |
| "The scanner cannot be reached" | Device off, asleep or at a different address. Test: `curl http://<address>/eSCL/ScannerStatus` |
| "The scanner is busy" | A job is running at the device (copy, scan from another computer). Wait and start again |
| "Scan interrupted" / paper jam | Clear the jam, put the remaining sheets back, "Continue scanning". Compare the number of thumbnails with the paper |
| Fewer back sides than front sides | Usually two sheets were pulled in together: "Rescan back sides" |
| Scan from the document scanner does not appear | "Settings" → "Inbox folder": if the file is listed under "Currently in the folder", it is still arriving or incomplete and is rejected after two minutes. If nothing is listed, the file never reached the folder: check destination and login at the device |
| "A file from the inbox folder was not accepted" | The settings name the reason. "arrived incomplete": network interruption, scan again. "not a PDF": choose PDF at the device. Too many pages: scan in smaller parts or raise `MAX_PAGES`. The file is in the subfolder `rejected` |
| The same file from the inbox folder becomes a batch again and again | The service cannot delete it: it belongs to another user. Make the folder writable for `PUID` |
| Pages are upside down or sideways | Rotate them in the review, or use "Sort pages (AI)", which also turns pages upright |
| A page is more skewed after deskewing | The measurement was wrong (hardly any text lines, a photo, handwriting). "Straightening off" in the review, key `G`. If it happens often, raise `DESKEW_MIN_DEG` or set `DESKEW=false` |
| A page looks worse after contrast enhancement | Choose "Paper colour" or "Off" in the review, key `K`. If normally printed pages are affected, raise `CONTRAST_MIN_GAIN` |
| A faint page is not enhanced | Only scanned pages (one image covering the page, 8-bit grey or RGB) can be enhanced, and only if the print is clearly faint |
| Many full pages detected as blank, or the other way round | Adjust `BLANK_THRESHOLD`. The preview shows the share of dark area per page |
| A cropped page still shows the margin in some tool | The crop only limits the page (`MediaBox`). A tool that reads the image data directly ignores it |
| The interface shows an old state after an update | Reload once with Ctrl+F5 |
| The disk fills up | "Settings" → "Clean up imported batches now"; delete old open batches in the overview |
