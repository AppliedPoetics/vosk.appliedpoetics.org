import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from vosk_api.transcriber import InvalidAudioError, VoskTranscriber


def test_vosk_transcriber_collects_text_and_words(wav_bytes) -> None:
    with (
        patch("vosk_api.transcriber.Model") as model_class,
        patch("vosk_api.transcriber.KaldiRecognizer") as recognizer_class,
    ):
        recognizer = recognizer_class.return_value
        recognizer.AcceptWaveform.return_value = True
        recognizer.Result.return_value = json.dumps(
            {
                "text": "hello",
                "result": [
                    {"word": "hello", "start": 0.0, "end": 0.5, "conf": 0.9}
                ],
            }
        )
        recognizer.FinalResult.return_value = json.dumps(
            {
                "text": "world",
                "result": [
                    {"word": "world", "start": 0.5, "end": 1.0, "conf": 0.8}
                ],
            }
        )

        result = VoskTranscriber(Path("unused")).transcribe(
            io.BytesIO(wav_bytes())
        )

    assert result.text == "hello world"
    assert [word.word for word in result.words] == ["hello", "world"]
    assert result.words[1].confidence == 0.8
    recognizer_class.assert_called_once_with(model_class.return_value, 16000.0)
    recognizer.SetWords.assert_called_once_with(True)


def test_vosk_stream_returns_partial_and_final_results() -> None:
    with (
        patch("vosk_api.transcriber.Model"),
        patch("vosk_api.transcriber.KaldiRecognizer") as recognizer_class,
    ):
        recognizer = recognizer_class.return_value
        recognizer.AcceptWaveform.side_effect = [False, True]
        recognizer.PartialResult.return_value = json.dumps({"partial": "hel"})
        recognizer.Result.return_value = json.dumps(
            {
                "text": "hello",
                "result": [
                    {"word": "hello", "start": 0.0, "end": 0.5, "conf": 0.9}
                ],
            }
        )
        recognizer.FinalResult.return_value = json.dumps(
            {
                "text": "world",
                "result": [
                    {"word": "world", "start": 0.5, "end": 1.0, "conf": 0.8}
                ],
            }
        )
        stream = VoskTranscriber(Path("unused")).create_stream(16000.0)

        partial = stream.accept(b"first")
        final = stream.accept(b"second")
        remaining = stream.finish()

    assert partial.text == "hel"
    assert not partial.is_final
    assert final.text == "hello"
    assert final.is_final
    assert final.words[0].confidence == 0.9
    assert remaining.text == "world"
    assert remaining.is_final
    recognizer.SetWords.assert_called_once_with(True)


def test_vosk_transcriber_rejects_stereo(wav_bytes) -> None:
    with (
        patch("vosk_api.transcriber.Model"),
        patch("vosk_api.transcriber.KaldiRecognizer") as recognizer_class,
    ):
        transcriber = VoskTranscriber(Path("unused"))
        with pytest.raises(InvalidAudioError, match="mono, 16-bit PCM WAV"):
            transcriber.transcribe(io.BytesIO(wav_bytes(channels=2)))

    recognizer_class.assert_not_called()


def test_vosk_transcriber_rejects_non_wav() -> None:
    with patch("vosk_api.transcriber.Model"):
        transcriber = VoskTranscriber(Path("unused"))
        with pytest.raises(InvalidAudioError, match="valid WAV"):
            transcriber.transcribe(io.BytesIO(b"not a wav file"))
