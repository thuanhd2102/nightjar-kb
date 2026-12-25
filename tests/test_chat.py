import json
import threading
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chat import RateLimiter, make_handler
from kb.assistant import Busy

DONE = {"type": "done", "answer": "Answer", "id": "id-1"}


@pytest.fixture
def server():
    assistant = MagicMock()
    assistant.stream.side_effect = lambda *_: iter([{"type": "text", "text": "Ans"}, DONE])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(assistant, RateLimiter(per_minute=2, per_day=100)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield assistant, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def post(url, data, content_type="application/json"):
    request = Request(f"{url}/api/chat", json.dumps(data).encode(), {"Content-Type": content_type})
    try:
        with urlopen(request) as response:
            return response.status, [json.loads(line) for line in response]
    except HTTPError as error:
        return error.code, json.load(error)


def test_answers_and_continues_the_conversation(server):
    assistant, url = server
    status, events = post(url, {"question": " Hi ", "previous_id": "id-0"})
    assert (status, events) == (200, [{"type": "text", "text": "Ans"}, DONE])
    assistant.stream.assert_called_once_with("Hi", "id-0")


@pytest.mark.parametrize("body", [{}, [], {"question": " "}, {"question": 5}, {"question": "x" * 1001}])
def test_rejects_bad_questions(server, body):
    assistant, url = server
    assert post(url, body)[0] == 400
    assistant.stream.assert_not_called()


def test_rejects_non_json_requests(server):
    assert post(server[1], {"question": "Hi"}, "text/plain")[0] == 404


def test_refuses_too_many_questions(server):
    assistant, url = server
    assert [post(url, {"question": "Hi"})[0] for _ in range(3)] == [200, 200, 429]
    assert assistant.stream.call_count == 2


def test_limits_reset_over_time():
    now = [0]
    limiter = RateLimiter(per_minute=1, per_day=3, clock=lambda: now[0])
    assert limiter.check("a") is None and "wait a minute" in limiter.check("a")
    assert limiter.check("b") is None  # Visitors are counted separately.
    now[0] = 61
    assert limiter.check("a") is None and "daily" in limiter.check("c")
    now[0] = 86400
    assert limiter.check("c") is None


def failing_stream():
    yield {"type": "text", "text": "Ans"}
    raise RuntimeError("secret detail")


def test_hides_error_details(server):
    assistant, url = server
    assistant.stream.side_effect = lambda *_: failing_stream()
    _, events = post(url, {"question": "Hi"})
    assert [e["type"] for e in events] == ["text", "error"]
    assert "secret" not in events[1]["error"]


def test_tells_visitors_when_the_quota_is_used_up(server):
    assistant, url = server
    assistant.stream.side_effect = lambda *_: busy_stream()
    _, events = post(url, {"question": "Hi"})
    assert events[0]["type"] == "error" and "in a minute" in events[0]["error"]


def busy_stream():
    raise Busy
    yield
