import io
import wave

import pytest
from fastapi.testclient import TestClient

from vosk_api.main import create_app
from vosk_api.transcriber import Transcription, Word


class FakeTranscriber:
    def __init__(self) -> None:
        self.calls = 0

    def transcribe(self, audio: io.BufferedIOBase) -> Transcription:
        self.calls += 1
        return Transcription(
            text="hello world",
            words=[
                Word(word="hello", start=0.0, end=0.5, confidence=0.98),
                Word(word="world", start=0.5, end=1.0, confidence=0.97),
            ],
        )


@pytest.fixture(autouse=True)
def clear_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VOSK_API_KEY", raising=False)


@pytest.fixture
def wav_bytes():
    def make_wav(channels: int = 1, sample_width: int = 2) -> bytes:
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(sample_width)
            wav.setframerate(16000)
            wav.writeframes(b"\x00\x00" * channels * 160)
        return audio.getvalue()

    return make_wav


@pytest.fixture
def fake_transcriber() -> FakeTranscriber:
    return FakeTranscriber()


@pytest.fixture
def client(fake_transcriber: FakeTranscriber):
    with TestClient(create_app(transcriber=fake_transcriber)) as test_client:
        yield test_client
