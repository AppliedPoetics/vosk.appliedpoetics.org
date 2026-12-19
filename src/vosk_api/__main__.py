import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "vosk_api.main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
        workers=1,
    )


if __name__ == "__main__":
    main()
