# Support KB sync

Scrapes a public help center (399 articles), converts it to clean Markdown, and keeps an OpenAI vector store in sync once a day. An assistant answers from that store with cited URLs.

## Setup

Needs Docker and an OpenAI API key.

```
cp .env.sample .env        # then set API_KEY
docker build -t main.py .
```

## Run locally

```
docker run --rm --env-file .env main.py                       # full job, runs once, exits 0
docker run --rm --env-file .env main.py python ask.py "How do I add a YouTube video?"
docker run --rm main.py sh -c "pip install -q pytest && python -m pytest -q"
```

To keep the Markdown, add `-v "$PWD/articles:/app/articles"`. Without Docker: `pip install -r requirements.txt`, set `API_KEY`, then `python main.py` (`--scrape-only` skips the upload).

## How it works

- **Scrape** (`kb/scraper.py`): Zendesk API, all pages. A partial scrape aborts the run.
- **Clean** (`kb/markdown.py`): keeps headings, code, tables and links. NOTE/TIP tables become quotes, embeds become links, in-page links point at Markdown headings.
- **Delta** (`kb/store.py`): each stored file carries its article id and SHA-256 as attributes, so the job needs no database. New hash: upload, then delete the old version. Same hash: skip. Article gone from the site: remove.
- **Chunking**: 800 tokens with 200 overlap. Most sections fit in one chunk, and the overlap keeps steps that cross a boundary together. The article URL is repeated under every H2 before upload, so a chunk from the middle of an article can still be cited.
- **Chunk count** in the log is computed locally from those settings, because the API does not report it.

## Daily job

GitHub Actions runs the container every day at 01:17 UTC ([workflow](.github/workflows/daily.yml)). It needs one repository secret, `API_KEY`.

**Logs:** [all daily runs](../../actions/workflows/daily.yml). Each run shows added / updated / skipped in its summary and attaches the log, `last_run.json` and the scraped Markdown.

## Sample answer

![Assistant answering "How do I add a YouTube video?" with cited URLs](docs/screenshot.png)
