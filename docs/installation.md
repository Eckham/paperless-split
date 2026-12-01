# Installation

## Start

```bash
git clone https://github.com/eckham/paperless-split.git
cd paperless-split
cp .env.example .env
```

Fill in the three required settings in `.env`:

| Setting | Meaning |
|---|---|
| `PAPERLESS_BASE_URL` | address of paperless-ngx as the container reaches it, e.g. `http://paperless:8000` |
| `PAPERLESS_API_TOKEN` | token of the Paperless user for PaperlessSplit, see [paperless-setup.md](paperless-setup.md) |
| `ANTHROPIC_API_KEY` | your Anthropic API key. For an OpenAI-compatible service or Ollama instead, see [configuration.md](configuration.md#ai-provider) |

Then:

```bash
docker compose up -d
docker compose logs --tail=30
```

The interface is at <http://127.0.0.1:8080>. "Settings" → "Check connections" tells you whether Paperless and the
AI provider are reachable and whether the token and the key are valid.

`docker compose up -d` pulls the image `ghcr.io/eckham/paperless-split`. To build it from the source instead:
`docker compose up -d --build`.

## Reaching Paperless

The container has to reach Paperless over the network.

**Paperless runs in Docker on the same host:** put both on a common network. If Paperless is on a network called
`paperless_default`, create a file `docker-compose.override.yml` next to `docker-compose.yml`:

```yaml
services:
  paperless-split:
    networks:
      - paperless

networks:
  paperless:
    name: paperless_default
    external: true
```

and set `PAPERLESS_BASE_URL=http://<name of the Paperless service>:8000`. `docker network ls` shows the networks,
`docker compose ps` in the Paperless directory the service name.

**Paperless runs elsewhere:** use its address, e.g. `PAPERLESS_BASE_URL=https://paperless.example.org`.

If the browser reaches Paperless under a different address than the container does, set
`PAPERLESS_PUBLIC_URL` as well. It is used for the links in the interface.

## Opening it up to your network

Out of the box only the host itself can reach the interface. PaperlessSplit has no login, so do not simply change
the port binding. Put a reverse proxy with authentication in front of it: [reverse-proxy.md](reverse-proxy.md).

## Data

Batches, preview images and the cost ledger live under `/data` in the container. By default that is the Docker
volume `paperless-split-data`. To use a directory on the host, set `DATA_PATH=/some/path` in `.env`. The directory
must be writable for the user the container runs as (`PUID`/`PGID`, default 1000).

Imported batches are deleted after `RETENTION_DAYS` (30). Until then the scans exist twice: here and in Paperless.

**Backup:** the data directory is all there is. Nothing in it is needed once a batch has been imported, so a backup
mainly protects batches you have scanned but not yet reviewed.

## Updating

```bash
docker compose pull
docker compose up -d
```

Read [CHANGELOG.md](../CHANGELOG.md) first. After changing `.env`, `docker compose up -d` is enough; a plain
`restart` does not re-read the file.

## Scanner and inbox folder

Both are optional and off by default: [scanners.md](scanners.md).
