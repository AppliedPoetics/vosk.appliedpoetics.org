# Vosk speech recognition API

Offline speech recognition using Vosk's `vosk-model-en-us-0.42-gigaspeech` model.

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

## Health and API documentation

- `GET /health/live`
- `GET /health/ready`
- `GET /docs`
- `GET /openapi.json`

WebSocket routes are not included in FastAPI's OpenAPI schema.
