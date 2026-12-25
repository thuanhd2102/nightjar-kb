from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from google.genai import types

from kb.store import Document, KnowledgeBase, StoredFile, count_chunks, plan_sync, with_section_urls


def doc(id, text="text"):
    return Document(id, f"slug-{id}", f"https://x/{id}", text)


def stored(file_id, document, completed=True, day=1):
    return StoredFile(file_id, document.article_id, document.digest, completed, datetime(2026, 1, day))


def ids(documents):
    return [d.article_id for d in documents]


def test_plan_splits_added_updated_skipped_removed():
    files = [stored("f2", doc("2", "old")), stored("f3", doc("3")), stored("f4", doc("4")),
             StoredFile("manual", None, None, True, datetime(2026, 1, 1))]
    plan = plan_sync([doc("1"), doc("2"), doc("3")], files)
    assert (ids(plan.added), ids(plan.updated), ids(plan.skipped)) == (["1"], ["2"], ["3"])
    assert plan.removed == ["4"]
    assert plan.stale == {"2": ["f2"], "4": ["f4"]}


def test_failed_and_duplicate_files_are_repaired():
    files = [stored("bad", doc("1"), completed=False), stored("a", doc("2")), stored("b", doc("2"), day=2)]
    plan = plan_sync([doc("1"), doc("2")], files)
    assert ids(plan.added) == ["1"] and ids(plan.skipped) == ["2"]
    assert plan.stale == {"1": ["bad"], "2": ["a"]}


def fake_client(documents, error=None):
    client = MagicMock()
    client.file_search_stores.documents.list.return_value = documents
    client.file_search_stores.upload_to_file_search_store.return_value = NS(done=True, error=error)
    return client


def remote(file_id, document):
    metadata = [types.CustomMetadata(key="article_id", string_value=document.article_id),
                types.CustomMetadata(key="sha256", string_value=document.digest)]
    return types.Document(name=file_id, custom_metadata=metadata, state="STATE_ACTIVE",
                          create_time=datetime(2026, 1, 1))


def test_second_run_uploads_nothing():
    client = fake_client([remote("f1", doc("1"))])
    counts = KnowledgeBase(client, "kb", "vs").sync([doc("1")])
    assert (counts["added"], counts["updated"], counts["skipped"]) == (0, 0, 1)
    client.file_search_stores.upload_to_file_search_store.assert_not_called()
    client.file_search_stores.documents.delete.assert_not_called()


def test_update_replaces_old_file():
    client = fake_client([remote("f1", doc("1", "old"))])
    counts = KnowledgeBase(client, "kb", "vs").sync([doc("1")])
    assert counts["updated"] == 1 and counts["files_embedded"] == 1
    client.file_search_stores.documents.delete.assert_called_once_with(name="f1", config={"force": True})


def test_old_file_survives_a_failed_update():
    client = fake_client([remote("f1", doc("1", "old"))], error={"message": "boom"})
    counts = KnowledgeBase(client, "kb", "vs").sync([doc("1")])
    assert counts["failed"] == 1 and counts["updated"] == 0
    client.file_search_stores.documents.delete.assert_not_called()


def test_url_is_repeated_per_section_but_not_in_code():
    text = "# T\n\n## A\n\n```\n## not a heading\n```\n\n## B"
    assert with_section_urls(text, "u").count("Article URL: u") == 2


def test_chunk_count():
    assert count_chunks("hi") == 1
    assert count_chunks(" hello" * 401) == 2
    assert count_chunks(" hello" * 721) == 3
