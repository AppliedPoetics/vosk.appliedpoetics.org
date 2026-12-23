from __future__ import annotations

import json
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

from vosk import KaldiRecognizer, Model


@dataclass(frozen=True, slots=True)
class Word:
    word: str
    start: float
    end: float
    confidence: float


@dataclass(frozen=True, slots=True)
class Transcription:
    text: str
    words: list[Word]


@dataclass(frozen=True, slots=True)
class RecognitionResult:
    text: str
    words: list[Word]
    is_final: bool


class RecognitionSession(Protocol):
    def accept(self, audio: bytes) -> RecognitionResult: ...

    def finish(self) -> RecognitionResult: ...


class Transcriber(Protocol):
    def transcribe(self, audio: BinaryIO) -> Transcription: ...

    def create_stream(self, sample_rate: float) -> RecognitionSession: ...


class InvalidAudioError(ValueError):
    """Raised when uploaded audio is not a supported WAV stream."""


class VoskTranscriber:
    def __init__(self, model_path: Path) -> None:
        self._model = Model(model_path=str(model_path))

    @staticmethod
    def _parse_result(raw_result: str) -> tuple[str, list[Word]]:
        result = json.loads(raw_result)
        words = [
            Word(
                word=item["word"],
                start=float(item["start"]),
                end=float(item["end"]),
                confidence=float(item["conf"]),
            )
            for item in result.get("result", [])
        ]
        return result.get("text", "").strip(), words

    def create_stream(self, sample_rate: float) -> RecognitionSession:
        return VoskRecognitionSession(self._model, sample_rate)

    def transcribe(self, audio: BinaryIO) -> Transcription:
        try:
            with wave.open(audio, "rb") as wav:
                if (
                    wav.getnchannels() != 1
                    or wav.getsampwidth() != 2
                    or wav.getcomptype() != "NONE"
                ):
                    raise InvalidAudioError(
                        "Audio must be an uncompressed, mono, 16-bit PCM WAV file."
                    )

                recognizer = KaldiRecognizer(self._model, float(wav.getframerate()))
                recognizer.SetWords(True)
                text_parts: list[str] = []
                words: list[Word] = []

                while frames := wav.readframes(4000):
                    if recognizer.AcceptWaveform(frames):
                        text, new_words = self._parse_result(recognizer.Result())
                        if text:
                            text_parts.append(text)
                        words.extend(new_words)

                text, new_words = self._parse_result(recognizer.FinalResult())
                if text:
                    text_parts.append(text)
                words.extend(new_words)
        except (wave.Error, EOFError) as exc:
            raise InvalidAudioError("Audio must be a valid WAV file.") from exc

        return Transcription(text=" ".join(text_parts), words=words)


class VoskRecognitionSession:
    def __init__(self, model: Model, sample_rate: float) -> None:
        self._recognizer = KaldiRecognizer(model, sample_rate)
        self._recognizer.SetWords(True)

    def accept(self, audio: bytes) -> RecognitionResult:
        if self._recognizer.AcceptWaveform(audio):
            text, words = VoskTranscriber._parse_result(self._recognizer.Result())
            return RecognitionResult(text=text, words=words, is_final=True)

        result = json.loads(self._recognizer.PartialResult())
        return RecognitionResult(
            text=result.get("partial", "").strip(),
            words=[],
            is_final=False,
        )

    def finish(self) -> RecognitionResult:
        text, words = VoskTranscriber._parse_result(self._recognizer.FinalResult())
        return RecognitionResult(text=text, words=words, is_final=True)
