#!/usr/bin/env python3
"""Manually test live transcription with audio from the computer microphone."""

import argparse
import json
import os
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DEFAULT_URL = "wss://vosk.appliedpoetics.org/v1/transcriptions/stream"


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

    from websockets.exceptions import ConnectionClosedOK
    from websockets.sync.client import connect

    device = args.device
    if device is not None and device.isdecimal():
        device = int(device)

    device_info = sd.query_devices(device=device, kind="input")
    sample_rate = args.sample_rate or int(device_info["default_samplerate"])

    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    url = stream_url(args.url, sample_rate)
    blocksize = sample_rate // 4

    with connect(url, additional_headers=headers, open_timeout=10) as websocket:
        ready = receive_message(websocket)
        if ready.get("type") != "ready":
            raise RuntimeError(f"Expected a ready message, received: {ready}")
        print(
            f"Connected at {ready['sample_rate']} Hz. Speak into the microphone; "
            "press Ctrl+C to stop."
        )

        with sd.RawInputStream(
            samplerate=sample_rate,
            blocksize=blocksize,
            device=device,
            channels=1,
            dtype="int16",
        ) as microphone:
            deadline = time.monotonic() + args.seconds if args.seconds else None
            try:
                while deadline is None or time.monotonic() < deadline:
                    audio, overflowed = microphone.read(blocksize)
                    if overflowed:
                        print("\nWarning: microphone input overflowed.", flush=True)
                    websocket.send(bytes(audio))
                    print_result(receive_message(websocket))
            except KeyboardInterrupt:
                pass

        print("\nFinishing transcription...", flush=True)
        websocket.send("eof")
        try:
            while True:
                print_result(receive_message(websocket))
        except ConnectionClosedOK:
            pass


if __name__ == "__main__":
    main()
