"""Answer questions from the knowledge base with the OptiBot system prompt."""
import logging
import os
import re
from pathlib import Path

from kb.cache import AnswerCache
from kb.store import KnowledgeBase, make_client

log = logging.getLogger(__name__)

SYSTEM_PROMPT = Path(__file__).parent.parent / "system_prompt.txt"
# (model, thinking level, timeout in seconds). The second one steps in when the first is
# overloaded, which is quicker than waiting for retries.
MODELS = [("gemini-3.1-flash-lite", "low", 20), ("gemini-3.5-flash-lite", "high", 40)]

GREETING = re.compile(r"(hi|hello|hey|hi there|hello there|good (morning|afternoon|evening))( optibot)?[\s!.,]*", re.I)
GREETING_REPLY = "Hello! I'm OptiBot, the OptiSigns support bot. What do you need help with?"
ARTICLE_LINK = re.compile(r"https://support\.optisigns\.com/hc/en-us/articles/[\w%-]+")


class Assistant:
    def __init__(self):
        self.client = make_client(os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY"), attempts=1)
        self.store = KnowledgeBase(self.client, os.getenv("VECTOR_STORE_NAME") or "support-kb",
                                   os.getenv("VECTOR_STORE_ID"))
        version = f"{self.store.store_id}{MODELS}{SYSTEM_PROMPT.read_text(encoding='utf-8')}"
        self.cache = AnswerCache(os.getenv("REDIS_URL"), version)

    def ask(self, question: str, previous_id: str | None = None) -> tuple[str, str | None]:
        """Return the answer and an id that lets the next question continue the chat."""
        if GREETING.fullmatch(question.strip()):
            return GREETING_REPLY, previous_id  # No search needed, so answer at once.
        # A follow-up depends on the chat before it, so only opening questions are cached.
        cached = None if previous_id else self.cache.get(question)
        if cached:
            return cached
        for model, thinking, timeout in MODELS:
            try:
                answer, answer_id = self._generate(question, previous_id, model, thinking, timeout)
                if not previous_id:
                    self.cache.set(question, answer, answer_id)
                return answer, answer_id
            except Exception as error:
                log.warning("%s failed: %s", model, error)
        raise RuntimeError("no model could answer")

    def _generate(self, question, previous_id, model, thinking, timeout) -> tuple[str, str]:
        extra = {"previous_interaction_id": previous_id} if previous_id else {}
        interaction = self.client.interactions.create(
            model=model,
            generation_config={"thinking_level": thinking},
            system_instruction=SYSTEM_PROMPT.read_text(encoding="utf-8"),
            input=question,
            tools=[{"type": "file_search", "file_search_store_names": [self.store.store_id]}],
            timeout=timeout,
            **extra,
        )
        if not interaction.output_text:
            raise RuntimeError("empty answer")
        return with_citations(interaction.output_text), interaction.id


def with_citations(answer: str) -> str:
    """Make sure articles the model links to are also cited on plain "Article URL:" lines."""
    answer = re.sub(r"\[Article URL:[^\]]*\]\((\S+?)\)", r"Article URL: \1", answer)
    links = list(dict.fromkeys(ARTICLE_LINK.findall(answer)))[:3]
    if "Article URL:" in answer or not links:
        return answer
    return answer.rstrip() + "\n\n" + "\n".join(f"Article URL: {link}" for link in links)
