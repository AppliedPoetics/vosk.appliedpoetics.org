from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import APIKeyHeader
from pydantic import BaseModel

from vosk_api.transcriber import InvalidAudioError, Transcriber, VoskTranscriber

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
            "Transcribes uncompressed, mono, 16-bit PCM WAV audio using an "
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

    return app


app = create_app(
    api_key=os.getenv("VOSK_API_KEY"),
    max_audio_bytes=int(os.getenv("VOSK_MAX_AUDIO_BYTES", DEFAULT_MAX_AUDIO_BYTES)),
)
