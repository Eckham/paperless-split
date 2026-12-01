# Scanners

There are three ways to get paper into PaperlessSplit. Uploading PDFs always works; the other two need a setting.

## Scanning from the browser (eSCL/AirScan)

Set `SCANNER_URL` to the address of the device, for example `SCANNER_URL=http://192.0.2.31`. The service then
drives the scanner itself: you load the feeder and press a button in the browser, nothing at the device.

- The device must speak eSCL (sold as AirScan or "driverless scanning") without authentication. Most network
  multifunction printers of the last ten years do.
- Give the device a fixed address in your router.
- The service asks for A4, JPEG, one-sided, 200 or 300 dpi, colour or greyscale, from the feeder or the flatbed.
- One batch at a time. If someone scans at the device meanwhile, the service reports "busy".

Feeders without duplex are the intended case: scan the front sides, turn the whole stack over without re-sorting,
scan the back sides. See [usage.md](usage.md).

## Inbox folder (document scanners)

Many document scanners cannot be driven over the network but can scan to a network folder on their own. Point
such a device at a folder, mount that folder into the container and set `INBOX_DIR`:

```yaml
# docker-compose.override.yml
services:
  paperless-split:
    volumes:
      - /srv/scans/paperless-split:/inbox
```

```
INBOX_DIR=/inbox
INBOX_SHARE=\\server\paperless-split      # optional, only displayed in the settings
```

Share `/srv/scans/paperless-split` with any SMB server (Samba) and enter that share as the destination at the
scanner. The files must end up writable for the user the container runs as (`PUID`), because the service removes
them once it has taken them.

Every PDF becomes a batch of its own named "Scan <date time>", which you can rename. The service takes a file
when it has been unchanged for `INBOX_SETTLE_SECONDS`, ends with the PDF end marker and can be read. Anything
else (not a PDF, cut off during transfer, more than `MAX_PAGES` pages) is moved to the subfolder `rejected` and
listed under "Settings" → "Inbox folder" with the reason.

Recommended profile at the scanner:

| Setting | Value | Why |
|---|---|---|
| File format | PDF, **not** searchable PDF | Paperless does the text recognition and skips pages that already have text |
| Sides | duplex | the pages then arrive in reading order |
| Skip blank pages | off | PaperlessSplit marks blank pages itself, and there you can restore them |
| Resolution, colour | 300 dpi, colour | |
| File name | with date and time | otherwise two scans can overwrite each other |

Single documents that need no splitting do not belong here. Let the scanner write those straight into the
consume folder of Paperless.

## Tested devices

| Device | How | Notes |
|---|---|---|
| HP Color LaserJet MFP M277dw | eSCL, feeder and flatbed | Accepts a job with an empty feeder and then aborts it itself, so the service checks the feeder first. "Cancel" takes effect after the current page. Feeder scans are skewed by about 0.4° to 1.1°, which the deskewing corrects |
| Epson ES-590W | scan to network folder (SMB) | eSCL does not answer on this device. Scans arrive straight. Sheets go in face down, top edge first; a bundle inserted the wrong way round arrives backward, which "Sort pages (AI)" fixes |

Reports about other devices are welcome.
