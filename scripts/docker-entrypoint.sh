#!/bin/sh
set -eu

health_pid=
cleanup() {
    if [ -n "$health_pid" ]; then
        kill "$health_pid" 2>/dev/null || true
        wait "$health_pid" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

python scripts/startup_health.py &
health_pid=$!

if [ ! -d "$VOSK_MODEL_PATH" ]; then
    echo "Downloading the Vosk model before starting the API."
    python scripts/download_model.py \
        --url "$VOSK_MODEL_URL" \
        --output "$VOSK_MODEL_PATH"
fi

echo "Starting the Vosk API."
cleanup
health_pid=
trap - EXIT INT TERM
exec "$@"
