"""Ask the assistant from the terminal: python ask.py "How do I add a YouTube video?" """
import os
import sys
from pathlib import Path

from openai import OpenAI

from kb.store import KnowledgeBase

client = OpenAI(api_key=os.getenv("API_KEY") or os.getenv("OPENAI_API_KEY"))
store = KnowledgeBase(client, os.getenv("VECTOR_STORE_NAME") or "support-kb", os.getenv("VECTOR_STORE_ID"))
response = client.responses.create(
    model=os.getenv("OPENAI_MODEL") or "gpt-6.3-astra",
    instructions=Path("system_prompt.txt").read_text(encoding="utf-8"),
    input=" ".join(sys.argv[1:]) or "How do I add a YouTube video?",
    tools=[{"type": "file_search", "vector_store_ids": [store.store_id]}],
)
print(response.output_text)
