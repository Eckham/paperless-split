# PaperlessSplit

Splits scanned stacks of paper into single documents and imports them into
[paperless-ngx](https://github.com/paperless-ngx/paperless-ngx).

You feed a whole folder of paper through the scanner in one go. PaperlessSplit takes the resulting stack, lets an
AI model suggest where one document ends and the next begins, shows you everything for review, and then uploads
the documents one by one through the Paperless API.

![Review view: pages of a batch with split points, preview on the right](docs/images/review.png)

**Video walkthrough** on YouTube: what PaperlessSplit does and how the web interface works.

[![PaperlessSplit: one scan, fifty documents for paperless-ngx](https://img.youtube.com/vi/qKxcZUF309A/hqdefault.jpg)](https://youtu.be/qKxcZUF309A)

Deutsche Kurzfassung und Bedienungsanleitung: [README.de.md](README.de.md)

> [!WARNING]
> **PaperlessSplit has no login of its own.** Anyone who can reach its port can read every scanned page and
> import documents into your Paperless. The default setup binds the port to `127.0.0.1`. Put a reverse proxy with
> authentication in front of it before you make it reachable for others. See [SECURITY.md](SECURITY.md) and
> [docs/reverse-proxy.md](docs/reverse-proxy.md).

> [!IMPORTANT]
> **Page images are sent to an AI service.** For split and sort suggestions, downscaled images of all non-blank
> pages go to the provider you configure: by default the Anthropic API, so they leave your network. The original
> files stay on your server. With Anthropic you need your own API key and pay for the usage: roughly 0.03 US cents
> per page for splitting with the default model, measured on real household paperwork. A cost limit per batch is
> built in. An OpenAI-compatible service or a local model served by Ollama can be used instead
> ([docs/configuration.md](docs/configuration.md#ai-provider)); both are experimental.

## What it does

```
1 Batch     name it, then scan from the web interface, upload PDFs, or let a document scanner drop a PDF
2 Prepare   interleave front and back sides → preview images → mark blank pages, deskew, fix faint print
3 Analyse   the AI judges every page: does a new document start here? how sure? separator sheet?
4 Review    set or remove split points, rotate, delete, move, crop, name documents
            (on request: let the AI put shuffled pages back into reading order)
5 Import    one PDF per document → Paperless API → status and link per document
```

- **Three ways in:** scan directly from the browser on any eSCL/AirScan device (feeder and flatbed), upload PDFs, or
  watch a folder that a document scanner writes to.
- **Simplex feeders are fine:** scan all front sides, turn the stack over, scan the back sides. The service
  interleaves them and notices when a sheet was pulled in double.
- **Nothing is re-encoded.** Pages are reordered, rotated, cropped, deskewed and contrast-enhanced losslessly in the
  PDF; the scanned image data arrives in Paperless byte for byte.
- **You stay in control.** Every split is a suggestion that you confirm. Uncertain spots are highlighted.
- **Sorting on request:** if a bundle went into the feeder the wrong way round, one click puts the pages back into
  reading order and turns them upright. It can be undone.
- **Works without AI too:** if the analysis fails or the cost limit is reached, you split by hand.
- German and English interface.

## Requirements

- Docker with Compose
- a running paperless-ngx (developed against 3.5) and an API token for it
- an Anthropic API key, or (experimental) an OpenAI-compatible API or an Ollama server with a vision model
- optional: a scanner that speaks eSCL (AirScan), or a document scanner that can scan to a network folder
- optional: a classifier such as [paperless-gpt](https://github.com/icereed/paperless-gpt) that assigns title,
  type and correspondent afterwards. PaperlessSplit only splits; it can tag the documents for such a tool.

## Quick start

```bash
git clone https://github.com/eckham/paperless-split.git
cd paperless-split
cp .env.example .env        # fill in PAPERLESS_BASE_URL, PAPERLESS_API_TOKEN, ANTHROPIC_API_KEY
docker compose up -d
```

Then open <http://127.0.0.1:8080>. "Settings" shows whether Paperless and the AI provider are reachable.

The container must be able to reach Paperless at `PAPERLESS_BASE_URL`. If both run in Docker on the same host, put
them on a common network; [docs/installation.md](docs/installation.md) shows how, and
[docs/paperless-setup.md](docs/paperless-setup.md) lists the permissions the API user needs.

## Documentation

| | |
|---|---|
| [docs/installation.md](docs/installation.md) | install, update, back up |
| [docs/configuration.md](docs/configuration.md) | every setting |
| [docs/paperless-setup.md](docs/paperless-setup.md) | API user, permissions, tags, workflows in Paperless |
| [docs/scanners.md](docs/scanners.md) | scanning from the browser, inbox folder, tested devices |
| [docs/usage.md](docs/usage.md) | working with batches: scanning, review, sorting, import |
| [docs/reverse-proxy.md](docs/reverse-proxy.md) | authentication in front of the app |
| [docs/troubleshooting.md](docs/troubleshooting.md) | symptoms, causes, remedies |
| [docs/state-format.md](docs/state-format.md) | what is stored where |

## Status and limits

This is a hobby project that grew out of digitising one household's paper folders. It works for that; expect rough
edges elsewhere.

- Tested with an HP Color LaserJet MFP M277dw (eSCL, feeder without duplex, flatbed) and an Epson ES-590W (scan
  to network folder). Other eSCL devices should work but are untested.
- The AI part was developed and measured with the Anthropic API (Claude). OpenAI-compatible services and Ollama
  are supported but experimental: the prompts and the window sizes are tuned for Claude. Both have been tested
  with a local vision model on a few real batches (split and sort work end to end), but not measured on a larger
  sample. Local vision models in particular tend to cope worse with many images per request and are much slower.
- The prompts were written for German and English household paperwork. Results for other languages are unknown.
- One user at a time. There are no accounts, no roles and no locking between browser tabs.
- A batch holds at most 400 pages by default (`MAX_PAGES`).

## Development

```bash
tools/test.sh        # ruff, pytest and node --test, all inside containers
```

The code is plain Python (FastAPI) and plain JavaScript without a build step. [CONTRIBUTING.md](CONTRIBUTING.md)
explains the layout and the rules, [CHANGELOG.md](CHANGELOG.md) lists the releases.

The code was written with the help of Claude (Anthropic) and reviewed, tested and operated by the author.

## License

[MIT](LICENSE)

PaperlessSplit is not affiliated with paperless-ngx or Anthropic.
