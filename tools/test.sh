#!/usr/bin/env bash
# All checks in containers (nothing to install on the host except Docker):
#   tools/test.sh          lint (ruff), Python tests (pytest), JS tests (node --test)
#   tools/test.sh python   only ruff + pytest
#   tools/test.sh js       only the JS checks
# The repository is mounted read-only, no cache files end up in the working directory.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
WAS="${1:-alles}"

if [ "$WAS" = alles ] || [ "$WAS" = python ]; then
    echo "== build images"
    docker build -q -t paperless-split:latest . >/dev/null
    docker build -q -t paperless-split:test -f Dockerfile.test . >/dev/null
    echo "== ruff + pytest"
    docker run --rm -v "$ROOT":/src:ro -w /src paperless-split:test sh -c \
        'ruff check --no-cache . && ruff format --no-cache --check . && pytest'
fi

if [ "$WAS" = alles ] || [ "$WAS" = js ]; then
    echo "== JS checks"
    # First the syntax of every interface file: the views need a DOM and run in no test
    docker run --rm -v "$ROOT":/src:ro -w /src node:24-alpine sh -c \
        'find app/static/js -name "*.js" | sort | xargs -n1 node --check && node --test "tests/js/*.test.mjs"'
fi
