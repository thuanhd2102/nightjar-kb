from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from kb.assistant import GREETING_REPLY, Assistant, with_citations

URL = "https://support.optisigns.com/hc/en-us/articles/1-A"


@pytest.fixture
def assistant():
    bot = Assistant.__new__(Assistant)  # Skip the network calls in __init__.
    bot.client, bot.store, bot.cache = MagicMock(), NS(store_id="store"), MagicMock()
    bot.cache.get.return_value = None
    return bot


def test_greeting_is_answered_without_the_model(assistant):
    assert assistant.ask(" Hello! ", "id-1") == (GREETING_REPLY, "id-1")
    assistant.client.interactions.create.assert_not_called()


def test_greeting_with_a_question_reaches_the_model(assistant):
    assistant.client.interactions.create.return_value = NS(output_text="Yes", id="id-1")
    assert assistant.ask("Hi, how do I pair a screen?") == ("Yes", "id-1")


def test_second_model_answers_when_the_first_fails(assistant):
    assistant.client.interactions.create.side_effect = [RuntimeError("503"), NS(output_text="Yes", id="id-2")]
    assert assistant.ask("Question", "id-1") == ("Yes", "id-2")
    calls = assistant.client.interactions.create.call_args_list
    assert calls[0].kwargs["model"] != calls[1].kwargs["model"]
    assert calls[1].kwargs["previous_interaction_id"] == "id-1"


def test_cached_answer_skips_the_model(assistant):
    assistant.cache.get.return_value = ("Saved", "id-9")
    assert assistant.ask("Question") == ("Saved", "id-9")
    assistant.client.interactions.create.assert_not_called()


def test_only_opening_questions_are_cached(assistant):
    assistant.client.interactions.create.return_value = NS(output_text="Yes", id="id-2")
    assistant.ask("Follow-up", "id-1")
    assistant.cache.get.assert_not_called()
    assistant.cache.set.assert_not_called()
    assistant.ask("Opening")
    assistant.cache.set.assert_called_once_with("Opening", "Yes", "id-2")


def test_raises_when_every_model_fails(assistant):
    assistant.client.interactions.create.side_effect = RuntimeError("503")
    with pytest.raises(RuntimeError):
        assistant.ask("Question")


def test_inline_links_become_citation_lines():
    assert with_citations(f"See [A]({URL}) or [A]({URL}).") == f"See [A]({URL}) or [A]({URL}).\n\nArticle URL: {URL}"


def test_citation_written_as_a_link_becomes_a_plain_line():
    assert with_citations(f"Yes\n\n[Article URL: {URL}]({URL})") == f"Yes\n\nArticle URL: {URL}"


def test_existing_citations_and_plain_answers_are_unchanged():
    for answer in (f"Yes\n\nArticle URL: {URL}", "I only answer from the docs."):
        assert with_citations(answer) == answer
