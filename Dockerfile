# PaperlessSplit: FastAPI service. Deliberately single-stage and without BuildKit syntax, so that the legacy
# builder can build it too.
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements.txt

COPY app/ app/
COPY locales/ locales/
# A fresh Docker volume mounted at /data takes over this ownership
RUN mkdir /data && chown 1000:1000 /data

# Not root. The data directory mounted at /data must be writable for this user (see docker-compose.yml).
USER 1000:1000
EXPOSE 8080
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
