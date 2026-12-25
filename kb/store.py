"""Keep a Gemini File Search store in sync with the scraped articles.

The store itself is the only state: each document carries its article id and content hash
as metadata, so the job needs no database or disk between daily runs."""
import hashlib
import io
import logging
import math
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from google import genai
from google.genai import types

log = logging.getLogger(__name__)

EMBEDDING_MODEL = "models/gemini-embedding-2"
CHUNK_WORDS = 400  # Gemini allows at most 512.
OVERLAP_WORDS = 80
WORKERS = 8
POLL_SECONDS = 2
INDEX_TIMEOUT = 600


@dataclass(frozen=True)
class Document:
    article_id: str
    slug: str
    url: str
    text: str

    @property
    def digest(self) -> str:
        # Chunk settings are part of the hash, so changing them re-embeds everything.
        payload = f"{EMBEDDING_MODEL}/{CHUNK_WORDS}/{OVERLAP_WORDS}\n{self.text}"
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class StoredFile:
    file_id: str
    article_id: str | None
    digest: str | None
    completed: bool
    created_at: datetime


@dataclass
class Plan:
    added: list[Document] = field(default_factory=list)
    updated: list[Document] = field(default_factory=list)
    skipped: list[Document] = field(default_factory=list)
    stale: dict[str, list[str]] = field(default_factory=dict)  # article id -> old file ids
    removed: list[str] = field(default_factory=list)  # article ids gone from the site


def with_section_urls(markdown: str, url: str) -> str:
    """Repeat the article URL under every H2 so each chunk can be cited on its own."""
    parts = re.split(r"(^```.*?^```)", markdown, flags=re.M | re.S)
    for i in range(0, len(parts), 2):  # Odd parts are code blocks.
        parts[i] = re.sub(r"^(## .+)$", lambda m: f"{m[1]}\n\nArticle URL: {url}", parts[i], flags=re.M)
    return "".join(parts)


def plan_sync(documents: list[Document], stored: list[StoredFile]) -> Plan:
    plan = Plan()
    by_article: dict[str, list[StoredFile]] = {}
    for file in stored:
        if file.article_id:  # Files this job did not upload are left alone.
            by_article.setdefault(file.article_id, []).append(file)

    for doc in documents:
        files = by_article.pop(doc.article_id, [])
        good = [f for f in files if f.completed]
        current = max((f for f in good if f.digest == doc.digest), key=lambda f: f.created_at, default=None)
        if current:
            plan.skipped.append(doc)
        elif good:
            plan.updated.append(doc)
        else:
            plan.added.append(doc)
        old = [f.file_id for f in files if f is not current]
        if old:
            plan.stale[doc.article_id] = old

    for article_id, files in by_article.items():
        plan.removed.append(article_id)
        plan.stale[article_id] = [f.file_id for f in files]
    return plan


def count_chunks(text: str) -> int:
    """Chunks the store creates. Gemini counts whitespace-separated words as tokens."""
    return 1 + max(0, math.ceil((len(text.split()) - CHUNK_WORDS) / (CHUNK_WORDS - OVERLAP_WORDS)))


def make_client(api_key: str, attempts: int = 7) -> genai.Client:
    # Seven attempts wait over a minute in total, long enough to outlast a per-minute quota.
    retry = types.HttpRetryOptions(attempts=attempts, initial_delay=2, max_delay=60)
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(retry_options=retry))


class KnowledgeBase:
    def __init__(self, client: genai.Client, name: str, store_id: str | None = None):
        self.client = client
        self.store_id = store_id or self._find_or_create(name)

    def _find_or_create(self, name: str) -> str:
        for store in self.client.file_search_stores.list(config={"page_size": 20}):
            if store.display_name == name:
                return store.name
        store = self.client.file_search_stores.create(
            config={"display_name": name, "embedding_model": EMBEDDING_MODEL})
        log.info("Created %s", store.name)
        return store.name

    def stored_files(self) -> list[StoredFile]:
        files = []
        for d in self.client.file_search_stores.documents.list(parent=self.store_id, config={"page_size": 20}):
            metadata = {m.key: m.string_value for m in d.custom_metadata or []}
            files.append(StoredFile(d.name, metadata.get("article_id"), metadata.get("sha256"),
                                    d.state != types.DocumentState.STATE_FAILED, d.create_time))
        return files

    def sync(self, documents: list[Document]) -> dict[str, int]:
        plan = plan_sync(documents, self.stored_files())
        pending = plan.added + plan.updated
        log.info("Delta: %d to add, %d to update, %d unchanged",
                 len(plan.added), len(plan.updated), len(plan.skipped))

        uploaded = _run_all(self._upload, pending)
        failed = {doc.article_id for doc, ok in zip(pending, uploaded) if not ok}

        # Old versions go only after their replacement is searchable.
        old_ids = [i for article, ids in plan.stale.items() if article not in failed for i in ids]
        deleted = _run_all(self._delete, old_ids)

        done = [doc for doc in pending if doc.article_id not in failed]
        return {
            "added": sum(doc.article_id not in failed for doc in plan.added),
            "updated": sum(doc.article_id not in failed for doc in plan.updated),
            "skipped": len(plan.skipped),
            "removed": len(plan.removed),
            "failed": len(failed) + deleted.count(False),
            "files_embedded": len(done),
            "chunks_embedded": sum(count_chunks(doc.text) for doc in done),
        }

    def _upload(self, doc: Document) -> None:
        operation = self.client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=self.store_id,
            file=io.BytesIO(doc.text.encode()),
            config={
                "display_name": f"{doc.slug}.md",
                "mime_type": "text/markdown",
                "custom_metadata": [{"key": "article_id", "string_value": doc.article_id},
                                    {"key": "sha256", "string_value": doc.digest}],
                "chunking_config": {"white_space_config": {
                    "max_tokens_per_chunk": CHUNK_WORDS, "max_overlap_tokens": OVERLAP_WORDS}},
            },
        )
        deadline = time.monotonic() + INDEX_TIMEOUT
        while not operation.done:
            if time.monotonic() > deadline:
                raise TimeoutError(f"indexing {doc.slug} took over {INDEX_TIMEOUT}s")
            time.sleep(POLL_SECONDS)
            operation = self.client.operations.get(operation)
        if operation.error:
            raise RuntimeError(f"indexing {doc.slug} failed: {operation.error}")

    def _delete(self, name: str) -> None:
        self.client.file_search_stores.documents.delete(name=name, config={"force": True})


def _run_all(action: Callable, items: list) -> list[bool]:
    """Run action on every item in parallel; one failure must not stop the rest."""
    def attempt(item) -> bool:
        try:
            action(item)
            return True
        except Exception as error:
            log.error("%s failed: %s", action.__name__.strip("_"), error)
            return False

    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(attempt, items))
