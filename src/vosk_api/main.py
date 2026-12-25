from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import (
    Depends,
    FastAPI,
    File,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from pydantic import BaseModel

from vosk_api.asyncapi import asyncapi_document
from vosk_api.transcriber import (
    InvalidAudioError,
    RecognitionResult,
    Transcriber,
    VoskTranscriber,
)

DEFAULT_MODEL_PATH = Path("models/vosk-model-en-us-0.22-lgraph")
DEFAULT_MAX_AUDIO_BYTES = 25 * 1024 * 1024
DEFAULT_MAX_STREAM_FRAME_BYTES = 256 * 1024
DEFAULT_MIN_SAMPLE_RATE = 8000
DEFAULT_MAX_SAMPLE_RATE = 48000
DEFAULT_STREAM_IDLE_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_STREAM_SECONDS = 3600.0
DEFAULT_MAX_CONCURRENT_STREAMS = 8
DEFAULT_CORS_ORIGINS = (
    "https://api.appliedpoetics.org",
    "https://appliedpoetics.org",
    "https://www.appliedpoetics.org",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:4321",
    "http://127.0.0.1:4321",
)
WS_TRY_AGAIN_LATER = 1013
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


class WordResponse(BaseModel):
    word: str
    start: float
    end: float
    confidence: float


class TranscriptionResponse(BaseModel):
    text: str
    words: list[WordResponse]


class HealthResponse(BaseModel):
    status: str


def stream_result_payload(result: RecognitionResult) -> dict[str, object]:
    payload: dict[str, object] = {
        "type": "final" if result.is_final else "partial",
        "text": result.text,
    }
    if result.is_final:
        payload["words"] = [asdict(word) for word in result.words]
    return payload


async def close_stream_with_error(websocket: WebSocket, detail: str, code: int) -> None:
    await websocket.send_json({"type": "error", "detail": detail})
    await websocket.close(code=code)


async def require_api_key(
    request: Request,
    supplied_key: Annotated[str | None, Depends(api_key_header)],
) -> None:
    expected_key = request.app.state.api_key
    if expected_key and (
        supplied_key is None or not secrets.compare_digest(supplied_key, expected_key)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key.",
        )


def create_app(
    *,
    transcriber: Transcriber | None = None,
    api_key: str | None = None,
    max_audio_bytes: int = DEFAULT_MAX_AUDIO_BYTES,
    max_stream_frame_bytes: int = DEFAULT_MAX_STREAM_FRAME_BYTES,
    min_sample_rate: int = DEFAULT_MIN_SAMPLE_RATE,
    max_sample_rate: int = DEFAULT_MAX_SAMPLE_RATE,
    stream_idle_timeout_seconds: float = DEFAULT_STREAM_IDLE_TIMEOUT_SECONDS,
    max_stream_seconds: float = DEFAULT_MAX_STREAM_SECONDS,
    max_concurrent_streams: int = DEFAULT_MAX_CONCURRENT_STREAMS,
    cors_origins: Sequence[str] | None = DEFAULT_CORS_ORIGINS,
) -> FastAPI:
    if max_audio_bytes < 1:
        raise ValueError("max_audio_bytes must be positive")
    if max_stream_frame_bytes < 2 or max_stream_frame_bytes % 2 != 0:
        raise ValueError("max_stream_frame_bytes must be a positive, even number")
    if min_sample_rate < 1 or max_sample_rate < min_sample_rate:
        raise ValueError("sample-rate limits must be positive and ordered")
    if stream_idle_timeout_seconds <= 0 or max_stream_seconds <= 0:
        raise ValueError("stream timeouts must be positive")
    if max_concurrent_streams < 1:
        raise ValueError("max_concurrent_streams must be positive")

    model_path = Path(os.getenv("VOSK_MODEL_PATH", DEFAULT_MODEL_PATH))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.transcriber = transcriber or VoskTranscriber(model_path)
        app.state.api_key = api_key
        app.state.stream_slots = asyncio.Semaphore(max_concurrent_streams)
        yield

    app = FastAPI(
        title="Applied Poetics Transcription API",
        version="0.2.0",
        description=(
            "Transcribes WAV uploads and live PCM WebSocket streams through a "
            "model-neutral recognition interface. The default adapter uses an "
            "offline Vosk model. Set VOSK_API_KEY to require the X-API-Key header."
        ),
        lifespan=lifespan,
    )
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins),
            allow_credentials=False,
            allow_methods=["POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-API-Key"],
            max_age=600,
        )

    @app.get("/health/live", response_model=HealthResponse, include_in_schema=False)
    async def live() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/health/ready", response_model=HealthResponse, include_in_schema=False)
    async def ready() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/asyncapi.json", include_in_schema=False)
    async def asyncapi() -> dict[str, object]:
        return asyncapi_document(
            min_sample_rate=min_sample_rate,
            max_sample_rate=max_sample_rate,
            max_frame_bytes=max_stream_frame_bytes,
        )

    @app.post(
        "/v1/transcriptions",
        response_model=TranscriptionResponse,
        dependencies=[Depends(require_api_key)],
    )
    async def transcribe_audio(
        request: Request,
        audio: Annotated[
            UploadFile,
            File(description="Uncompressed, mono, 16-bit PCM WAV audio."),
        ],
    ) -> TranscriptionResponse:
        size = 0
        while chunk := await audio.read(1024 * 1024):
            size += len(chunk)
            if size > max_audio_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=f"Audio exceeds the {max_audio_bytes}-byte upload limit.",
                )

        await audio.seek(0)
        try:
            result = await run_in_threadpool(
                request.app.state.transcriber.transcribe, audio.file
            )
        except InvalidAudioError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        return TranscriptionResponse(**asdict(result))

    @app.websocket("/v1/transcriptions/stream")
    async def transcribe_stream(websocket: WebSocket, sample_rate: int = 16000) -> None:
        """Transcribe mono, signed 16-bit little-endian PCM audio chunks."""
        expected_key = websocket.app.state.api_key
        supplied_key = websocket.headers.get("x-api-key")
        if expected_key and (
            supplied_key is None
            or not secrets.compare_digest(supplied_key, expected_key)
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        if not min_sample_rate <= sample_rate <= max_sample_rate:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        await websocket.accept()
        stream_slots = websocket.app.state.stream_slots
        if stream_slots.locked():
            await close_stream_with_error(
                websocket,
                "Too many active transcription streams. Try again later.",
                WS_TRY_AGAIN_LATER,
            )
            return
        await stream_slots.acquire()

        try:
            session = await run_in_threadpool(
                websocket.app.state.transcriber.create_stream, float(sample_rate)
            )
            await websocket.send_json(
                {
                    "type": "ready",
                    "sample_rate": sample_rate,
                    "encoding": "pcm_s16le",
                    "channels": 1,
                }
            )

            loop = asyncio.get_running_loop()
            started_at = loop.time()
            total_bytes = 0
            while True:
                elapsed = loop.time() - started_at
                remaining = max_stream_seconds - elapsed
                if remaining <= 0:
                    await close_stream_with_error(
                        websocket,
                        "The stream exceeded its maximum duration.",
                        status.WS_1008_POLICY_VIOLATION,
                    )
                    return

                try:
                    async with asyncio.timeout(
                        min(stream_idle_timeout_seconds, remaining)
                    ):
                        message = await websocket.receive()
                except TimeoutError:
                    detail = (
                        "The stream exceeded its maximum duration."
                        if loop.time() - started_at >= max_stream_seconds
                        else (
                            "No audio or control frames were received before "
                            "the stream idle timeout."
                        )
                    )
                    await close_stream_with_error(
                        websocket, detail, status.WS_1008_POLICY_VIOLATION
                    )
                    return

                if message["type"] == "websocket.disconnect":
                    return

                if (text := message.get("text")) is not None:
                    if text != "eof":
                        await close_stream_with_error(
                            websocket,
                            "Text frames may only contain 'eof'.",
                            status.WS_1003_UNSUPPORTED_DATA,
                        )
                        return

                    result = await run_in_threadpool(session.finish)
                    await websocket.send_json(stream_result_payload(result))
                    await websocket.close(code=status.WS_1000_NORMAL_CLOSURE)
                    return

                audio = message.get("bytes")
                if audio is not None and len(audio) > max_stream_frame_bytes:
                    await close_stream_with_error(
                        websocket,
                        (
                            "Audio frames may not exceed "
                            f"{max_stream_frame_bytes} bytes."
                        ),
                        status.WS_1009_MESSAGE_TOO_BIG,
                    )
                    return
                if audio is None or len(audio) % 2 != 0:
                    await close_stream_with_error(
                        websocket,
                        "Audio must contain complete 16-bit PCM samples.",
                        status.WS_1003_UNSUPPORTED_DATA,
                    )
                    return

                total_bytes += len(audio)
                if total_bytes > max_audio_bytes:
                    await close_stream_with_error(
                        websocket,
                        f"Audio exceeds the {max_audio_bytes}-byte stream limit.",
                        status.WS_1009_MESSAGE_TOO_BIG,
                    )
                    return

                result = await run_in_threadpool(session.accept, audio)
                await websocket.send_json(stream_result_payload(result))
        finally:
            stream_slots.release()

    return app


def configured_cors_origins() -> tuple[str, ...]:
    configured = os.getenv("VOSK_CORS_ORIGINS")
    if configured is None:
        return DEFAULT_CORS_ORIGINS
    return tuple(origin.strip() for origin in configured.split(",") if origin.strip())


app = create_app(
    api_key=os.getenv("VOSK_API_KEY"),
    max_audio_bytes=int(os.getenv("VOSK_MAX_AUDIO_BYTES", DEFAULT_MAX_AUDIO_BYTES)),
    max_stream_frame_bytes=int(
        os.getenv("VOSK_MAX_STREAM_FRAME_BYTES", DEFAULT_MAX_STREAM_FRAME_BYTES)
    ),
    min_sample_rate=int(os.getenv("VOSK_MIN_SAMPLE_RATE", DEFAULT_MIN_SAMPLE_RATE)),
    max_sample_rate=int(os.getenv("VOSK_MAX_SAMPLE_RATE", DEFAULT_MAX_SAMPLE_RATE)),
    stream_idle_timeout_seconds=float(
        os.getenv(
            "VOSK_STREAM_IDLE_TIMEOUT_SECONDS",
            DEFAULT_STREAM_IDLE_TIMEOUT_SECONDS,
        )
    ),
    max_stream_seconds=float(
        os.getenv("VOSK_MAX_STREAM_SECONDS", DEFAULT_MAX_STREAM_SECONDS)
    ),
    max_concurrent_streams=int(
        os.getenv("VOSK_MAX_CONCURRENT_STREAMS", DEFAULT_MAX_CONCURRENT_STREAMS)
    ),
    cors_origins=configured_cors_origins(),
)
