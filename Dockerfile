FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends libportaudio2 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    VOSK_MODEL_PATH=/opt/vosk/model \
    VOSK_MODEL_URL=https://alphacephei.com/vosk/models/vosk-model-en-us-0.42-gigaspeech.zip

COPY --from=uv /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY scripts/download_model.py scripts/docker-entrypoint.sh scripts/startup_health.py ./scripts/
RUN uv sync --locked --no-dev --no-editable --no-cache \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /opt/vosk \
    && chown appuser:appuser /opt/vosk \
    && chmod +x scripts/docker-entrypoint.sh

USER appuser
EXPOSE 8080
ENTRYPOINT ["./scripts/docker-entrypoint.sh"]
CMD ["python", "-m", "vosk_api"]
