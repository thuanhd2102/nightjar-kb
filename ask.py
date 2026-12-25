"""Ask the assistant from the terminal: python ask.py "How do I add a YouTube video?" """
import sys

from kb.assistant import Assistant

question = " ".join(sys.argv[1:]) or "How do I add a YouTube video?"
answer, _ = Assistant().ask(question)
print(f"Q: {question}\n\n{answer}")
