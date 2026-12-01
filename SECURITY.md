# Security

## Reporting a vulnerability

Please report security problems privately through GitHub:
<https://github.com/eckham/paperless-split/security/advisories/new>

Do not open a public issue for a vulnerability. This is a hobby project; you will get an answer as soon as time
allows. Fixes go into the latest release only.

## What you need to know before running it

- **PaperlessSplit has no login of its own.** Anyone who can reach its port can read every scanned page, delete
  batches and import documents into your paperless-ngx. Run it behind a reverse proxy that authenticates users,
  or bind the port to `127.0.0.1`. Never expose it to the internet without authentication.
- **Page images go to an AI service.** For split and sort suggestions, downscaled images of all non-blank pages
  are sent to the configured AI provider: by default the Anthropic API, so they leave your network. With
  `AI_PROVIDER=openai` they go to the OpenAI API or the server behind `OPENAI_BASE_URL`, with `AI_PROVIDER=ollama`
  to your Ollama server. The original files stay on your server.
- Write requests to the API must carry the header `X-Requested-With` and, if the browser sends one, an allowed
  `Origin`. This protects a session that is logged in through the reverse proxy against requests from other
  websites. It is not an access control.
- Secrets (`PAPERLESS_API_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) are read from environment variables only. Give the
  paperless-ngx user behind the token no more permissions than the setup guide lists.

A deployment that exposes the port without authentication is outside the scope of a vulnerability report.
