from unittest.mock import MagicMock

import redis

from kb.cache import TTL_SECONDS, AnswerCache


def make_cache(version="v1"):
    cache = AnswerCache("redis://unused", version)
    data = {}
    cache.client = MagicMock()
    cache.client.get.side_effect = data.get
    cache.client.set.side_effect = lambda key, value, ex: data.update({key: value})
    return cache


def test_same_question_in_another_form_is_a_hit():
    cache = make_cache()
    cache.set("How do I pair a screen?", "Answer", "id-1")
    assert cache.get("  how do I  PAIR a screen ") == ("Answer", "id-1")
    assert cache.get("How do I unpair a screen?") is None
    assert cache.client.set.call_args.kwargs["ex"] == TTL_SECONDS


def test_version_is_part_of_the_key():
    assert make_cache("v1")._key("Q") != make_cache("v2")._key("Q")


def test_redis_failure_is_a_miss_and_pauses_the_cache():
    cache = make_cache()
    cache.client.get.side_effect = cache.client.set.side_effect = redis.ConnectionError("down")
    assert cache.get("Q") is None
    cache.set("Q", "A", "id")
    cache.client.set.assert_not_called()


def test_works_without_redis():
    cache = AnswerCache(None, "v1")
    cache.set("Q", "A", "id")
    assert cache.get("Q") is None
