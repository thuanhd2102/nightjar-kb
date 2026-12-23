from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from kb.store import Document, KnowledgeBase, StoredFile, count_chunks, plan_sync, with_section_urls


def doc(id, text="text"):
    return Document(id, f"slug-{id}", f"https://x/{id}", text)


def stored(file_id, document, completed=True, created_at=1):
    return StoredFile(file_id, document.article_id, document.digest, completed, created_at)


def ids(documents):
    return [d.article_id for d in documents]


def test_plan_splits_added_updated_skipped_removed():
    files = [stored("f2", doc("2", "old")), stored("f3", doc("3")), stored("f4", doc("4")),
             StoredFile("manual", None, None, True, 1)]
    plan = plan_sync([doc("1"), doc("2"), doc("3")], files)
    assert (ids(plan.added), ids(plan.updated), ids(plan.skipped)) == (["1"], ["2"], ["3"])
    assert plan.removed == ["4"]
    assert plan.stale == {"2": ["f2"], "4": ["f4"]}


def test_failed_and_duplicate_files_are_repaired():
    files = [stored("bad", doc("1"), completed=False), stored("a", doc("2")), stored("b", doc("2"), created_at=2)]
    plan = plan_sync([doc("1"), doc("2")], files)
    assert ids(plan.added) == ["1"] and ids(plan.skipped) == ["2"]
    assert plan.stale == {"1": ["bad"], "2": ["a"]}


def fake_client(files, status="completed"):
    client = MagicMock()
    client.vector_stores.files.list.return_value = files
    client.vector_stores.files.create_and_poll.return_value = NS(status=status, last_error=None)
    return client


def remote(file_id, document):
    return NS(id=file_id, attributes={"article_id": document.article_id, "sha256": document.digest},
              status="completed", created_at=1)


def test_second_run_uploads_nothing():
    client = fake_client([remote("f1", doc("1"))])
    counts = KnowledgeBase(client, "kb", "vs").sync([doc("1")])
    assert (counts["added"], counts["updated"], counts["skipped"]) == (0, 0, 1)
    client.files.create.assert_not_called()
    client.files.delete.assert_not_called()


def test_update_replaces_old_file():
    client = fake_client([remote("f1", doc("1", "old"))])
    counts = KnowledgeBase(client, "kb", "vs").sync([doc("1")])
    assert counts["updated"] == 1 and counts["files_embedded"] == 1
    client.files.delete.assert_called_once_with("f1")


def test_old_file_survives_a_failed_update():
    client = fake_client([remote("f1", doc("1", "old"))], status="failed")
    counts = KnowledgeBase(client, "kb", "vs").sync([doc("1")])
    assert counts["failed"] == 1 and counts["updated"] == 0
    client.files.delete.assert_not_called()


def test_url_is_repeated_per_section_but_not_in_code():
    text = "# T\n\n## A\n\n```\n## not a heading\n```\n\n## B"
    assert with_section_urls(text, "u").count("Article URL: u") == 2


def test_chunk_count():
    assert count_chunks("hi") == 1
    assert count_chunks(" hello" * 801) == 2
    assert count_chunks(" hello" * 1401) == 3
