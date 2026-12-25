import time
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

import kb.assistant
from kb.assistant import GREETING_REPLY, Assistant, Busy, CallBudget, with_citations

URL = "https://support.optisigns.com/hc/en-us/articles/1-A"


def answer(text, answer_id):
    """The events Gemini streams for one answer."""
    return [NS(event_type="step.start", step=NS(type="file_search_call")),
            NS(event_type="step.start", step=NS(type="file_search_result")),
            NS(event_type="step.delta", delta=NS(type="text", text=text)),
            NS(event_type="interaction.completed", interaction=NS(id=answer_id))]


@pytest.fixture
def assistant():
    bot = Assistant.__new__(Assistant)  # Skip the network calls in __init__.
    bot.client, bot.store, bot.cache = MagicMock(), NS(store_id="store"), MagicMock()
    bot.cache.get.return_value = None
    bot.budget = CallBudget(100)
    return bot


def test_greeting_is_answered_without_the_model(assistant):
    assert assistant.ask(" Hello! ", "id-1") == (GREETING_REPLY, "id-1")
    assistant.client.interactions.create.assert_not_called()


def test_greeting_with_a_question_reaches_the_model(assistant):
    assistant.client.interactions.create.return_value = answer("Yes", "id-1")
    assert assistant.ask("Hi, how do I pair a screen?") == ("Yes", "id-1")


def test_second_model_answers_when_the_first_fails(assistant):
    assistant.client.interactions.create.side_effect = [RuntimeError("503"), answer("Yes", "id-2")]
    assert assistant.ask("Question", "id-1") == ("Yes", "id-2")
    calls = assistant.client.interactions.create.call_args_list
    assert calls[0].kwargs["model"] != calls[1].kwargs["model"]
    assert calls[1].kwargs["previous_interaction_id"] == "id-1"


def test_cached_answer_skips_the_model(assistant):
    assistant.cache.get.return_value = ("Saved", "id-9")
    assert assistant.ask("Question") == ("Saved", "id-9")
    assistant.client.interactions.create.assert_not_called()


def test_only_opening_questions_are_cached(assistant):
    assistant.client.interactions.create.return_value = answer("Yes", "id-2")
    assistant.ask("Follow-up", "id-1")
    assistant.cache.get.assert_not_called()
    assistant.cache.set.assert_not_called()
    assistant.ask("Opening")
    assistant.cache.set.assert_called_once_with("Opening", "Yes", "id-2")


def test_raises_when_every_model_fails(assistant):
    assistant.client.interactions.create.side_effect = RuntimeError("503")
    with pytest.raises(RuntimeError):
        assistant.ask("Question")


def test_stream_reports_real_steps_in_order(assistant):
    assistant.client.interactions.create.return_value = answer("Yes", "id-1")
    assert list(assistant.stream("Question")) == [
        {"type": "status", "status": "searching"}, {"type": "status", "status": "reading"},
        {"type": "text", "text": "Yes"}, {"type": "done", "answer": "Yes", "id": "id-1"}]


def test_cut_off_answer_restarts_with_the_second_model(assistant):
    assistant.client.interactions.create.side_effect = [answer("Ye", "x")[:-1], answer("Yes", "id-2")]
    types = [event["type"] for event in assistant.stream("Question")]
    assert types == ["status", "status", "text", "restart", "status", "status", "text", "done"]
    assistant.cache.set.assert_called_once_with("Question", "Yes", "id-2")


def test_silent_model_is_replaced(assistant, monkeypatch):
    monkeypatch.setattr(kb.assistant, "MODELS", [("slow", "low", 0.05), ("fast", "low", 5)])

    def create(model, **_):
        if model == "slow":
            time.sleep(1)
        return answer("Yes", model)

    assistant.client.interactions.create.side_effect = create
    assert assistant.ask("Question") == ("Yes", "fast")


def test_full_quota_moves_to_the_second_model_then_refuses(assistant):
    now = [0]
    assistant.budget = CallBudget(1, clock=lambda: now[0])
    create = assistant.client.interactions.create
    create.side_effect = lambda **_: answer("Yes", "id")
    assistant.ask("One")
    assistant.ask("Two")
    models = [call.kwargs["model"] for call in create.call_args_list]
    assert models == [model for model, *_ in kb.assistant.MODELS]
    with pytest.raises(Busy):
        assistant.ask("Three")
    assert create.call_count == 2
    now[0] = 60
    assert assistant.ask("Four") == ("Yes", "id")


def test_suggests_the_next_question_after_the_answer(assistant):
    assistant.client.interactions.create.side_effect = [answer("Yes", "id-1"), NS(output_text=" What next? \n")]
    events = list(assistant.stream("Question"))
    assert [event["type"] for event in events[-2:]] == ["done", "suggestion"]
    assert events[-1]["text"] == "What next?"


@pytest.mark.parametrize("text", ["", "x" * 121, "One?\nTwo?"])
def test_unusable_suggestions_are_dropped(assistant, text):
    assistant.client.interactions.create.side_effect = [answer("Yes", "id-1"), NS(output_text=text)]
    assert list(assistant.stream("Question"))[-1]["type"] == "done"


def test_suggestions_leave_calls_for_real_answers():
    budget = CallBudget(4)
    assert [budget.take("m", 0.5) for _ in range(3)] == [True, True, False]
    assert [budget.take("m") for _ in range(3)] == [True, True, False]


def test_inline_links_become_citation_lines():
    assert with_citations(f"See [A]({URL}) or [A]({URL}).") == f"See [A]({URL}) or [A]({URL}).\n\nArticle URL: {URL}"


def test_citation_written_as_a_link_becomes_a_plain_line():
    assert with_citations(f"Yes\n\n[Article URL: {URL}]({URL})") == f"Yes\n\nArticle URL: {URL}"


def test_existing_citations_and_plain_answers_are_unchanged():
    for answer in (f"Yes\n\nArticle URL: {URL}", "I only answer from the docs."):
        assert with_citations(answer) == answer
