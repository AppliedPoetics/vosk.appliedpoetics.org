import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from vosk_api.main import create_app


def test_health_checks(client: TestClient) -> None:
    for path in ("/health/live", "/health/ready"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_transcribes_wav(client: TestClient, fake_transcriber, wav_bytes) -> None:
    response = client.post(
        "/v1/transcriptions",
        files={"audio": ("speech.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 200
    assert response.json() == {
        "text": "hello world",
        "words": [
            {"word": "hello", "start": 0.0, "end": 0.5, "confidence": 0.98},
            {"word": "world", "start": 0.5, "end": 1.0, "confidence": 0.97},
        ],
    }
    assert fake_transcriber.calls == 1


def test_rejects_oversized_audio(fake_transcriber, wav_bytes) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, max_audio_bytes=16)
    ) as client:
        response = client.post(
            "/v1/transcriptions",
            files={"audio": ("speech.wav", wav_bytes(), "audio/wav")},
        )

    assert response.status_code == 413
    assert fake_transcriber.calls == 0


def test_requires_api_key_when_configured(fake_transcriber, wav_bytes) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, api_key="test-secret")
    ) as client:
        unauthorized = client.post(
            "/v1/transcriptions",
            files={"audio": ("speech.wav", wav_bytes(), "audio/wav")},
        )
        authorized = client.post(
            "/v1/transcriptions",
            files={"audio": ("speech.wav", wav_bytes(), "audio/wav")},
            headers={"X-API-Key": "test-secret"},
        )

    assert unauthorized.status_code == 401
    assert authorized.status_code == 200
    assert fake_transcriber.calls == 1


def test_streams_pcm_audio(client: TestClient, fake_transcriber) -> None:
    with client.websocket_connect(
        "/v1/transcriptions/stream?sample_rate=8000"
    ) as websocket:
        assert websocket.receive_json() == {
            "type": "ready",
            "sample_rate": 8000,
            "encoding": "pcm_s16le",
            "channels": 1,
        }

        websocket.send_bytes(b"\x01\x00")
        assert websocket.receive_json() == {"type": "partial", "text": "hel"}

        websocket.send_bytes(b"\x02\x00")
        assert websocket.receive_json() == {
            "type": "final",
            "text": "hello",
            "words": [
                {"word": "hello", "start": 0.0, "end": 0.5, "confidence": 0.98}
            ],
        }

        websocket.send_text("eof")
        assert websocket.receive_json() == {
            "type": "final",
            "text": "world",
            "words": [
                {"word": "world", "start": 0.5, "end": 1.0, "confidence": 0.97}
            ],
        }

    assert fake_transcriber.sample_rates == [8000.0]
    assert fake_transcriber.stream.chunks == [b"\x01\x00", b"\x02\x00"]
    assert fake_transcriber.stream.finished


def test_stream_rejects_incomplete_pcm_samples(client: TestClient) -> None:
    with client.websocket_connect("/v1/transcriptions/stream") as websocket:
        websocket.receive_json()
        websocket.send_bytes(b"\x00")
        assert websocket.receive_json() == {
            "type": "error",
            "detail": "Audio must contain complete 16-bit PCM samples.",
        }
        with pytest.raises(WebSocketDisconnect) as disconnected:
            websocket.receive_json()

    assert disconnected.value.code == 1003


def test_stream_enforces_audio_limit(fake_transcriber) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, max_audio_bytes=2)
    ) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as websocket:
            websocket.receive_json()
            websocket.send_bytes(b"\x00\x00\x00\x00")
            assert websocket.receive_json() == {
                "type": "error",
                "detail": "Audio exceeds the 2-byte stream limit.",
            }
            with pytest.raises(WebSocketDisconnect) as disconnected:
                websocket.receive_json()

    assert disconnected.value.code == 1009
    assert fake_transcriber.stream.chunks == []


def test_stream_requires_api_key_when_configured(fake_transcriber) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, api_key="test-secret")
    ) as client:
        with pytest.raises(WebSocketDisconnect) as disconnected:
            with client.websocket_connect("/v1/transcriptions/stream"):
                pass

        assert disconnected.value.code == 1008

        with client.websocket_connect(
            "/v1/transcriptions/stream", headers={"X-API-Key": "test-secret"}
        ) as websocket:
            assert websocket.receive_json()["type"] == "ready"

    assert fake_transcriber.sample_rates == [16000.0]
