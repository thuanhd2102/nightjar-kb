import json
import threading
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from chat import RateLimiter, make_handler


@pytest.fixture
def server():
    assistant = MagicMock()
    assistant.ask.return_value = ("Answer", "id-1")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(assistant, RateLimiter(per_minute=2, per_day=100)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield assistant, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def post(url, data, content_type="application/json"):
    request = Request(f"{url}/api/chat", json.dumps(data).encode(), {"Content-Type": content_type})
    try:
        with urlopen(request) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def test_answers_and_continues_the_conversation(server):
    assistant, url = server
    assert post(url, {"question": " Hi ", "previous_id": "id-0"}) == (200, {"answer": "Answer", "id": "id-1"})
    assistant.ask.assert_called_once_with("Hi", "id-0")


@pytest.mark.parametrize("body", [{}, [], {"question": " "}, {"question": 5}, {"question": "x" * 1001}])
def test_rejects_bad_questions(server, body):
    assistant, url = server
    assert post(url, body)[0] == 400
    assistant.ask.assert_not_called()


def test_rejects_non_json_requests(server):
    assert post(server[1], {"question": "Hi"}, "text/plain")[0] == 404


def test_refuses_too_many_questions(server):
    assistant, url = server
    assert [post(url, {"question": "Hi"})[0] for _ in range(3)] == [200, 200, 429]
    assert assistant.ask.call_count == 2


def test_limits_reset_over_time():
    now = [0]
    limiter = RateLimiter(per_minute=1, per_day=3, clock=lambda: now[0])
    assert limiter.check("a") is None and "wait a minute" in limiter.check("a")
    assert limiter.check("b") is None  # Visitors are counted separately.
    now[0] = 61
    assert limiter.check("a") is None and "daily" in limiter.check("c")
    now[0] = 86400
    assert limiter.check("c") is None


def test_hides_error_details(server):
    assistant, url = server
    assistant.ask.side_effect = RuntimeError("secret detail")
    status, data = post(url, {"question": "Hi"})
    assert status == 502 and "secret" not in data["error"]
