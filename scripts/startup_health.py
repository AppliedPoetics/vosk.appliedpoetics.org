#!/usr/bin/env python3
"""Answer App Platform health checks while the model is installed at startup."""

import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class StartupHealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path in {"/health/live", "/health/ready"}:
            body = b'{"status":"starting"}'
            self.send_response(200)
        else:
            body = b'{"detail":"Model initialization is in progress."}'
            self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), StartupHealthHandler)
    print(f"Startup health listener running on port {port}.", flush=True)
    server.serve_forever()
