#!/usr/bin/env python3
import argparse
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

DEFAULT_MODEL_URL = (
    "https://alphacephei.com/vosk/models/vosk-model-en-us-0.42-gigaspeech.zip"
)


def download_model(url: str, output: Path) -> None:
    if output.exists():
        raise FileExistsError(f"Model output already exists: {output}")

    with tempfile.TemporaryDirectory(prefix="vosk-model-") as temporary_directory:
        temporary_path = Path(temporary_directory)
        archive_path = temporary_path / "model.zip"
        with urllib.request.urlopen(url, timeout=120) as response:
            with archive_path.open("wb") as archive:
                shutil.copyfileobj(response, archive)

        with zipfile.ZipFile(archive_path) as archive:
            roots = set()
            for member in archive.infolist():
                member_path = PurePosixPath(member.filename)
                if member_path.is_absolute() or ".." in member_path.parts:
                    raise ValueError("Model archive contains an unsafe path.")
                if member_path.parts:
                    roots.add(member_path.parts[0])

            if len(roots) != 1:
                raise ValueError("Model archive must contain one top-level directory.")

            archive.extractall(temporary_path)
            extracted_model = temporary_path / roots.pop()

        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(extracted_model), output)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download and extract a Vosk model.")
    parser.add_argument("--url", default=DEFAULT_MODEL_URL)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("models/vosk-model-en-us-0.42-gigaspeech"),
    )
    args = parser.parse_args()
    download_model(args.url, args.output)
    print(f"Model installed at {args.output}")


if __name__ == "__main__":
    main()
