"""Fetch every published article from the Zendesk Help Center API."""
import re
from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ARTICLES_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"


@dataclass(frozen=True)
class Article:
    id: int
    title: str
    url: str
    html: str


def _session() -> requests.Session:
    retry = Retry(total=5, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504))
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def fetch_articles(session: requests.Session | None = None) -> list[Article]:
    """Follow pagination to the end. Any HTTP error raises: a partial list must never
    reach the sync step, where missing articles are treated as deleted."""
    session = session or _session()
    # Sorting by creation date keeps pages stable if an article is edited mid-scrape.
    url = f"{ARTICLES_URL}?per_page=100&sort_by=created_at&sort_order=asc"
    found: dict[int, Article] = {}
    while url:
        response = session.get(url, timeout=30)
        response.raise_for_status()
        page = response.json()
        for raw in page["articles"]:
            if raw["draft"] or not raw["body"]:
                continue
            found[raw["id"]] = Article(raw["id"], raw["title"].strip(), raw["html_url"], raw["body"])
        url = page["next_page"]
    return list(found.values())


def assign_slugs(articles: list[Article]) -> dict[int, str]:
    """Map article id -> file slug, adding the id only when two titles collide."""
    slugs: dict[int, str] = {}
    used: set[str] = set()
    for article in articles:
        slug = re.sub(r"[^a-z0-9]+", "-", article.title.lower().replace("'", "")).strip("-")
        slug = slug[:100].rstrip("-") or str(article.id)
        if slug in used:
            slug = f"{slug}-{article.id}"
        used.add(slug)
        slugs[article.id] = slug
    return slugs
