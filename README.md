# Vosk speech recognition API

Offline speech recognition using Vosk's `vosk-model-en-us-0.22-lgraph` model.

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then create the project environment and download the speech recognition model:

```bash
uv sync
uv run python scripts/download_model.py
```

Create a local configuration file and adjust it if needed:

```bash
cp .env.example .env
```

Start the API on port 8080:

```bash
uv run --env-file .env vosk-api
```

The production image includes the model at build time. The `lgraph` model keeps the container within App Platform's 4 GiB runtime filesystem limit while supporting dynamic vocabulary.

Run the automated tests with:

```bash
uv run --extra test pytest
```

## HTTP transcription

Upload an uncompressed, mono, 16-bit PCM WAV file (25 MiB maximum by default):

```bash
curl -X POST https://vosk.appliedpoetics.org/v1/transcriptions \
  -F "audio=@speech.wav;type=audio/wav"
```

A successful response contains the complete transcript and any available word-level timing and confidence data:

```json
{
  "text": "hello world",
  "words": [
    {"word": "hello", "start": 0.0, "end": 0.5, "confidence": 0.98}
  ]
}
```

Invalid WAV input returns `400`; missing or invalid API keys return `401`; oversized uploads return `413`.

## Live WebSocket transcription

Connect to:

```text
wss://vosk.appliedpoetics.org/v1/transcriptions/stream?sample_rate=16000
```

`sample_rate` is optional and defaults to `16000`; supported rates range from `8000` through `48000` Hz by default. Send each audio chunk as a **binary WebSocket frame** containing raw, mono, signed 16-bit little-endian PCM (`pcm_s16le`) at that sample rate. Do not send a WAV header.

When audio is complete, send the text frame `eof`. The server sends any remaining final transcription and closes the connection normally. Client disconnects without `eof` do not produce a final transcription.

The server sends JSON messages in these formats:

```json
{"type":"ready","sample_rate":16000,"encoding":"pcm_s16le","channels":1}
```

```json
{"type":"partial","text":"words recognized so far"}
```

```json
{
  "type":"final",
  "text":"a finalized segment",
  "words":[{"word":"a","start":0.0,"end":0.2,"confidence":0.98}]
}
```

A single stream can produce multiple `final` messages as Vosk finalizes segments. The `eof` request produces one last `final` message, whose text may be empty, before the connection closes.

Malformed input produces an `error` message followed by a WebSocket close:

```json
{"type":"error","detail":"Audio must contain complete 16-bit PCM samples."}
```

The combined audio in one stream is limited to 25 MiB by default, matching the WAV upload limit. Individual binary frames are limited to 256 KiB. Streams also have a 60-second idle timeout, a one-hour maximum duration, and a default limit of eight concurrent sessions per process. Recognition applies backpressure by processing each connection's chunks sequentially.

If `VOSK_API_KEY` is configured, WebSocket clients must supply the same `X-API-Key` header used by the HTTP endpoint. Capacity errors use close code `1013`; malformed data uses `1003`; size limits use `1009`; authentication, sample-rate, and timeout violations use `1008`.

### Stream configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `VOSK_MAX_AUDIO_BYTES` | `26214400` | Maximum aggregate upload or stream audio bytes |
| `VOSK_MAX_STREAM_FRAME_BYTES` | `262144` | Maximum bytes in one binary WebSocket frame |
| `VOSK_MIN_SAMPLE_RATE` | `8000` | Minimum accepted stream sample rate |
| `VOSK_MAX_SAMPLE_RATE` | `48000` | Maximum accepted stream sample rate |
| `VOSK_STREAM_IDLE_TIMEOUT_SECONDS` | `60` | Maximum wait between audio or control frames |
| `VOSK_MAX_STREAM_SECONDS` | `3600` | Maximum total session duration |
| `VOSK_MAX_CONCURRENT_STREAMS` | `8` | Maximum active sessions per service process |
| `VOSK_CORS_ORIGINS` | API docs, writing lab, and local development origins | Comma-separated HTTP upload CORS origins; empty disables CORS |

Browser JavaScript cannot set arbitrary headers on a native WebSocket. Use an unauthenticated public deployment with appropriate rate limiting, or issue short-lived connection tickets at the edge rather than placing a long-lived API key in the URL.

### Manual microphone test

The machine running the microphone test needs the native PortAudio library. On Debian or Ubuntu, install it with:

```bash
sudo apt-get install libportaudio2
```

On Fedora, run `sudo dnf install portaudio`; on macOS, run `brew install portaudio`.

Run the smoke test, speak into the default microphone, and press **Ctrl+C** when finished:

```bash
uv run python scripts/stream_microphone.py
```

The script prints partial results while recording and final results after stopping. To test a local server or record for a fixed length:

```bash
uv run python scripts/stream_microphone.py \
  --url ws://localhost:8080/v1/transcriptions/stream \
  --seconds 10
```

Use `--list-devices` to list available input devices and `--device INDEX_OR_NAME` to select one. The script uses the device's native sample rate by default; `--sample-rate` overrides it. If the server requires an API key, set `VOSK_API_KEY` or pass `--api-key`.

## Health and API documentation

- `GET /health/live`
- `GET /health/ready`
- `GET /docs`
- `GET /openapi.json`
- `GET /asyncapi.json`

WebSocket routes are not included in FastAPI's OpenAPI schema; the AsyncAPI document describes the complete streaming protocol.
