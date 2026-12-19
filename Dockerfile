FROM python:3.12-slim AS model

ARG VOSK_MODEL_URL=https://alphacephei.com/vosk/models/vosk-model-en-us-0.42-gigaspeech.zip
WORKDIR /tmp
COPY scripts/download_model.py ./download_model.py
RUN python download_model.py --url "$VOSK_MODEL_URL" --output /opt/vosk/model

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VOSK_MODEL_PATH=/opt/vosk/model

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 appuser
COPY --from=model /opt/vosk/model /opt/vosk/model

USER appuser
EXPOSE 8080
CMD ["python", "-m", "vosk_api"]
