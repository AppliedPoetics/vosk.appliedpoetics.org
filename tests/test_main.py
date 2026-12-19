from fastapi.testclient import TestClient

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
