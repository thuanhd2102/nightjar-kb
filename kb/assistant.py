"""Answer questions from the knowledge base with the OptiBot system prompt."""
import logging
import os
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path

from kb.cache import AnswerCache
from kb.store import KnowledgeBase, make_client

log = logging.getLogger(__name__)

SYSTEM_PROMPT = Path(__file__).parent.parent / "system_prompt.txt"
# (model, thinking level, longest silence in seconds). The second one steps in when the first is
# overloaded, which is quicker than waiting for retries.
MODELS = [("gemini-3.5-flash-lite", "high", 10), ("gemini-3.1-flash-lite", "low", 30)]
# Gemini's free tier allows 15 requests a minute per model; stay a little below it.
CALLS_PER_MINUTE = 12
# Guesses the visitor's next question. Suggestions may use only half of the model's calls,
# because the same model is the fallback for real answers.
SUGGEST_MODEL, SUGGEST_SHARE, SUGGEST_SECONDS = "gemini-3.1-flash-lite", 0.5, 10
SUGGEST_PROMPT = """A visitor to the OptiSigns help center asked the question below and got the answer below.
Write the one question about OptiSigns they are most likely to ask next. Write it in their words and
language, at most 10 words, and do not repeat their question. Reply with the question only.

Question: {question}

Answer: {answer}"""
# Gemini announces each step it starts; these are the ones worth showing.
STATUSES = {"file_search_call": "searching", "file_search_result": "reading"}

GREETING = re.compile(r"(hi|hello|hey|hi there|hello there|good (morning|afternoon|evening))( optibot)?[\s!.,]*", re.I)
GREETING_REPLY = "Hello! I'm OptiBot, the OptiSigns support bot. What do you need help with?"
ARTICLE_LINK = re.compile(r"https://support\.optisigns\.com/hc/en-us/articles/[\w%-]+")


class Busy(Exception):
    """Every model has used up its calls for this minute."""


class CallBudget:
    """Counts the calls to each model over the last minute."""

    def __init__(self, per_minute: int, clock=time.monotonic):
        self.per_minute, self.clock = per_minute, clock
        self.calls: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def take(self, model: str, share: float = 1) -> bool:
        """Count one call, or return False when this share of the minute's calls is used."""
        with self.lock:
            now, calls = self.clock(), self.calls.setdefault(model, deque())
            while calls and calls[0] <= now - 60:
                calls.popleft()
            if len(calls) >= int(self.per_minute * share):
                return False
            calls.append(now)
            return True


class Assistant:
    def __init__(self):
        self.budget = CallBudget(CALLS_PER_MINUTE)
        self.client = make_client(os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY"), attempts=1)
        self.store = KnowledgeBase(self.client, os.getenv("VECTOR_STORE_NAME") or "support-kb",
                                   os.getenv("VECTOR_STORE_ID"))
        version = f"{self.store.store_id}{MODELS}{SYSTEM_PROMPT.read_text(encoding='utf-8')}"
        self.cache = AnswerCache(os.getenv("REDIS_URL"), version)

    def ask(self, question: str, previous_id: str | None = None) -> tuple[str, str | None]:
        """Return the whole answer and an id that lets the next question continue the chat."""
        for event in self.stream(question, previous_id):
            if event["type"] == "done":
                return event["answer"], event["id"]
        raise RuntimeError("no answer")

    def stream(self, question: str, previous_id: str | None = None) -> Iterator[dict]:
        """Yield progress as it happens: status, text and restart events, then one done event,
        then a suggestion for the next question if there is one."""
        if GREETING.fullmatch(question.strip()):
            yield _done(GREETING_REPLY, previous_id)  # No search needed, so answer at once.
            return
        # A follow-up depends on the chat before it, so only opening questions are cached.
        cached = None if previous_id else self.cache.get(question)
        if cached:
            yield _done(*cached)
            yield from self._suggest(question, cached[0])
            return
        tried = False
        for model, thinking, silence in MODELS:
            if not self.budget.take(model):
                continue  # Over its quota, so go straight to the next model.
            tried = True
            try:
                for event in self._generate(question, previous_id, model, thinking, silence):
                    if event["type"] == "done" and not previous_id:
                        self.cache.set(question, event["answer"], event["id"])
                    yield event
                yield from self._suggest(question, event["answer"])
                return
            except Exception as error:
                log.warning("%s failed: %s", model, error)
                yield {"type": "restart"}  # Drop any partial text before the next model starts.
        if not tried:
            raise Busy
        raise RuntimeError("no model could answer")

    def _suggest(self, question: str, answer: str) -> Iterator[dict]:
        """A bonus after the answer, so any problem just means no suggestion."""
        key = f"next question after: {question}\n{answer}"
        saved = self.cache.get(key)
        if saved:
            yield {"type": "suggestion", "text": saved[0]}
            return
        if not self.budget.take(SUGGEST_MODEL, SUGGEST_SHARE):
            return
        try:
            reply = next(_stop_when_silent(lambda: iter([self.client.interactions.create(
                model=SUGGEST_MODEL,
                generation_config={"thinking_level": "low"},
                input=SUGGEST_PROMPT.format(question=question, answer=answer),
                timeout=SUGGEST_SECONDS,
                store=False,
            )]), SUGGEST_SECONDS))
            text = reply.output_text.strip()
        except Exception as error:
            log.warning("No suggestion: %s", error)
            return
        if text and len(text) <= 120 and "\n" not in text:
            self.cache.set(key, text, "")
            yield {"type": "suggestion", "text": text}

    def _generate(self, question, previous_id, model, thinking, silence) -> Iterator[dict]:
        extra = {"previous_interaction_id": previous_id} if previous_id else {}
        events = _stop_when_silent(lambda: self.client.interactions.create(
            model=model,
            generation_config={"thinking_level": thinking},
            system_instruction=SYSTEM_PROMPT.read_text(encoding="utf-8"),
            input=question,
            tools=[{"type": "file_search", "file_search_store_names": [self.store.store_id]}],
            timeout=90,
            stream=True,
            automatic_continuation=False,  # Hidden reconnects would delay the second model.
            **extra,
        ), silence)
        answer = ""
        for event in events:
            if event.event_type == "step.start" and event.step.type in STATUSES:
                yield {"type": "status", "status": STATUSES[event.step.type]}
            elif event.event_type == "step.delta" and event.delta.type == "text":
                answer += event.delta.text
                yield {"type": "text", "text": event.delta.text}
            elif event.event_type == "interaction.completed" and answer:
                yield _done(with_citations(answer), event.interaction.id)
                return
        raise RuntimeError("the answer was empty or cut off")


def _stop_when_silent(start: Callable[[], Iterator], seconds: float) -> Iterator:
    """Pass events on, but raise when none arrives for this long. The SDK's own timeout does
    not reliably end a stalled stream, so it is read in a thread that can be left behind."""
    events = queue.Queue()

    def read():
        try:
            for event in start():
                events.put((event, None))
            events.put((None, None))
        except Exception as error:
            events.put((None, error))

    threading.Thread(target=read, daemon=True).start()
    while True:
        try:
            event, error = events.get(timeout=seconds)
        except queue.Empty:
            raise TimeoutError(f"nothing received for {seconds}s") from None
        if error:
            raise error
        if event is None:
            return
        yield event


def _done(answer: str, answer_id: str | None) -> dict:
    return {"type": "done", "answer": answer, "id": answer_id}


def with_citations(answer: str) -> str:
    """Make sure articles the model links to are also cited on plain "Article URL:" lines."""
    answer = re.sub(r"\[Article URL:[^\]]*\]\((\S+?)\)", r"Article URL: \1", answer)
    links = list(dict.fromkeys(ARTICLE_LINK.findall(answer)))[:3]
    if "Article URL:" in answer or not links:
        return answer
    return answer.rstrip() + "\n\n" + "\n".join(f"Article URL: {link}" for link in links)
