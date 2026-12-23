"""Daily job: scrape the help center, convert to Markdown, upload only what changed."""
import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from openai import OpenAI

from kb.markdown import article_to_markdown
from kb.scraper import assign_slugs, fetch_articles
from kb.store import Document, KnowledgeBase, with_section_urls

ARTICLES_DIR = Path("articles")
RUNS_DIR = Path("runs")
MIN_ARTICLES = 30  # Fewer means the scrape broke; stop before deleting good files.

log = logging.getLogger("main")


def scrape() -> list[Document]:
    articles = fetch_articles()
    if len(articles) < MIN_ARTICLES:
        raise RuntimeError(f"only {len(articles)} articles scraped, expected at least {MIN_ARTICLES}")
    slugs = assign_slugs(articles)

    ARTICLES_DIR.mkdir(exist_ok=True)
    for old in ARTICLES_DIR.glob("*.md"):
        old.unlink()

    documents = []
    for article in articles:
        markdown = article_to_markdown(article)
        slug = slugs[article.id]
        (ARTICLES_DIR / f"{slug}.md").write_text(markdown, encoding="utf-8", newline="\n")
        documents.append(Document(str(article.id), slug, article.url, with_section_urls(markdown, article.url)))
    log.info("Scraped %d articles into %s/", len(documents), ARTICLES_DIR)
    return documents


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scrape-only", action="store_true", help="write Markdown, skip the upload")
    args = parser.parse_args()
    # Libraries log every HTTP request at INFO, which would bury the counts.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    for name in ("main", "kb"):
        logging.getLogger(name).setLevel(logging.INFO)

    api_key = os.getenv("API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key and not args.scrape_only:
        log.error("API_KEY is not set (see .env.sample)")
        return 2

    documents = scrape()
    if args.scrape_only:
        return 0

    store = KnowledgeBase(OpenAI(api_key=api_key, max_retries=8),
                          name=os.getenv("VECTOR_STORE_NAME") or "support-kb",
                          store_id=os.getenv("VECTOR_STORE_ID"))
    counts = store.sync(documents)
    log.info("Embedded %d files, %d chunks", counts["files_embedded"], counts["chunks_embedded"])
    log.info("Done: added=%(added)d updated=%(updated)d skipped=%(skipped)d "
             "removed=%(removed)d failed=%(failed)d", counts)

    RUNS_DIR.mkdir(exist_ok=True)
    report = {"finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "vector_store_id": store.store_id, "scraped": len(documents), **counts}
    (RUNS_DIR / "last_run.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
