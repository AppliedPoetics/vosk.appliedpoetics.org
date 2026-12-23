from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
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
from fastapi.security import APIKeyHeader
from pydantic import BaseModel

from vosk_api.transcriber import (
    InvalidAudioError,
    RecognitionResult,
    Transcriber,
    VoskTranscriber,
)

DEFAULT_MODEL_PATH = Path("models/vosk-model-en-us-0.42-gigaspeech")
DEFAULT_MAX_AUDIO_BYTES = 25 * 1024 * 1024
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
) -> FastAPI:
    if max_audio_bytes < 1:
        raise ValueError("max_audio_bytes must be positive")

    model_path = Path(os.getenv("VOSK_MODEL_PATH", DEFAULT_MODEL_PATH))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.transcriber = transcriber or VoskTranscriber(model_path)
        app.state.api_key = api_key
        yield

    app = FastAPI(
        title="Vosk Speech Recognition API",
        version="0.1.0",
        description=(
            "Transcribes WAV uploads and live PCM WebSocket streams using an "
            "offline Vosk model. Set VOSK_API_KEY to require the X-API-Key header."
        ),
        lifespan=lifespan,
    )

    @app.get("/health/live", response_model=HealthResponse, include_in_schema=False)
    async def live() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/health/ready", response_model=HealthResponse, include_in_schema=False)
    async def ready() -> HealthResponse:
        return HealthResponse(status="ok")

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
    async def transcribe_stream(
        websocket: WebSocket, sample_rate: int = 16000
    ) -> None:
        """Transcribe mono, signed 16-bit little-endian PCM audio chunks."""
        expected_key = websocket.app.state.api_key
        supplied_key = websocket.headers.get("x-api-key")
        if expected_key and (
            supplied_key is None
            or not secrets.compare_digest(supplied_key, expected_key)
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        if sample_rate < 1:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        await websocket.accept()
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

        total_bytes = 0
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return

            if (text := message.get("text")) is not None:
                if text != "eof":
                    await websocket.send_json(
                        {
                            "type": "error",
                            "detail": "Text frames may only contain 'eof'.",
                        }
                    )
                    await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                    return

                result = await run_in_threadpool(session.finish)
                await websocket.send_json(stream_result_payload(result))
                await websocket.close(code=status.WS_1000_NORMAL_CLOSURE)
                return

            audio = message.get("bytes")
            if audio is None or len(audio) % 2 != 0:
                await websocket.send_json(
                    {
                        "type": "error",
                        "detail": "Audio must contain complete 16-bit PCM samples.",
                    }
                )
                await websocket.close(code=status.WS_1003_UNSUPPORTED_DATA)
                return

            total_bytes += len(audio)
            if total_bytes > max_audio_bytes:
                await websocket.send_json(
                    {
                        "type": "error",
                        "detail": (
                            f"Audio exceeds the {max_audio_bytes}-byte stream limit."
                        ),
                    }
                )
                await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                return

            result = await run_in_threadpool(session.accept, audio)
            await websocket.send_json(stream_result_payload(result))

    return app


app = create_app(
    api_key=os.getenv("VOSK_API_KEY"),
    max_audio_bytes=int(os.getenv("VOSK_MAX_AUDIO_BYTES", DEFAULT_MAX_AUDIO_BYTES)),
)
