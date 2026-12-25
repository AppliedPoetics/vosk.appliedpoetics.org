import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from vosk_api.main import create_app
from vosk_api.transcriber import InvalidAudioError


def test_health_checks(client: TestClient) -> None:
    for path in ("/health/live", "/health/ready"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_asyncapi_documents_the_websocket_contract(client: TestClient) -> None:
    response = client.get("/asyncapi.json")

    assert response.status_code == 200
    document = response.json()
    assert document["asyncapi"] == "3.0.0"
    channel = document["channels"]["transcriptionStream"]
    assert channel["address"] == "/v1/transcriptions/stream"
    sample_rate = channel["bindings"]["ws"]["query"]["properties"]["sample_rate"]
    assert sample_rate == {
        "type": "integer",
        "minimum": 8000,
        "maximum": 48000,
        "default": 16000,
    }
    assert document["operations"]["receiveAudio"]["action"] == "receive"
    assert document["operations"]["sendResults"]["action"] == "send"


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
            "words": [{"word": "hello", "start": 0.0, "end": 0.5, "confidence": 0.98}],
        }

        websocket.send_text("eof")
        assert websocket.receive_json() == {
            "type": "final",
            "text": "world",
            "words": [{"word": "world", "start": 0.5, "end": 1.0, "confidence": 0.97}],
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


def test_http_maps_invalid_audio_to_bad_request(
    fake_transcriber, wav_bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject_audio(_audio) -> None:
        raise InvalidAudioError("Audio must be a valid WAV file.")

    monkeypatch.setattr(fake_transcriber, "transcribe", reject_audio)
    with TestClient(create_app(transcriber=fake_transcriber)) as client:
        response = client.post(
            "/v1/transcriptions",
            files={"audio": ("speech.wav", wav_bytes(), "audio/wav")},
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "Audio must be a valid WAV file."}


@pytest.mark.parametrize("sample_rate", [0, 4000, 48001])
def test_stream_rejects_unsupported_sample_rates(
    fake_transcriber, sample_rate: int
) -> None:
    with TestClient(create_app(transcriber=fake_transcriber)) as client:
        with pytest.raises(WebSocketDisconnect) as disconnected:
            with client.websocket_connect(
                f"/v1/transcriptions/stream?sample_rate={sample_rate}"
            ):
                pass

    assert disconnected.value.code == 1008
    assert fake_transcriber.sample_rates == []


def test_stream_rejects_oversized_frames(fake_transcriber) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, max_stream_frame_bytes=4)
    ) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as websocket:
            websocket.receive_json()
            websocket.send_bytes(b"\x00\x00\x00\x00\x00\x00")
            assert websocket.receive_json() == {
                "type": "error",
                "detail": "Audio frames may not exceed 4 bytes.",
            }
            with pytest.raises(WebSocketDisconnect) as disconnected:
                websocket.receive_json()

    assert disconnected.value.code == 1009
    assert fake_transcriber.stream.chunks == []


def test_stream_rejects_unexpected_text_frames(fake_transcriber) -> None:
    with TestClient(create_app(transcriber=fake_transcriber)) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as websocket:
            websocket.receive_json()
            websocket.send_text("done")
            assert websocket.receive_json() == {
                "type": "error",
                "detail": "Text frames may only contain 'eof'.",
            }
            with pytest.raises(WebSocketDisconnect) as disconnected:
                websocket.receive_json()

    assert disconnected.value.code == 1003
    assert not fake_transcriber.stream.finished


def test_stream_times_out_when_idle(fake_transcriber) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, stream_idle_timeout_seconds=0.01)
    ) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as websocket:
            websocket.receive_json()
            assert websocket.receive_json() == {
                "type": "error",
                "detail": (
                    "No audio or control frames were received before "
                    "the stream idle timeout."
                ),
            }
            with pytest.raises(WebSocketDisconnect) as disconnected:
                websocket.receive_json()

    assert disconnected.value.code == 1008


def test_stream_enforces_maximum_duration(fake_transcriber) -> None:
    with TestClient(
        create_app(
            transcriber=fake_transcriber,
            stream_idle_timeout_seconds=10,
            max_stream_seconds=0.01,
        )
    ) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as websocket:
            websocket.receive_json()
            assert websocket.receive_json() == {
                "type": "error",
                "detail": "The stream exceeded its maximum duration.",
            }
            with pytest.raises(WebSocketDisconnect) as disconnected:
                websocket.receive_json()

    assert disconnected.value.code == 1008


def test_stream_capacity_is_enforced_and_released(fake_transcriber) -> None:
    with TestClient(
        create_app(transcriber=fake_transcriber, max_concurrent_streams=1)
    ) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as first:
            assert first.receive_json()["type"] == "ready"
            with client.websocket_connect("/v1/transcriptions/stream") as second:
                assert second.receive_json() == {
                    "type": "error",
                    "detail": "Too many active transcription streams. Try again later.",
                }
                with pytest.raises(WebSocketDisconnect) as disconnected:
                    second.receive_json()
                assert disconnected.value.code == 1013

            first.send_text("eof")
            assert first.receive_json()["type"] == "final"

        with client.websocket_connect("/v1/transcriptions/stream") as third:
            assert third.receive_json()["type"] == "ready"


def test_client_disconnect_does_not_finish_stream(fake_transcriber) -> None:
    with TestClient(create_app(transcriber=fake_transcriber)) as client:
        with client.websocket_connect("/v1/transcriptions/stream") as websocket:
            websocket.receive_json()
            websocket.send_bytes(b"\x00\x00")
            websocket.receive_json()

    assert not fake_transcriber.stream.finished


@pytest.mark.parametrize(
    "origin",
    [
        "https://api.appliedpoetics.org",
        "https://appliedpoetics.org",
        "https://www.appliedpoetics.org",
        "http://localhost:4321",
        "http://127.0.0.1:4321",
    ],
)
def test_upload_cors_allows_web_origins(client: TestClient, origin: str) -> None:
    response = client.options(
        "/v1/transcriptions",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-api-key",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
