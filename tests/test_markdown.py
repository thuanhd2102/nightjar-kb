from kb.markdown import article_to_markdown, html_to_markdown
from kb.scraper import Article


def test_article_starts_with_title_and_url():
    text = article_to_markdown(Article(1, "Title", "https://x/1", "<p>Body</p>"))
    assert text == "# Title\n\nArticle URL: https://x/1\n\nBody\n"


def test_code_block_keeps_lines_and_indentation():
    html = '<pre class="wysiwyg-code-block"><code>{\n  "a": <span>1</span><br>}</code></pre>'
    assert html_to_markdown(html) == '```\n{\n  "a": 1\n}\n```'


def test_in_page_link_points_to_heading():
    html = '<a href="#Need">Go</a><p><a name="Need"></a></p><h2>What You\'ll <b>Need</b></h2>'
    assert html_to_markdown(html) == "[Go](#what-youll-need)\n\n## What You'll Need"


def test_split_bold_is_joined():
    html = "<p><strong>P</strong><span><strong>re<b>vi</b></strong></span><strong>ew</strong> it</p>"
    assert html_to_markdown(html) == "**Preview** it"


def test_relative_link_is_preserved():
    assert html_to_markdown('<a href="/hc/en-us/articles/1">A</a>') == "[A](/hc/en-us/articles/1)"


def test_callout_table_becomes_quote():
    html = "<table><tr><td><p><strong>NOTE</strong></p></td></tr><tr><td>Careful.</td></tr></table>"
    assert html_to_markdown(html) == "> **NOTE**\n>\n> Careful."


def test_data_table_with_list_stays_on_one_line():
    html = "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td><ul><li>x</li><li>y</li></ul></td></tr></table>"
    assert html_to_markdown(html) == "| A | B |\n| --- | --- |\n| 1 | • x<br>• y |"


def test_embed_becomes_link_and_noise_is_removed():
    html = '<script>x()</script><hr><h2></h2><iframe src="//www.youtube.com/embed/a"></iframe>'
    assert html_to_markdown(html) == "[Embedded video](https://www.youtube.com/embed/a)"
