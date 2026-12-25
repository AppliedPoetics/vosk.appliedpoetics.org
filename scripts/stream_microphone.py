#!/usr/bin/env python3
"""Manually test live transcription with audio from the computer microphone."""

import argparse
import json
import os
import queue
import threading
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from websockets.exceptions import ConnectionClosedOK

DEFAULT_URL = "wss://vosk.appliedpoetics.org/v1/transcriptions/stream"
AUDIO_QUEUE_CHUNKS = 16


class AudioBuffer:
    """Buffer microphone callbacks without blocking PortAudio's audio thread."""

    def __init__(self, max_chunks: int = AUDIO_QUEUE_CHUNKS) -> None:
        self._chunks: queue.Queue[bytes] = queue.Queue(maxsize=max_chunks)
        self._input_overflowed = threading.Event()
        self._send_buffer_filled = threading.Event()

    def callback(self, indata, _frames, _time_info, status) -> None:
        if status.input_overflow:
            self._input_overflowed.set()
        try:
            # The callback's buffer is only valid until the callback returns.
            self._chunks.put_nowait(bytes(indata))
        except queue.Full:
            self._send_buffer_filled.set()

    def get(self, timeout: float | None = None) -> bytes:
        return self._chunks.get(timeout=timeout)

    def get_nowait(self) -> bytes:
        return self._chunks.get_nowait()

    def print_warnings(self) -> None:
        if self._input_overflowed.is_set():
            self._input_overflowed.clear()
            print(
                "\nWarning: microphone input overflowed; audio was dropped.",
                flush=True,
            )
        if self._send_buffer_filled.is_set():
            self._send_buffer_filled.clear()
            print(
                "\nWarning: audio send buffer filled; audio was dropped.",
                flush=True,
            )


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return number


def positive_float(value: str) -> float:
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return number


def stream_url(url: str, sample_rate: int) -> str:
    parts = urlsplit(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != "sample_rate"
    ]
    query.append(("sample_rate", str(sample_rate)))
    return urlunsplit(parts._replace(query=urlencode(query)))


def receive_message(websocket) -> dict:
    message = websocket.recv()
    if isinstance(message, bytes):
        raise RuntimeError("Server returned an unexpected binary message.")
    result = json.loads(message)
    if result.get("type") == "error":
        raise RuntimeError(result.get("detail", "Server returned an error."))
    return result


def print_result(message: dict) -> None:
    message_type = message.get("type")
    if message_type == "partial":
        print(f"\r\x1b[KPartial: {message.get('text', '')}", end="", flush=True)
    elif message_type == "final":
        print(f"\r\x1b[KFinal: {message.get('text', '')}")
    else:
        print(f"\r\x1b[KServer: {message}")


def receive_results(
    websocket, done: threading.Event, errors: list[Exception]
) -> None:
    try:
        while True:
            print_result(receive_message(websocket))
    except ConnectionClosedOK:
        pass
    except Exception as exc:
        errors.append(exc)
    finally:
        done.set()


def check_receiver(done: threading.Event, errors: list[Exception]) -> None:
    if errors:
        raise errors[0]
    if done.is_set():
        raise RuntimeError("Server closed the connection before transcription finished.")


def send_pending_audio(websocket, audio_buffer: AudioBuffer) -> None:
    while True:
        try:
            audio = audio_buffer.get_nowait()
        except queue.Empty:
            break
        audio_buffer.print_warnings()
        websocket.send(audio)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stream microphone audio to the Vosk WebSocket API."
    )
    parser.add_argument("--url", default=DEFAULT_URL, help="WebSocket stream URL")
    parser.add_argument(
        "--sample-rate",
        type=positive_int,
        help="microphone sample rate (default: device native rate)",
    )
    parser.add_argument(
        "--device", help="input device index or name (default: system microphone)"
    )
    parser.add_argument(
        "--seconds",
        type=positive_float,
        help="stop automatically after this many seconds (default: Ctrl+C)",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("VOSK_API_KEY"),
        help="API key (default: VOSK_API_KEY environment variable)",
    )
    parser.add_argument(
        "--list-devices", action="store_true", help="list audio devices and exit"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise SystemExit(
            "Microphone support is not installed. Run 'uv sync' and try again."
        ) from exc
    except OSError as exc:
        raise SystemExit(
            "The PortAudio system library is required. Install it with "
            "'sudo apt-get install libportaudio2' on Debian/Ubuntu, "
            "'sudo dnf install portaudio' on Fedora, or 'brew install portaudio' "
            "on macOS."
        ) from exc

    if args.list_devices:
        print(sd.query_devices())
        return

    from websockets.sync.client import connect

    device = args.device
    if device is not None and device.isdecimal():
        device = int(device)

    device_info = sd.query_devices(device=device, kind="input")
    sample_rate = args.sample_rate or int(device_info["default_samplerate"])

    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    url = stream_url(args.url, sample_rate)
    blocksize = sample_rate // 4

    # Audio and transcription messages keep the stream active. Client keepalive
    # pings can otherwise time out while the recognition service is busy.
    with connect(
        url,
        additional_headers=headers,
        open_timeout=10,
        ping_interval=None,
    ) as websocket:
        ready = receive_message(websocket)
        if ready.get("type") != "ready":
            raise RuntimeError(f"Expected a ready message, received: {ready}")
        print(
            f"Connected at {ready['sample_rate']} Hz. Speak into the microphone; "
            "press Ctrl+C to stop."
        )

        audio_buffer = AudioBuffer()
        receiver_done = threading.Event()
        receiver_errors: list[Exception] = []
        receiver = threading.Thread(
            target=receive_results,
            args=(websocket, receiver_done, receiver_errors),
            name="websocket-receiver",
            daemon=True,
        )
        receiver.start()

        with sd.RawInputStream(
            samplerate=sample_rate,
            blocksize=blocksize,
            device=device,
            channels=1,
            dtype="int16",
            callback=audio_buffer.callback,
        ):
            deadline = time.monotonic() + args.seconds if args.seconds else None
            try:
                while deadline is None or time.monotonic() < deadline:
                    check_receiver(receiver_done, receiver_errors)
                    try:
                        audio = audio_buffer.get(timeout=0.1)
                    except queue.Empty:
                        audio_buffer.print_warnings()
                        continue
                    audio_buffer.print_warnings()
                    websocket.send(audio)
            except KeyboardInterrupt:
                pass

        # Stop callbacks before flushing so every captured chunk precedes EOF.
        send_pending_audio(websocket, audio_buffer)
        audio_buffer.print_warnings()
        check_receiver(receiver_done, receiver_errors)
        print("\nFinishing transcription...", flush=True)
        websocket.send("eof")
        receiver.join()
        if receiver_errors:
            raise receiver_errors[0]


if __name__ == "__main__":
    main()
