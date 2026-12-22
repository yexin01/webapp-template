"""The mock: a few fixed pages of ``example.com``, and a sample article for any other address. It asks no one, needs
no key and answers the same every time, so that the feature can be tried and tested without a network. Its pages do
not quote the address they were asked for, so no page hands a model back what it asked for.

The address is still checked as written (SCR-01): what the product would never request is refused here too.
"""

from __future__ import annotations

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

_ANY_OTHER = (
    '<!doctype html><html lang="en"><title>A sample page</title><main><h1>A sample page</h1>'
    "<p>The mock has no copy of this address: it asks no one. Set SCRAPE_MODE to sandbox or live to read real "
    "pages.</p></main>"
)

_PAGES = {
    "/": _ARTICLE,
    "/article": _ARTICLE,
    "/empty": "<!doctype html><title>Empty</title><body></body>",
    "/javascript": (
        "<!doctype html><title>Needs JavaScript</title><body><div id=root></div><script src=app.js></script>"
    ),
}


class MockReader:
    """Both a ``PageReader`` and a ``SiteLister``."""

    def __init__(self, http: PublicHttp) -> None:
        self._http = http

    def check_url(self, url: str) -> str:
        return self._http.normalize_url(url)

    def read(self, url: str) -> PageContent:
        parts = urlsplit(url)
        html = _PAGES.get(parts.path) if parts.hostname in _HOSTS else _ANY_OTHER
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
