#!/bin/sh
set -eu

if [ ! -d "$VOSK_MODEL_PATH" ]; then
    python scripts/download_model.py \
        --url "$VOSK_MODEL_URL" \
        --output "$VOSK_MODEL_PATH"
fi

exec "$@"
