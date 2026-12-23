"""Keep an OpenAI vector store in sync with the scraped articles.

The vector store itself is the only state: each file carries its article id and content
hash as attributes, so the job needs no database or disk between daily runs."""
import hashlib
import logging
import math
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import tiktoken
from openai import OpenAI

log = logging.getLogger(__name__)

CHUNK_TOKENS = 800
OVERLAP_TOKENS = 200
WORKERS = 8


@dataclass(frozen=True)
class Document:
    article_id: str
    slug: str
    url: str
    text: str

    @property
    def digest(self) -> str:
        # Chunk settings are part of the hash, so changing them re-embeds everything.
        payload = f"{CHUNK_TOKENS}/{OVERLAP_TOKENS}\n{self.text}"
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class StoredFile:
    file_id: str
    article_id: str | None
    digest: str | None
    completed: bool
    created_at: int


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
    """Chunks the static strategy yields; the API does not report the number itself."""
    tokens = len(tiktoken.get_encoding("cl100k_base").encode(text, disallowed_special=()))
    return 1 + max(0, math.ceil((tokens - CHUNK_TOKENS) / (CHUNK_TOKENS - OVERLAP_TOKENS)))


class KnowledgeBase:
    def __init__(self, client: OpenAI, name: str, store_id: str | None = None):
        self.client = client
        self.store_id = store_id or self._find_or_create(name)

    def _find_or_create(self, name: str) -> str:
        for store in self.client.vector_stores.list(limit=100):
            if store.name == name:
                return store.id
        store = self.client.vector_stores.create(name=name)
        log.info("Created vector store %s", store.id)
        return store.id

    def stored_files(self) -> list[StoredFile]:
        files = []
        for f in self.client.vector_stores.files.list(self.store_id, limit=100):
            attributes = f.attributes or {}
            files.append(StoredFile(f.id, attributes.get("article_id"), attributes.get("sha256"),
                                    f.status == "completed", f.created_at))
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
        file = self.client.files.create(
            file=(f"{doc.slug}.md", doc.text.encode(), "text/markdown"), purpose="assistants")
        result = self.client.vector_stores.files.create_and_poll(
            vector_store_id=self.store_id,
            file_id=file.id,
            attributes={"article_id": doc.article_id, "sha256": doc.digest, "url": doc.url[:512]},
            chunking_strategy={"type": "static", "static": {
                "max_chunk_size_tokens": CHUNK_TOKENS, "chunk_overlap_tokens": OVERLAP_TOKENS}},
        )
        if result.status != "completed":
            raise RuntimeError(f"indexing {doc.slug} ended as {result.status}: {result.last_error}")

    def _delete(self, file_id: str) -> None:
        self.client.vector_stores.files.delete(file_id, vector_store_id=self.store_id)
        self.client.files.delete(file_id)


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
