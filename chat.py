"""Local chat page for the assistant: python chat.py, then open http://localhost:8000"""
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from kb.assistant import Assistant

PAGE = Path(__file__).parent / "web" / "index.html"
MAX_QUESTION = 1000

log = logging.getLogger("chat")


def make_handler(assistant) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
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
                body = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 20_000)))
                question, previous_id = body["question"].strip(), body.get("previous_id")
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._json(400, {"error": "Invalid request."})
            if not 0 < len(question) <= MAX_QUESTION:
                return self._json(400, {"error": f"Questions must be 1 to {MAX_QUESTION} characters."})
            try:
                answer, answer_id = assistant.ask(question, previous_id)
            except Exception:
                log.exception("Question failed")
                return self._json(502, {"error": "The assistant could not answer. Please try again."})
            self._json(200, {"answer": answer, "id": answer_id})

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
    # Localhost only by default: anyone who can reach the page spends the API quota.
    address = (os.getenv("HOST") or "127.0.0.1", int(os.getenv("PORT") or 8000))
    server = ThreadingHTTPServer(address, make_handler(Assistant()))
    print(f"Chat ready at http://localhost:{address[1]} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
