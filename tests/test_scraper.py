from kb.scraper import Article, assign_slugs, fetch_articles


class FakeSession:
    def __init__(self, pages):
        self.pages = iter(pages)

    def get(self, url, timeout):
        self.page = next(self.pages)
        return self

    def raise_for_status(self):
        pass

    def json(self):
        return self.page


def raw(id, **extra):
    return {"id": id, "title": f"T{id}", "html_url": f"u{id}", "body": "b", "draft": False} | extra


def test_follows_pages_and_skips_drafts_and_duplicates():
    pages = [{"articles": [raw(1), raw(2, draft=True)], "next_page": "p2"},
             {"articles": [raw(1), raw(3)], "next_page": None}]
    assert [a.id for a in fetch_articles(FakeSession(pages))] == [1, 3]


def test_slugs_are_clean_and_unique():
    articles = [Article(1, "What's New?", "", ""), Article(2, "Whats new", "", ""), Article(3, "日本", "", "")]
    assert assign_slugs(articles) == {1: "whats-new", 2: "whats-new-2", 3: "3"}
