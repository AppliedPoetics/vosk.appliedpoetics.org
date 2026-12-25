# Vosk speech recognition API

Offline speech recognition using Vosk's `vosk-model-en-us-0.42-gigaspeech` model.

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

The production container downloads the model on its first startup instead of embedding it in the image. This keeps the multi-gigabyte model from exhausting the Docker builder's memory; allow several minutes for a new container to become ready.

Run the automated tests with:

```bash
uv run --extra test pytest
```

## HTTP transcription

Upload an uncompressed, mono, 16-bit PCM WAV file:

```bash
curl -X POST https://vosk.appliedpoetics.org/v1/transcriptions \
  -F "audio=@speech.wav;type=audio/wav"
```

## Live WebSocket transcription

Connect to:

```text
wss://vosk.appliedpoetics.org/v1/transcriptions/stream?sample_rate=16000
```

`sample_rate` is optional and defaults to `16000`. Send each audio chunk as a **binary WebSocket frame** containing raw, mono, signed 16-bit little-endian PCM (`pcm_s16le`) at that sample rate. Do not send a WAV header.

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

The combined audio in one stream is limited to 25 MiB by default, matching the WAV upload limit. The limit is configurable with `VOSK_MAX_AUDIO_BYTES`.

If `VOSK_API_KEY` is configured, WebSocket clients must supply the same `X-API-Key` header used by the HTTP endpoint.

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

WebSocket routes are not included in FastAPI's OpenAPI schema.
