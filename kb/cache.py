"""Remember answers to opening questions in Redis, so repeats return at once."""
import hashlib
import json
import logging
import time

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

log = logging.getLogger(__name__)

TTL_SECONDS = 12 * 3600  # Articles sync daily, so answers must not live much longer.
PAUSE_SECONDS = 60  # How long to leave Redis alone after an error.


class AnswerCache:
    """Without Redis, or while it is down, every lookup is simply a miss."""

    def __init__(self, url: str | None, version: str):
        # The version is part of every key, so changing the models or prompt starts afresh.
        self.version = version
        # No retries: when Redis is down, asking the model is better than waiting.
        self.client = redis.Redis.from_url(
            url, socket_timeout=1, socket_connect_timeout=1, retry=Retry(NoBackoff(), 0),
            decode_responses=True) if url else None
        self.paused_until = 0.0

    def _available(self) -> bool:
        return self.client is not None and time.monotonic() >= self.paused_until

    def _pause(self, error: Exception) -> None:
        self.paused_until = time.monotonic() + PAUSE_SECONDS
        log.warning("Redis paused for %ds: %s", PAUSE_SECONDS, error)

    def _key(self, question: str) -> str:
        normalized = " ".join(question.lower().split()).rstrip(" ?!.")
        return "answer:" + hashlib.sha256(f"{self.version}\n{normalized}".encode()).hexdigest()

    def get(self, question: str) -> tuple[str, str] | None:
        if not self._available():
            return None
        try:
            value = self.client.get(self._key(question))
            return tuple(json.loads(value)) if value else None
        except redis.RedisError as error:
            self._pause(error)
            return None

    def set(self, question: str, answer: str, answer_id: str) -> None:
        if not self._available():
            return
        try:
            self.client.set(self._key(question), json.dumps([answer, answer_id]), ex=TTL_SECONDS)
        except redis.RedisError as error:
            self._pause(error)
