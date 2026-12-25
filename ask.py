"""Ask the assistant from the terminal: python ask.py "How do I add a YouTube video?" """
import os
import sys
from pathlib import Path

from kb.store import KnowledgeBase, make_client

question = " ".join(sys.argv[1:]) or "How do I add a YouTube video?"
client = make_client(os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY"))
store = KnowledgeBase(client, os.getenv("VECTOR_STORE_NAME") or "support-kb", os.getenv("VECTOR_STORE_ID"))
interaction = client.interactions.create(
    model=os.getenv("GEMINI_MODEL") or "gemini-helium",
    system_instruction=Path("system_prompt.txt").read_text(encoding="utf-8"),
    input=question,
    tools=[{"type": "file_search", "file_search_store_names": [store.store_id]}],
)
print(f"Q: {question}\n\n{interaction.output_text}")
