"""The mock: a few fixed pages of the reserved example domains, and a sample page of its own for any other address. It
asks no one, needs no key and answers the same every time, so that the feature, and what is built on it, can be tried
and tested without a network. Its pages do not quote the address they were asked for, so no page hands a model back what
it asked for.

The address is still checked as written (SCR-01): what the product would never request is refused here too.
"""

from __future__ import annotations

import hashlib
from urllib.parse import urlsplit

from app.kernel.infrastructure.public_http import PublicHttp
from app.modules.scrape.adapters.markdown import read_html
from app.modules.scrape.domain import NoPageError, PageContent, PageSource, SitePages

_HOSTS = frozenset({"example.com", "www.example.com"})

_ARTICLE = """<!doctype html>
<html lang="en">
<head>
  <title>How to read a page</title>
  <meta name="description" content="A sample article the mock serves.">
</head>
<body>
  <nav><a href="/">Home</a> <a href="/article">Article</a></nav>
  <main>
    <h1>How to read a page</h1>
    <p>This page is a sample. The mock serves it without asking anyone.</p>
    <h2>What is kept</h2>
    <ul><li>Headings and paragraphs</li><li>Lists and <a href="/javascript">links</a></li><li>Tables and code</li></ul>
    <table>
      <tr><th>Part</th><th>Kept</th></tr>
      <tr><td>Main text</td><td>yes</td></tr>
      <tr><td>Navigation</td><td>no</td></tr>
    </table>
    <pre><code class="language-sh">echo "hello"</code></pre>
  </main>
  <footer>Sample footer</footer>
</body>
</html>"""


def _page(title: str, *paragraphs: str) -> str:
    text = "".join(f"<p>{paragraph}</p>" for paragraph in paragraphs)
    return f'<!doctype html><html lang="en"><title>{title}</title><main><h1>{title}</h1>{text}</main>'


_OVERVIEW = _page(
    "An overview",
    "The mock made this page up: it asks no one.",
    "In short: what the subject is, what it is used for, and what to check before relying on it.",
)
_QUESTIONS = _page(
    "Questions and answers",
    "The mock made this page up: it asks no one.",
    "Does it cost anything? That depends on who offers it, so ask before you start.",
    "Is it hard to begin? A first try takes an afternoon.",
)
_CLOSER_LOOK = _page(
    "A closer look",
    "The mock made this page up: it asks no one.",
    "Step by step: how it works inside, where it fails, and what the details mean for a team that runs it.",
)

_PAGES = {  # of ``_HOSTS``, which have no other page
    "/": _ARTICLE,
    "/article": _ARTICLE,
    "/empty": "<!doctype html><title>Empty</title><body></body>",
    "/javascript": (
        "<!doctype html><title>Needs JavaScript</title><body><div id=root></div><script src=app.js></script>"
    ),
    "/overview": _OVERVIEW,
}
_ELSEWHERE = {("example.org", "/questions"): _QUESTIONS, ("example.net", "/closer-look"): _CLOSER_LOOK}


def _sample(url: str) -> str:
    """The page of an address the mock has no copy of: another for another address, as a site's pages are, so that a
    reader that tells pages apart by their text (a knowledge base) takes two for two. It names the address by a number
    made from it, never in words (AST-05)."""
    number = hashlib.sha256(url.encode()).hexdigest()[:8]
    return _page(
        f"A sample page, number {number}",
        "The mock has no copy of this address: it asks no one. Set SCRAPE_MODE to sandbox or live to read real pages.",
    )


class MockReader:
    """Both a ``PageReader`` and a ``SiteLister``."""

    def __init__(self, http: PublicHttp) -> None:
        self._http = http

    def check_url(self, url: str) -> str:
        return self._http.normalize_url(url)

    def read(self, url: str) -> PageContent:
        parts = urlsplit(url)
        if parts.hostname in _HOSTS:
            html = _PAGES.get(parts.path)
        else:
            html = _ELSEWHERE.get((parts.hostname or "", parts.path)) or _sample(url)
        if html is None:
            raise NoPageError("The site has no page at this address.", 404)
        document = read_html(html, url)
        return PageContent(
            final_url=url,
            title=document.title,
            description=document.description,
            language=document.language,
            markdown=document.markdown,
            links=document.links,
            truncated=document.truncated,
            needs_javascript=document.needs_javascript,
            status=200,
            received=len(html.encode()),
        )

    def list_pages(self, url: str) -> SitePages:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        paths = ("/", "/article", "/empty", "/javascript") if parts.hostname in _HOSTS else ("/", "/about", "/contact")
        return SitePages(url, PageSource.SITEMAP, tuple(base + path for path in paths), truncated=False)

    def close(self) -> None:
        """Nothing is held open."""
