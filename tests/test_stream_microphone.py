import importlib.util
from pathlib import Path
from types import SimpleNamespace

MODULE_PATH = Path(__file__).parents[1] / "scripts" / "stream_microphone.py"
SPEC = importlib.util.spec_from_file_location("stream_microphone", MODULE_PATH)
assert SPEC and SPEC.loader
stream_microphone = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stream_microphone)
AudioBuffer = stream_microphone.AudioBuffer
send_pending_audio = stream_microphone.send_pending_audio


def callback_status(*, input_overflow: bool = False) -> SimpleNamespace:
    return SimpleNamespace(input_overflow=input_overflow)


def test_microphone_callback_copies_audio_before_returning() -> None:
    audio_buffer = AudioBuffer()
    source = bytearray(b"\x01\x00")
    audio_buffer.callback(source, 1, {}, callback_status())

    source[0] = 2

    assert audio_buffer.get_nowait() == b"\x01\x00"


def test_microphone_buffer_is_bounded_and_reports_dropped_audio(capsys) -> None:
    audio_buffer = AudioBuffer(max_chunks=1)
    audio_buffer.callback(b"first", 1, {}, callback_status())
    audio_buffer.callback(b"second", 1, {}, callback_status())

    assert audio_buffer.get_nowait() == b"first"
    audio_buffer.print_warnings()

    assert "audio send buffer filled; audio was dropped" in capsys.readouterr().out


def test_microphone_input_overflow_is_reported_outside_callback(capsys) -> None:
    audio_buffer = AudioBuffer()
    audio_buffer.callback(
        b"audio", 1, {}, callback_status(input_overflow=True)
    )

    assert capsys.readouterr().out == ""
    audio_buffer.print_warnings()

    assert "microphone input overflowed; audio was dropped" in capsys.readouterr().out


def test_pending_audio_is_sent_in_capture_order() -> None:
    class FakeWebSocket:
        def __init__(self) -> None:
            self.sent: list[bytes] = []

        def send(self, audio: bytes) -> None:
            self.sent.append(audio)

    websocket = FakeWebSocket()
    audio_buffer = AudioBuffer()
    for audio in (b"first", b"second", b"third"):
        audio_buffer.callback(audio, 1, {}, callback_status())

    send_pending_audio(websocket, audio_buffer)

    assert websocket.sent == [b"first", b"second", b"third"]
