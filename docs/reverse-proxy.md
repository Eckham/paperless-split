# Reverse proxy and authentication

PaperlessSplit has no accounts and no login. To use it from other devices, put a reverse proxy in front of it that
asks for a password, and keep the app itself reachable only for the proxy.

## Caddy

This is the setup the project is developed with. Caddy and PaperlessSplit share a Docker network, here `proxy`:

```
split.example.org {
    basic_auth {
        # caddy hash-password
        admin $2a$14$...
    }
    request_body {
        max_size 500MB
    }
    reverse_proxy paperless-split:8080
}
```

`docker-compose.override.yml` for PaperlessSplit:

```yaml
services:
  paperless-split:
    ports: !reset []
    networks:
      - proxy

networks:
  proxy:
    external: true
```

`ports: !reset []` removes the port binding on the host; the app is then only reachable through Caddy.

- `request_body max_size` must not be smaller than `MAX_UPLOAD_MB`.
- Older Caddy versions spell the directive `basicauth`.

## Other proxies

Any proxy works that
- authenticates the user,
- passes the `Host` header on unchanged or sets `X-Forwarded-Host`,
- allows request bodies up to `MAX_UPLOAD_MB`.

Writing requests are only accepted if the browser's `Origin` matches the host the request was sent to. If your
proxy rewrites the host and you cannot change that, list the public address in `ALLOWED_ORIGINS`, e.g.
`ALLOWED_ORIGINS=https://split.example.org`.

## Why not expose the port

Without authentication anyone on the network can read your scans, delete batches and push documents into
Paperless. The check of `Origin` and of the header `X-Requested-With` only stops other websites from abusing a
logged-in browser; it is not an access control.
