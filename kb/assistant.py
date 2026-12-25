"""Answer questions from the knowledge base with the OptiBot system prompt."""
import os
from pathlib import Path

from kb.store import KnowledgeBase, make_client

SYSTEM_PROMPT = Path(__file__).parent.parent / "system_prompt.txt"
# Fast, but only follows the "Article URL:" citation rule reliably at high thinking.
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class Assistant:
    def __init__(self):
        self.client = make_client(os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY"))
        self.store = KnowledgeBase(self.client, os.getenv("VECTOR_STORE_NAME") or "support-kb",
                                   os.getenv("VECTOR_STORE_ID"))

    def ask(self, question: str, previous_id: str | None = None) -> tuple[str, str]:
        """Return the answer and an id that lets the next question continue the chat."""
        extra = {"previous_interaction_id": previous_id} if previous_id else {}
        interaction = self.client.interactions.create(
            model=os.getenv("GEMINI_MODEL") or DEFAULT_MODEL,
            generation_config={"thinking_level": "high"},
            system_instruction=SYSTEM_PROMPT.read_text(encoding="utf-8"),
            input=question,
            tools=[{"type": "file_search", "file_search_store_names": [self.store.store_id]}],
            **extra,
        )
        if not interaction.output_text:
            raise RuntimeError("the model returned no answer")
        return interaction.output_text, interaction.id
