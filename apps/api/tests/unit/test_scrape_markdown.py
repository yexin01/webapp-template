"""HTML to Markdown (SCR-04, SCR-02): what of a page is kept, how it is written down, and what bounds the work.

The page is text from outside: nothing in it may become HTML or a link of another kind in what is returned (SCR-07).
"""

from __future__ import annotations

import time
import tracemalloc

import pytest

from app.modules.scrape.adapters.markdown import read_html
from app.modules.scrape.domain import MAX_LINKS, MAX_MARKDOWN, Link
from tests.cpu_budget import within

URL = "https://site.test/docs/page"


def markdown(body: str, *, url: str = URL) -> str:
    return read_html(f"<html><body>{body}</body></html>", url).markdown


# ----------------------------------------------------------------------------------------------- which part of a page


FILLER = "A sentence of the article that says something about the subject at hand, at length. " * 3


def test_the_main_element_is_the_page_and_what_surrounds_it_is_not() -> None:
    body = (
        "<header><a href='/'>Home</a></header><nav><a href='/a'>Menu</a></nav>"
        "<main><h1>Title</h1><p>Body text.</p></main><footer>Imprint</footer>"
    )

    assert markdown(body) == "# Title\n\nBody text."


def test_role_main_counts_as_main() -> None:
    assert markdown("<div>Banner</div><div role='main'><p>Body.</p></div>") == "Body."


def test_one_article_is_the_page_when_there_is_no_main() -> None:
    assert markdown("<div>Teaser</div><article><p>Story.</p></article><div>More</div>") == "Story."


def test_the_densest_block_is_the_page_when_nothing_says_which_is_main() -> None:
    body = (
        "<div class='top'><a href='/x'>One</a> <a href='/y'>Two</a></div>"
        "<div class='wrap'><h1>Heading</h1>"
        f"<div class='content'><p>{FILLER}</p><p>{FILLER}</p></div></div>"
        "<div class='side'><p>Buy now.</p></div>"
    )

    found = markdown(body)

    assert found.startswith("# Heading\n\n")
    assert "Buy now" not in found
    assert "One" not in found
    assert found.count("A sentence of the article") == 6


def test_the_whole_body_is_the_page_when_no_block_holds_most_of_the_text() -> None:
    assert markdown("<div><p>First.</p></div><div><p>Second.</p></div>") == "First.\n\nSecond."


@pytest.mark.parametrize(
    "dropped",
    [
        "<script>var secret = 1</script>",
        "<style>.x { color: red }</style>",
        "<noscript>Turn JavaScript on.</noscript>",
        "<template><p>Later.</p></template>",
        "<nav>Menu</nav>",
        "<aside>Advert</aside>",
        "<div role='navigation'>Menu</div>",
        "<div role='banner'>Banner</div>",
        "<div role='contentinfo'>Imprint</div>",
        "<div role='search'>Search</div>",
        "<footer>Imprint</footer>",
        "<form><label>Name</label><input value='x'><button>Send</button></form>",
        "<select><option>One</option></select>",
        "<button>Click</button>",
        "<textarea>Typed</textarea>",
        "<svg><text>Drawing</text></svg>",
        "<iframe>Frame</iframe>",
        "<p hidden>Hidden.</p>",
        "<p aria-hidden='true'>Hidden.</p>",
        "<p style='display: none'>Hidden.</p>",
        "<p style='color:red; DISPLAY : NONE !important'>Hidden.</p>",
        "<p style='visibility:hidden'>Hidden.</p>",
        "<div style='display:none'><p>Deep <b>hidden</b>.</p></div>",
        "<!-- a comment -->",
    ],
)
def test_what_is_not_the_text_of_the_page_is_left_out(dropped: str) -> None:
    """SCR-04: no script, style, form, navigation or hidden text."""
    kept = "The one paragraph of this page."
    assert markdown(f"<p>{kept}</p>{dropped}") == kept


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ('<p style="display:none" style="">Secret.</p><p>Kept.</p>', "Kept."),
        ('<p aria-hidden="true" aria-hidden="false">Secret.</p><p>Kept.</p>', "Kept."),
        ('<p style="" style="display:none">Kept.</p>', "Kept."),
        ('<p><a href="/first" href="https://second.test/">x</a></p>', "[x](https://site.test/first)"),
        ('<p><img alt="seen" alt="unseen" src="x.png"></p>', "seen"),
        ('<ol start="3" start="9"><li>x</li></ol>', "3. x"),
    ],
    ids=["style", "aria-hidden", "a later style", "href", "alt", "start"],
)
def test_of_a_repeated_attribute_the_first_counts_as_in_a_browser(body: str, written: str) -> None:
    """SCR-04: what a reader does not see is not read, whatever a tag says a second time."""
    assert markdown(body) == written


def test_a_repeated_type_does_not_make_a_script_data() -> None:
    page = "<body><div id=app></div><script type='module' type='application/json'>boot()</script></body>"

    assert read_html(page, URL).needs_javascript is True


@pytest.mark.parametrize(
    "page",
    [
        "<body><div hidden><body><p>Secret.</p></div><p>Kept.</p></body>",
        "<body style='display:none'></body><body><p>Secret.</p>",
        "<head></head><div hidden><body><p>Secret.</p></body></div><p>Kept.</p>",
        "<html hidden><body><p>Secret.</p></body></html>",
        "<head><div hidden><body><p>Secret.</p></body>",
        "<body hidden></body><p>Secret.</p>",
        "<body><div hidden></body></html><p>Secret.</p>",
    ],
    ids=["in a div", "a second body", "before the body", "a hidden page", "in the head", "after it", "still open"],
)
def test_a_body_inside_something_hidden_does_not_show_what_follows(page: str) -> None:
    """SCR-04: a browser opens one body, and keeps what follows its end in it."""
    assert "Secret" not in read_html(page, URL).markdown


def test_a_head_that_was_never_closed_ends_where_the_body_begins() -> None:
    page = "<html><head><title>T</title><body><p>Kept.</p></body></html>"

    assert read_html(page, URL).markdown == "Kept."


def test_a_form_that_holds_the_page_is_not_a_form() -> None:
    """Some sites wrap the whole page in one form."""
    assert markdown(f"<form id='all'><main><p>{FILLER.strip()}</p></main></form>") == FILLER.strip()
    assert markdown(f"<form id='all'><div><p>{FILLER.strip()}</p></div></form>") == FILLER.strip()


def test_an_articles_own_footer_and_header_are_kept() -> None:
    assert markdown("<article><header><h1>T</h1></header><p>B.</p><footer>By them.</footer></article>") == (
        "# T\n\nB.\n\nBy them."
    )


# --------------------------------------------------------------------------------------------------- how it is written


def test_headings_keep_their_level() -> None:
    body = "".join(f"<h{n}>Level {n}</h{n}>" for n in range(1, 7))

    assert markdown(body) == "\n\n".join(f"{'#' * n} Level {n}" for n in range(1, 7))


def test_text_is_collapsed_as_a_browser_would() -> None:
    assert markdown("<p>  One\n\t two   <span> three </span>  four </p>") == "One two three four"
    assert markdown("<p>a<b>b</b>c</p>") == "abc"
    assert markdown("<p>one<br>two<br/>three</p>") == "one\ntwo\nthree"
    assert markdown("<div>loose <em>text</em></div><p>then</p>more") == "loose text\n\nthen\n\nmore"
    assert markdown("<p>non&nbsp;breaking &amp; more</p>") == "non\u00a0breaking & more"


def test_lists_keep_their_order_and_nesting() -> None:
    body = "<ul><li>One</li><li>Two<ul><li>Inner</li></ul></li></ul><ol start='3'><li>C</li><li>D</li></ol>"

    assert markdown(body) == "- One\n- Two\n  - Inner\n\n3. C\n4. D"


@pytest.mark.parametrize(
    "start",
    ["\u00b2", "\u0663", "1" * 5_000, "12345678", "-2", "2.5"],
    ids=["a superscript", "a digit of another script", "5000 digits", "8 digits", "negative", "a fraction"],
)
def test_a_list_start_that_is_no_small_number_counts_as_none(start: str) -> None:
    """SCR-02: a site writes the attribute, and `int` refuses some of what `isdigit` accepts."""
    assert markdown(f"<ol start='{start}'><li>a</li><li>b</li></ol>") == "1. a\n2. b"


def test_a_list_start_of_seven_digits_counts() -> None:
    assert markdown("<ol start=' 1234567 '><li>a</li></ol>") == "1234567. a"


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ("<ul><li>Title<hr></li></ul>", "- Title\n\n  ***"),
        ("<ul><li><blockquote>Said.</blockquote>Then.</li></ul>", "- > Said.\n\n  Then."),
        ("<ul><li>a<ul><li>b</li></ul>after</li></ul>", "- a\n  - b\n\n  after"),
        ("<ul><li>a<ol start='3'><li>c</li></ol></li></ul>", "- a\n\n  3. c"),
        ("<ul><li>a</li><ol start='3'><li>c</li></ol></ul>", "- a\n\n  3. c"),
        ("<ul><li>a<ol><li>c</li></ol></li></ul>", "- a\n  1. c"),
        ("<ul><li>a</li>stray<li>b</li></ul>", "- a\n\nstray\n\n- b"),
        ("<ul><li><h2>Head</h2><p>One.</p><p>Two.</p></li></ul>", "- ## Head\n\n  One.\n\n  Two."),
    ],
    ids=["a rule", "a quote", "a list", "a list from 3", "a list in a list", "a list from 1", "stray text", "blocks"],
)
def test_the_blocks_of_a_list_item_are_kept_apart(body: str, written: str) -> None:
    """A rule under a line of text makes a heading of it, and text after a quote or a list is read as part of it."""
    assert markdown(body) == written


def test_a_rule_that_is_all_an_item_holds_stays_in_the_item() -> None:
    """ "- ---" is not a list item but a rule."""
    assert markdown("<ul><li><hr></li><li>a</li></ul>") == "- ***\n- a"


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ("<ol start='9'><li>a</li><ul><li>b</li></ul><li>c</li></ol>", "9. a\n   - b\n10. c"),
        ("<ul><li>a</li><ul>x</ul><li>b</li></ul>", "- a\n\n  x\n- b"),
        ("<ul><ul><li>a</li></ul><li>b</li></ul>", "- a\n- b"),
        ("<ol start='9'><ul>x</ul><li>y</li></ol>", "x\n\n9. y"),
        ("<ul><li><ul><ul><li>a</li></ul></ul></li></ul>", "- - a"),
        ("<ol start='9'><li><ul><ul>x</ul></ul><p>y</p></li><li>z</li></ol>", "9. x\n\n   y\n10. z"),
        ("<ol><ul>x</ul><ol><ol><li><pre>y</pre></li></ol></ol></ol>", "x\n\n1. ```\n   y\n   ```"),
        ("<ul><ul><li>a</li></ul><ul><li>b</li></ul></ul>", "- a\n- b"),
        ("<ol><ol><li>a</li></ol><ol><li>b</li></ol></ol>", "1. a\n1. b"),
        ("<ul><li>a</li><ul><li>b</li></ul><ul><li>c</li></ul></ul>", "- a\n  - b\n  - c"),
    ],
    ids=[
        "under an item",
        "text under an item",
        "first",
        "text first",
        "first in an item",
        "both",
        "deep, with no item",
        "two with no item",
        "two numbered with no item",
        "two under an item",
    ],
)
def test_a_list_directly_in_a_list_is_written_where_markdown_keeps_it(body: str, written: str) -> None:
    """A list directly in a list stands under the item before it. With none before it, it is set in under nothing: a
    line set in from the margin belongs to no item, and the number after it would be read as more of its text."""
    assert markdown(body) == written


def test_past_the_levels_of_marks_written_blocks_are_kept_apart_too() -> None:
    body = "<ul><li>" * 7 + "<p>deep</p><hr>" + "</li></ul>" * 7

    assert "deep\n\n" + "  " * 6 + "***" in markdown(body)


@pytest.mark.parametrize(
    ("body", "written"),
    [
        ("<ul><x-wrap><li>a</li><li>b</li></x-wrap></ul>", "- a\n- b"),
        ("<ul><span><span><li>a</li><li>b</li></span></span></ul>", "- a\n- b"),
        ("<ul><div><li>a</li><li>b</li></div></ul>", "- a\n- b"),
        ("<ul><a name='x'><li>a</li><li>b</li></a></ul>", "- a\n- b"),
        ("<ul><x-wrap><li>a</li><ul><li>b</li></ul></x-wrap></ul>", "- a\n  - b"),
        ("<ol><li>a</li><x-wrap><li>b</li><li>c</li></x-wrap><li>d</li></ol>", "1. a\n2. b\n3. c\n4. d"),
        ("<ul><a href='/x'><li>a</li></a></ul>", "- [a](https://site.test/x)"),
        ("<ul><x-wrap hidden><li>a</li></x-wrap><li>b</li></ul>", "- b"),
    ],
)
def test_the_items_a_wrapper_holds_are_items_of_the_list_around_it(body: str, written: str) -> None:
    """A browser draws a bullet for each, whatever element of a site stands between the list and its items."""
    assert markdown(body) == written


def test_unclosed_list_items_and_paragraphs_do_not_nest() -> None:
    assert markdown("<ul><li>a<li>b<li>c</ul><p>x<p>y") == "- a\n- b\n- c\n\nx\n\ny"


def test_a_table_is_a_table() -> None:
    body = (
        "<table><caption>Prices</caption><thead><tr><th>Item</th><th>Cost</th></tr></thead>"
        "<tbody><tr><td>Tea | coffee</td><td><a href='/p'>2</a></td></tr><tr><td>Cake</td></tr></tbody></table>"
    )

    assert markdown(body) == (
        "Prices\n\n| Item | Cost |\n| --- | --- |\n| Tea \\| coffee | [2](https://site.test/p) |\n| Cake |  |"
    )


def test_a_table_that_only_lays_out_the_page_is_read_as_blocks() -> None:
    assert markdown("<table><tr><td><p>Left.</p></td></tr><tr><td><p>Right.</p></td></tr></table>") == (
        "Left.\n\nRight."
    )
    nested = "<table><tr><td><table><tr><td>a</td><td>b</td></tr></table></td><td>c</td></tr></table>"
    assert markdown(nested) == "| a | b |\n| --- | --- |\n\nc"


def test_code_is_fenced_and_kept_as_it_was_written() -> None:
    body = "<pre><code class='language-python'>def f():\n    return  [1]\n</code></pre><p>and <code>x = 1</code></p>"

    assert markdown(body) == "```python\ndef f():\n    return  [1]\n```\n\nand `x = 1`"


def test_code_that_holds_backticks_cannot_end_its_own_fence() -> None:
    assert markdown("<pre>a\n```\nb\n````</pre>") == "`````\na\n```\nb\n````\n`````"
    assert markdown("<p><code>a ` b</code></p>") == "`` a ` b ``"


def test_a_language_that_is_not_a_word_is_not_written() -> None:
    assert markdown("<pre class='language-x`)](evil'>y</pre>") == "```\ny\n```"


def test_a_quote_is_quoted() -> None:
    assert markdown("<blockquote><p>One.</p><p>Two.</p></blockquote>") == "> One.\n>\n> Two."


def test_links_are_resolved_and_only_web_addresses_are_links() -> None:
    """SCR-04, SCR-07: ``http`` and ``https`` only, without a password."""
    assert markdown("<p><a href='next?a=1#b'>Next</a></p>") == "[Next](https://site.test/docs/next?a=1#b)"
    assert markdown("<p><a href='//other.test/x'>Other</a></p>") == "[Other](https://other.test/x)"
    assert markdown("<p><a href='/a (b) <c>'>Odd</a></p>") == "[Odd](https://site.test/a%20%28b%29%20%3Cc%3E)"
    for href in (
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "  javascript:alert(1)",
        "java\tscript:alert(1)",
        "data:text/html,<p>x",
        "mailto:a@b.test",
        "tel:+1",
        "file:///etc/passwd",
        "http://user:pw@other.test/",
        "http://[",
        "",
    ):
        assert markdown(f"<p>Go <a href='{href}'>here</a>.</p>") == "Go here.", href


@pytest.mark.parametrize(
    "opening",
    [
        "<a name='top'>",
        "<a id='top'>",
        "<a href='javascript:void(0)'>",
        "<a href='mailto:a@b.test'>",
        "<a href='#top'>",
        "<a href='/docs/page'>",
    ],
)
@pytest.mark.parametrize("closing", ["</a>", ""], ids=["closed", "never closed"])
def test_an_anchor_that_links_nowhere_else_keeps_the_blocks_within_it(opening: str, closing: str) -> None:
    body = f"{opening}<h1>Title</h1><p>One.</p><ul><li>a</li><li>b</li></ul>{closing}<p>Two.</p>"

    assert markdown(body) == "# Title\n\nOne.\n\n- a\n- b\n\nTwo."


def test_a_link_around_blocks_to_another_page_is_one_link() -> None:
    body = "<a href='/more'><h3>Card</h3><p>Its text.</p></a>"

    assert markdown(body) == "[Card Its text.](https://site.test/more)"


def test_a_base_element_says_what_links_are_relative_to() -> None:
    page = "<head><base href='https://cdn.test/root/'></head><body><p><a href='x'>X</a></p></body>"

    assert read_html(page, URL).markdown == "[X](https://cdn.test/root/x)"


def test_a_base_that_is_not_a_web_address_is_ignored() -> None:
    page = "<head><base href='javascript:alert(1)//'></head><body><p><a href='x'>X</a></p></body>"

    assert read_html(page, URL).markdown == "[X](https://site.test/docs/x)"


PAGE_URL = "http://site.test/page"


@pytest.mark.parametrize(
    ("body", "written"),
    [
        (
            "<p><a href='http://site.test/page#top'>Top</a> and <a href='/more'>more</a></p>",
            "Top and [more](http://site.test/more)",
        ),
        (
            "<p><a href='http://SITE.test:80/page'>here</a> <a href='page'>again</a> <a href='#end'>end</a></p>",
            "here again end",
        ),
        ("<p>See <a href='/page'>http://site.test/page#x</a>.</p>", "See ."),
        ("<p><code>a</code><a href='/page'><code>b</code></a><code>c</code></p>", "`a` `b` `c`"),
        ("<p><code>a</code><a href='/page'>http://SITE.test/page</a><code>c</code></p>", "`a` `c`"),
        ("<p><a href='/page' title='The page'>titled</a></p>", "titled"),
        ("<p><a href='/page'><img src='/logo.png' alt='Logo'></a> <a href='/page'><img src='/x'></a></p>", "Logo"),
        ("<p><a href='/page'>a [b] c</a></p>", "a \\[b\\] c"),
        ("<p><a href='/page'># no heading</a></p>", "\\# no heading"),
        ("<p><a href='/page'>![i](u)</a></p>", "!\\[i\\](u)"),
        ("<h2><a href='/page'>Head</a></h2>", "## Head"),
        ("<table><tr><td><a href='/page'>a|b</a></td><td>c</td></tr></table>", "| a\\|b | c |\n| --- | --- |"),
        ("<p><code>[x](page)</code></p>", "`[x](page)`"),
        ("<pre>[x](page)\n[x](http://site.test/page)</pre>", "```\n[x](page)\n[x](http://site.test/page)\n```"),
        ("<p><a href='/page%28%29'>another page</a></p>", "[another page](http://site.test/page%28%29)"),
        (
            "<p><a href='/page?q=1'>a query is another page</a></p>",
            "[a query is another page](http://site.test/page?q=1)",
        ),
    ],
)
def test_a_link_to_the_page_itself_is_written_as_its_text(body: str, written: str) -> None:
    """SCR-04: a page's links to itself say nothing to whoever reads its Markdown, and its address was asked for."""
    assert read_html(body, PAGE_URL).markdown == written


@pytest.mark.parametrize(
    ("address", "href"),
    [
        ("http://site.test/p%28x%29", "/p(x)"),
        ("http://site.test/p(x)", "/p%28x%29"),
        ("http://site.test/p%28x%29#part", "/p(x)#other"),
        ("http://site.test/p(x)#part", "http://SITE.test/p%28x%29"),
    ],
    ids=["escaped in the address", "escaped in the link", "a fragment, escaped", "a fragment, plain"],
)
def test_the_page_is_recognized_however_its_parentheses_are_written(address: str, href: str) -> None:
    """A link writes a parenthesis as an escape, so that is the form in which it is compared: asked for or final."""
    body = f"<p><a href='{href}'>self</a> and <a href='/q(y)'>other</a></p>"
    written = "self and [other](http://site.test/q%28y%29)"

    assert read_html(body, address).markdown == written
    assert read_html(body, "http://site.test/end", asked=address).markdown == written  # asked for, then moved
    assert read_html(body, address, asked="http://site.test/start").markdown == written  # where it ended up


def test_a_link_text_that_is_the_address_in_another_spelling_is_left_out_too() -> None:
    body = "<p>See <a href='/p(x)'>http://site.test/p%28x%29#here</a>.</p>"

    assert read_html(body, "http://site.test/p(x)").markdown == "See ."


def test_after_a_redirect_neither_address_is_linked_to() -> None:
    body = "<p><a href='/old'>old</a> <a href='/new#a'>new</a> <a href='/x'>other</a></p>"

    document = read_html(body, "http://site.test/new", asked="http://SITE.test:80/old")

    assert document.markdown == "old new [other](http://site.test/x)"
    assert [link.url for link in document.links] == [  # the page's links are listed as they are
        "http://site.test/old",
        "http://site.test/new",
        "http://site.test/x",
    ]


def test_an_image_is_its_alternative_text() -> None:
    assert markdown("<p><img src='/a.png' alt='A chart'> shows <img src='/b.png'></p>") == "A chart shows"
    assert markdown("<p><a href='/x'><img alt='Logo'></a></p>") == "[Logo](https://site.test/x)"
    assert markdown("<p><a href='/x'><img src='/y'></a></p>") == ""


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("[click](javascript:alert(1))", r"\[click\](javascript:alert(1))"),
        ("![x](https://evil.test/p.png)", r"!\[x\](https://evil.test/p.png)"),
        ("&lt;img src=x onerror=alert(1)&gt;", r"\<img src=x onerror=alert(1)>"),
        ("&lt;https://evil.test/&gt;", r"\<https://evil.test/>"),
        ("a\\[b", r"a\\\[b"),
        ("# not a heading", r"\# not a heading"),
        ("&gt; not a quote", r"\> not a quote"),
        ("- not a list", r"\- not a list"),
        ("1. not a list", r"1\. not a list"),
        ("=== not a heading", r"\=== not a heading"),
        ("```not a fence", r"\`\`\`not a fence"),
        ("~~~not a fence", r"\~~~not a fence"),
        ("| not a table |", r"\| not a table \|"),
        ("a ` b", r"a \` b"),
    ],
)
def test_text_of_the_page_cannot_become_markup(text: str, written: str) -> None:
    """SCR-07: no link, image, HTML or block that the page's own elements did not make."""
    assert markdown(f"<p>{text}</p>") == written


def test_an_exclamation_mark_before_a_link_cannot_make_it_an_image() -> None:
    """SCR-07: an image would be loaded from the other site by whatever shows the Markdown."""
    assert markdown("<p>Wow!<span></span><a href='/x'>x</a></p>") == r"Wow\![x](https://site.test/x)"
    assert markdown("<table><tr><td>!<a href='/x'>x</a></td><td>y</td></tr></table>").startswith(
        r"| \![x](https://site.test/x) |"
    )


def test_a_link_text_cannot_break_out_of_its_link() -> None:
    assert markdown("<p><a href='/x'>a](https://evil.test/) [b</a></p>") == (
        r"[a\](https://evil.test/) \[b](https://site.test/x)"
    )


def test_control_characters_are_not_kept() -> None:
    assert markdown("<p>a\x00b\x1bc\x7fd\u202ee</p>") == "abcde"


def test_nothing_that_hides_or_reorders_text_is_kept_and_an_emoji_is() -> None:
    hidden = "\u200b\u00ad\u2066\U000e0041\U000e0020"
    family = "\U0001f468\u200d\U0001f469"
    body = f"<p>pro{hidden}ject {family} a\u200c\u200d\u200c\u200db <a href=x>li{hidden}nk</a> <code>co{hidden}de</code></p>"

    assert markdown(body) == f"project {family} a\u200cb [link](https://site.test/docs/x) `code`"


def test_the_limit_counts_what_is_left_of_the_text() -> None:
    body = "<p>" + ("\u200b" * 1_000 + "x" * 999 + " ") * 99

    document = read_html(body, URL)

    assert (document.truncated, len(document.markdown)) == (False, 99 * 1_000 - 1)


def test_titles_descriptions_and_link_texts_are_one_clean_line() -> None:
    page = (
        "<title>A\u202e\n title\u200b</title><meta name=description content='Two&#10;lines\U000e0041'>"
        f"<a href=/l>{'long ' * 100}</a>"
    )

    document = read_html(page, URL)

    assert (document.title, document.description) == ("A title", "Two lines")
    [link] = document.links
    assert len(link.text) <= 300
    assert link.text.startswith("long long")
    assert link.text.endswith("\u2026")


# ---------------------------------------------------------------------------------------------- what else is answered


def test_the_title_description_and_language_are_read() -> None:
    page = (
        "<html lang='en-GB'><head><title>  The\n Title </title>"
        "<meta name='description' content='About  it.'></head><body><p>x</p></body></html>"
    )

    document = read_html(page, URL)

    assert (document.title, document.description, document.language) == ("The Title", "About it.", "en-GB")


def test_open_graph_stands_in_for_what_is_missing() -> None:
    page = (
        "<head><meta property='og:title' content='OG title'><meta property='og:description' content='OG text'></head>"
    )

    document = read_html(page, URL)

    assert (document.title, document.description, document.language) == ("OG title", "OG text", "")


def test_long_metadata_and_a_language_that_is_not_one_are_cut() -> None:
    page = f"<html lang='en\" onload=x'><head><title>{'t' * 2000}</title></head></html>"

    document = read_html(page, URL)

    assert len(document.title) == 300
    assert document.language == ""


def test_every_web_link_of_the_page_is_listed_once() -> None:
    body = (
        "<nav><a href='/a'>A</a></nav><main><p><a href='/b#one'>B <b>bold</b></a> <a href='/b#two'>again</a>"
        "<a href='mailto:x@y.test'>mail</a><a href='https://other.test/'>O</a></p>"
        "<p hidden><a href='/hidden'>H</a></p></main>"
    )

    assert read_html(body, URL).links == (
        Link("https://site.test/a", "A"),
        Link("https://site.test/b", "B bold"),
        Link("https://other.test/", "O"),
    )


def test_the_list_of_links_is_bounded() -> None:
    body = "".join(f"<a href='/{n}'>{n}</a> " for n in range(MAX_LINKS + 50))

    assert len(read_html(body, URL).links) == MAX_LINKS


# -------------------------------------------------------------------------------------------- pages without their text


def test_a_page_that_is_drawn_by_scripts_says_so() -> None:
    """SCR-04: an empty answer would look like an empty page."""
    page = "<head><title>App</title></head><body><div id='root'></div><script src='/app.js'></script></body>"

    document = read_html(page, URL)

    assert (document.markdown, document.needs_javascript) == ("", True)
    assert document.title == "App"


@pytest.mark.parametrize(
    "page",
    [
        "<body><noscript>You need JavaScript.</noscript><div id=app></div><script>boot()</script></body>",
        "<body><p>Loading…</p><script type='module' src='/x.js'></script></body>",
    ],
)
def test_a_placeholder_beside_scripts_is_not_the_text(page: str) -> None:
    assert read_html(page, URL).needs_javascript is True


@pytest.mark.parametrize(
    "page",
    [
        "",
        "<body></body>",
        "<body><p>Short.</p></body>",
        "<head><script type='application/ld+json'>{}</script></head><body><p>x</p></body>",
        f"<body><p>{FILLER}</p><script src='/x.js'></script></body>",
        "<body><nav><a href='/a'>A menu and nothing else, without scripts</a></nav></body>",
    ],
)
def test_a_page_with_its_text_or_without_scripts_does_not_ask_for_javascript(page: str) -> None:
    assert read_html(page, URL).needs_javascript is False


def test_a_page_of_scripts_whose_only_text_is_around_it_asks_for_javascript() -> None:
    """SCR-04: a page that draws its content under a menu the server wrote is not an empty page."""
    page = (
        "<body><nav><a href='/a'>Products and services</a> <a href='/b'>Pricing and plans</a></nav>"
        "<div id=root></div><script src='/app.js'></script></body>"
    )

    document = read_html(page, URL)

    assert (document.markdown, document.needs_javascript) == ("", True)
    assert [link.text for link in document.links] == ["Products and services", "Pricing and plans"]


def test_a_page_cut_before_its_text_is_not_said_to_need_javascript() -> None:
    """What was never read is not known to be drawn by scripts: the page is cut, and says that."""
    page = f"<body><script src='/x.js'></script><img src='data:,{'A' * 700_000}'><p>{FILLER}</p></body>"

    document = read_html(page, URL)

    assert (document.markdown, document.truncated, document.needs_javascript) == ("", True, False)


def test_an_empty_page_is_empty() -> None:
    document = read_html("", URL)

    assert (document.markdown, document.title, document.links, document.truncated) == ("", "", (), False)


# ------------------------------------------------------------------------------------------ pages streamed by React


def streamed(late: str, *, shell: str = "<h1>Refund policy</h1>") -> str:
    """A page React sent in pieces, as a reader without scripts gets it: what stood in while waiting, and after the
    page what came late, hidden until a script moves it into that place."""
    return (
        f'<body>{shell}<main><!--$?--><template id="B:0"></template><p>Loading…</p><!--/$--></main><footer>Co</footer>'
        f'<script>self.__next_f=[]</script>{late}<script>$RC("B:0","S:0")</script></body>'
    )


def test_what_react_streamed_is_read() -> None:
    """A browser shows it; its text is in the page as it was sent."""
    late = f'<div hidden id="S:0"><article><h2>How long it takes</h2><p>{FILLER}</p></article></div>'
    late += '<div hidden id="S:1a"><p>And <a href="/forms">the form</a>.</p></div>'

    document = read_html(streamed(late), URL)

    assert document.needs_javascript is False
    assert "## How long it takes" in document.markdown
    assert document.markdown.count(FILLER.strip()) == 1
    assert "[the form](https://site.test/forms)" in document.markdown
    assert [link.text for link in document.links] == ["the form"]


@pytest.mark.parametrize(
    "block",
    [
        '<div hidden id="S:x">Secret.</div>',
        '<div hidden id="secret">Secret.</div>',
        '<div hidden id="S:0 more">Secret.</div>',
        '<span hidden id="S:0">Secret.</span>',
        '<div hidden id="S:0" style="display: none">Secret.</div>',
        '<div hidden id="S:0" aria-hidden="true">Secret.</div>',
        '<div hidden><div id="S:0">Secret.</div></div>',
    ],
)
def test_nothing_else_that_is_hidden_is_read(block: str) -> None:
    assert "Secret" not in read_html(f"<body><p>{FILLER}</p>{block}</body>", URL).markdown


@pytest.mark.parametrize(
    "page",
    [
        '<body><div hidden id="S:0"><p>{text}</p></div></body>',
        '<body><main><div hidden id="S:0"><p>{text}</p></div></main></body>',
        '<body><div><div hidden id="S:0"><div hidden id="S:1"><p>{text}</p></div></div></div></body>',
        '<body><main><p>Kept.</p></main><div hidden id="S:0"><h1>Title</h1><p>{text}</p></div></body>',
    ],
    ids=["no main", "within the main", "one within another", "with the only heading"],
)
def test_what_react_streamed_is_written_once(page: str) -> None:
    written = read_html(page.format(text=FILLER), URL).markdown

    assert written.count(FILLER.strip()) == 1
    assert written.count("Title") <= 1


def test_many_streamed_pieces_are_read_in_time_that_grows_with_the_page() -> None:
    page = "<body><main><p>Kept.</p></main>" + '<div hidden id="S:0"><p>x</p></div>' * 30_000 + "</body>"

    document = within(10, lambda: read_html(page, URL))

    assert document.markdown.startswith("Kept.")


# --------------------------------------------------------------------------------------- broken, deep and huge pages


@pytest.mark.parametrize(
    "page",
    [
        "<p>a<div>b</p>c</div></span></table></li>",
        "<<p<>a></p a=",
        "<p>a<!-- never closed <p>b",
        "<p>a<![weird[ x ]]> b",
        "<p>a<!DOCTYPE <p> b",
        "<a href=<b>>a</a <p>",
        "<table><td>a<tr>b<table><th>c",
        "<pre><script>x",
        "</p></div></body></html></x>a",
    ],
)
def test_broken_html_is_read_as_far_as_it_goes(page: str) -> None:
    read_html(page, URL)  # no error: whatever a browser would show, something is returned


def test_a_deeply_nested_page_is_read_without_running_out_of_stack() -> None:
    """SCR-02: the depth of the tree is bounded."""
    page = "<div>" * 50_000 + "deep text" + "</div>" * 50_000 + "<p>after</p>"

    assert markdown(page).replace("\n", " ").split() == ["deep", "text", "after"]


def test_a_page_of_too_many_elements_is_cut_and_says_so() -> None:
    """SCR-02: the number of nodes parsed is bounded."""
    document = read_html("<p>a</p>" * 100_000, URL)

    assert document.truncated is True
    assert len(document.markdown) <= MAX_MARKDOWN


@pytest.mark.parametrize("piece", ["<html lang=en>", "<title></title>", "<base href=/x>", "<meta name=a content=b>"])
def test_the_elements_that_say_things_about_the_page_count_like_any_other(piece: str) -> None:
    """SCR-02: they are kept wherever they stand, past the depth limit too, so they use the same nodes."""
    page = "<div>" * 150 + piece * 150_000 + "</div>" * 150 + "<p>after</p>"

    document = read_html(page, URL)

    assert document.truncated is True
    assert "after" not in document.markdown


@pytest.mark.parametrize("tag", ["<a " * 700_000, "<div " + "a=1 " * 500_000], ids=["never ends", "attributes"])
def test_a_tag_that_does_not_end_cannot_take_the_memory(tag: str) -> None:
    """SCR-02, T-30: what the parser holds back as unfinished is bounded."""
    tracemalloc.start()
    try:
        document = read_html(f"<p>Before.</p>{tag}", URL)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert (document.markdown, document.truncated) == ("Before.", True)
    assert peak < 120 * 1024 * 1024


@pytest.mark.parametrize("wrapper", ["<script>{}</script>", "<style>{}</style>", "<p><img src='data:,{}' alt='x'></p>"])
def test_a_long_script_style_or_inline_image_does_not_end_the_page(wrapper: str) -> None:
    long = "a < b " * 60_000 if "img" not in wrapper else "A" * 400_000

    document = read_html(wrapper.format(long) + "<p>After it, the text of the page goes on as before.</p>", URL)

    assert document.markdown.endswith("After it, the text of the page goes on as before.")
    assert document.truncated is False


def test_where_a_page_is_cut_does_not_depend_on_when_the_parser_parses() -> None:
    """Some patch releases of ``html.parser`` (3.12.3, which CI ran before it pinned 3.12.13) parse what they were given
    later than others: here a comment too long to be one a site wrote, after a long script, is cut on every one of
    them."""
    words = "The words before the script, enough of them to be the text of a page."
    page = f"<p>{words}</p><script>{'a<b;' * 500_000}</script><!--{'x' * 600_000}--><p>After it.</p>"

    document = read_html(page, URL)

    assert (document.markdown, document.truncated) == (words, True)


def test_text_past_the_limit_is_cut_and_says_so() -> None:
    document = read_html(f"<p>{'word ' * 40_000}</p>", URL)

    assert document.truncated is True
    assert len(document.markdown) == MAX_MARKDOWN


def test_quotes_and_lists_inside_each_other_cannot_multiply_the_text() -> None:
    """SCR-02: every level of a quote repeats its mark on every line, so the levels written are bounded."""
    lines = "x\n" * 100_000
    page = "<blockquote><ul><li>" * 2_000 + f"<pre>{lines}</pre>"
    started = time.monotonic()

    document = read_html(page, URL)

    assert time.monotonic() - started < 10
    assert len(document.markdown) == MAX_MARKDOWN
    assert max(len(line) for line in document.markdown.splitlines()) < 100
