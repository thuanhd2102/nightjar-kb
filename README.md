# Support KB sync

Scrapes a public help center (399 articles), converts it to clean Markdown, and keeps a Gemini File Search store in sync once a day. An assistant answers from that store with cited URLs.

## Setup

Needs Docker and a free Gemini API key from [AI Studio](https://aistudio.google.com/apikey).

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

**Chat page:** live at https://nightjar-kb.onrender.com (the first visit can take a minute to wake up). Locally: `docker run --rm -p 127.0.0.1:8000:8000 -e HOST=0.0.0.0 --env-file .env main.py python chat.py`, then open http://localhost:8000. Questions are limited to 5 per minute per visitor and 200 per day, and Gemini calls to 12 per minute per model.

## How it works

- **Scrape** (`kb/scraper.py`): Zendesk API, all pages. A partial scrape aborts the run.
- **Clean** (`kb/markdown.py`): keeps headings, code, tables and links. NOTE/TIP tables become quotes, embeds become links, in-page links point at Markdown headings.
- **Delta** (`kb/store.py`): each stored document carries its article id and SHA-256 as metadata, so the job needs no database. New hash: upload, then delete the old version. Same hash: skip. Article gone from the site: remove.
- **Chunking**: 400 words with 80 overlap (Gemini counts words and allows at most 512). Most sections fit in one chunk, and the overlap keeps steps that cross a boundary together. The article URL is repeated under every H2 before upload, so a chunk from the middle of an article can still be cited.
- **Answers** (`kb/assistant.py`): the required system prompt, unchanged, with Gemini 3.5 Flash-Lite and File Search. Gemini 3.1 Flash-Lite takes over when it is overloaded or silent. The chat page streams the answer as it is written. After each answer it suggests a next question, which Tab fills in. Repeated opening questions come from Redis for 12 hours (optional, `REDIS_URL`).
- **Chunk count** in the log is computed from those settings, because the API does not report it.

## Daily job

GitHub Actions runs the container every day at 01:17 UTC ([workflow](.github/workflows/daily.yml)). It needs one repository secret, `API_KEY`.

**Logs:** [all daily runs](../../actions/workflows/daily.yml). Each run shows added / updated / skipped in its summary and attaches the log, `last_run.json` and the scraped Markdown.

## Development

Work on `dev`. Merging `dev` into `main` runs the tests, then GitHub Actions asks Render to deploy the chat page (`.github/workflows/tests.yml`).

## Sample answer

The chat page, answering from the uploaded articles:

![Assistant answering "How do I add a YouTube video?" with cited URLs](docs/screenshot.png)
