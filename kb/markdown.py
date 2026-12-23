"""Turn messy Zendesk article HTML into clean Markdown."""
import re

from bs4 import BeautifulSoup, NavigableString, Tag
from markdownify import MarkdownConverter

from kb.scraper import Article

HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")


class _Converter(MarkdownConverter):
    class Options(MarkdownConverter.DefaultOptions):
        heading_style = "ATX"
        bullets = "-"
        table_infer_header = True
        escape_underscores = False
        escape_asterisks = False


def article_to_markdown(article: Article) -> str:
    body = html_to_markdown(article.html)
    return f"# {article.title}\n\nArticle URL: {article.url}\n\n{body}\n"


def html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(INVISIBLE.sub("", html).replace("\xa0", " "), "html.parser")
    for tag in soup(["script", "style", "svg", "hr"]):
        tag.decompose()
    _embeds_to_links(soup)
    _clean_code_blocks(soup)
    _merge_bold(soup)
    _clean_headings(soup)
    _retarget_anchors(soup)
    _simplify_tables(soup)

    text = _Converter().convert_soup(soup)
    return _tidy(text)


def _embeds_to_links(soup: BeautifulSoup) -> None:
    for tag in soup(["iframe", "video"]):
        source = tag.find("source")
        src = tag.get("src") or (source.get("src") if source else None)
        if not src:
            tag.decompose()
            continue
        link = soup.new_tag("a", href=f"https:{src}" if src.startswith("//") else src)
        link.string = "Embedded video" if re.search("youtu|wistia|video", src) else "Embedded content"
        paragraph = soup.new_tag("p")
        paragraph.append(link)
        tag.replace_with(paragraph)


def _clean_code_blocks(soup: BeautifulSoup) -> None:
    for pre in soup("pre"):
        for br in pre("br"):
            br.replace_with("\n")
        code = pre.get_text().strip("\n")
        pre.clear()
        pre.string = code


def _merge_bold(soup: BeautifulSoup) -> None:
    """Join nested or touching bold runs, which would otherwise print as P****review."""
    for bold in soup(["strong", "b"]):
        if bold.find_parent(["strong", "b"]):
            bold.unwrap()
    for span in soup("span"):
        span.unwrap()
    for bold in soup(["strong", "b"]):
        previous = bold.previous_sibling
        while isinstance(previous, NavigableString) and not previous:
            previous = previous.previous_sibling
        if isinstance(previous, Tag) and previous.name in ("strong", "b"):
            for child in reversed(list(previous.contents)):
                bold.insert(0, child.extract())
            previous.decompose()


def _clean_headings(soup: BeautifulSoup) -> None:
    for heading in soup(HEADINGS):
        for bold in heading(["strong", "b"]):
            bold.unwrap()
        if heading.name == "h1":  # The article title is the only H1.
            heading.name = "h2"
        if not heading.get_text(strip=True):
            # Keep images and anchors that editors wrapped in an empty heading.
            heading.name = "p"


def _retarget_anchors(soup: BeautifulSoup) -> None:
    """Point in-page links (#WhatYoullNeed) at the Markdown heading they lead to.

    Zendesk marks targets with an empty <a name>, which Markdown cannot express."""
    slugs: dict[int, str] = {}
    seen: dict[str, int] = {}
    for heading in soup(HEADINGS):
        slug = re.sub(r"[^\w\- ]", "", heading.get_text().strip().lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        slugs[id(heading)] = f"{slug}-{count}" if count else slug

    targets: dict[str, str] = {}
    for tag in soup.find_all(lambda t: t.get("id") or (t.name == "a" and t.get("name"))):
        heading = tag if tag.name in HEADINGS else tag.find_parent(HEADINGS) or tag.find_next(HEADINGS)
        if heading:
            for name in (tag.get("id"), tag.get("name")):
                if name:
                    targets[name] = slugs[id(heading)]

    for link in soup("a", href=re.compile("^#")):
        link["href"] = "#" + targets.get(link["href"][1:], link["href"][1:])


def _simplify_tables(soup: BeautifulSoup) -> None:
    # Innermost first, so nested tables are flattened before their parents.
    for table in reversed(soup("table")):
        rows = [row(["td", "th"], recursive=False) for row in table("tr")]
        rows = [cells for cells in rows if cells]
        if not rows:
            table.decompose()
        elif max(len(cells) for cells in rows) == 1:
            _table_to_quote(soup, table, [cells[0] for cells in rows])
        else:
            for cells in rows:
                for cell in cells:
                    _flatten_cell(cell)


def _table_to_quote(soup: BeautifulSoup, table: Tag, cells: list[Tag]) -> None:
    """One-column tables are NOTE / TIP callout boxes, not data."""
    quote = soup.new_tag("blockquote")
    for cell in cells:
        block = soup.new_tag("div")
        for child in list(cell.contents):
            block.append(child.extract())
        quote.append(block)
    table.replace_with(quote)


def _flatten_cell(cell: Tag) -> None:
    """Markdown cells are single-line: turn blocks and list items into <br> breaks."""
    for pre in cell("pre"):
        pre.name = "code"
    for heading in cell(HEADINGS):
        heading.name = "strong"
        heading.insert_after("\n[[BR]]")
    for item in cell("li"):
        item.insert(0, "[[BR]]• ")
        item.unwrap()
    for block in cell(["ul", "ol"]):
        block.unwrap()
    for block in cell(["p", "div", "blockquote"]):
        block.append("[[BR]]")
        block.unwrap()
    for br in cell("br"):
        br.replace_with("[[BR]]")


def _tidy(text: str) -> str:
    text = re.sub(r"(\s*\[\[BR\]\]\s*)+(?=\|)", " ", text)
    text = re.sub(r"(?<=\|)(\s*\[\[BR\]\]\s*)+", " ", text)
    text = re.sub(r"(\s*\[\[BR\]\]\s*)+", "<br>", text)
    lines, in_code = [], False
    for line in text.split("\n"):
        if line.lstrip("> ").startswith("```"):
            in_code = not in_code
        lines.append(line if in_code else line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
