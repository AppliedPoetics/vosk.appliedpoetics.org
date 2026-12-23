import io
import wave

import pytest
from fastapi.testclient import TestClient

from vosk_api.main import create_app
from vosk_api.transcriber import RecognitionResult, Transcription, Word


class FakeRecognitionSession:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.finished = False

    def accept(self, audio: bytes) -> RecognitionResult:
        self.chunks.append(audio)
        if len(self.chunks) == 1:
            return RecognitionResult(text="hel", words=[], is_final=False)
        return RecognitionResult(
            text="hello",
            words=[Word(word="hello", start=0.0, end=0.5, confidence=0.98)],
            is_final=True,
        )

    def finish(self) -> RecognitionResult:
        self.finished = True
        return RecognitionResult(
            text="world",
            words=[Word(word="world", start=0.5, end=1.0, confidence=0.97)],
            is_final=True,
        )


class FakeTranscriber:
    def __init__(self) -> None:
        self.calls = 0
        self.sample_rates: list[float] = []
        self.stream = FakeRecognitionSession()

    def transcribe(self, audio: io.BufferedIOBase) -> Transcription:
        self.calls += 1
        return Transcription(
            text="hello world",
            words=[
                Word(word="hello", start=0.0, end=0.5, confidence=0.98),
                Word(word="world", start=0.5, end=1.0, confidence=0.97),
            ],
        )

    def create_stream(self, sample_rate: float) -> FakeRecognitionSession:
        self.sample_rates.append(sample_rate)
        return self.stream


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
