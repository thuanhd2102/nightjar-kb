"""Chat page for the assistant: python chat.py, then open http://localhost:8000"""
import json
import logging
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from kb.assistant import Assistant, Busy

PAGE = Path(__file__).parent / "web" / "index.html"
MAX_QUESTION = 1000
MAX_BODY = 20_000
PER_MINUTE = 5  # Questions per visitor.
DAILY_LIMIT = 200  # Questions from everyone together.

log = logging.getLogger("chat")


class RateLimiter:
    """In-memory limits that protect the shared Gemini quota on a public page."""

    def __init__(self, per_minute: int, per_day: int, clock=time.time):
        self.per_minute, self.per_day, self.clock = per_minute, per_day, clock
        self.recent: deque[tuple[float, str]] = deque()
        self.day, self.used = None, 0
        self.lock = threading.Lock()

    def check(self, visitor: str) -> str | None:
        """Count one question; return a message when it must be refused."""
        with self.lock:
            now = self.clock()
            if self.day != int(now // 86400):
                self.day, self.used = int(now // 86400), 0
            while self.recent and self.recent[0][0] <= now - 60:
                self.recent.popleft()
            if self.used >= self.per_day:
                return "The daily question limit is reached. Please come back tomorrow."
            if sum(name == visitor for _, name in self.recent) >= self.per_minute:
                return "Too many questions. Please wait a minute."
            self.used += 1
            self.recent.append((now, visitor))
            return None


def make_handler(assistant, limiter: RateLimiter) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30  # Drop clients that connect but never finish sending.

        def do_GET(self):
            if self.path == "/":
                self._send(200, "text/html; charset=utf-8", PAGE.read_bytes())
            else:
                self._json(404, {"error": "Not found"})

        def do_POST(self):
            # Requiring JSON makes browsers block requests sent by other websites.
            if self.path != "/api/chat" or self.headers.get_content_type() != "application/json":
                return self._json(404, {"error": "Not found"})
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= MAX_BODY:
                    raise ValueError("bad size")
                body = json.loads(self.rfile.read(size))
                question, previous_id = body["question"].strip(), body.get("previous_id")
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._json(400, {"error": "Invalid request."})
            if not 0 < len(question) <= MAX_QUESTION:
                return self._json(400, {"error": f"Questions must be 1 to {MAX_QUESTION} characters."})
            # Hosting proxies put the visitor first here. It can be faked, so the daily
            # limit is the real protection.
            visitor = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()
            refusal = limiter.check(visitor)
            if refusal:
                return self._json(429, {"error": refusal})
            self._stream(assistant.stream(question, previous_id))

        def _stream(self, events) -> None:
            """Send one JSON object per line, each as soon as it is ready."""
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")  # Ask proxies not to hold lines back.
            self.end_headers()
            try:
                for event in events:
                    self._line(event)
            except ConnectionError:
                pass  # The visitor closed the page.
            except Busy:
                self._line({"type": "error", "error": "Many people are asking right now. Please try again in a minute."})
            except Exception:
                log.exception("Question failed")
                self._line({"type": "error", "error": "The assistant could not answer. Please try again."})

        def _line(self, event: dict) -> None:
            self.wfile.write(json.dumps(event).encode() + b"\n")
            self.wfile.flush()

        def _json(self, status: int, data: dict) -> None:
            self._send(status, "application/json", json.dumps(data).encode())

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    return Handler


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    # Localhost only by default; hosting platforms set HOST=0.0.0.0 and PORT.
    address = (os.getenv("HOST") or "127.0.0.1", int(os.getenv("PORT") or 8000))
    limiter = RateLimiter(PER_MINUTE, int(os.getenv("DAILY_LIMIT") or DAILY_LIMIT))
    server = ThreadingHTTPServer(address, make_handler(Assistant(), limiter))
    print(f"Chat ready at http://localhost:{address[1]} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
