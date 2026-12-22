"""The ports of the scrape module: what reads a page and what lists a site's pages.

Both take an address that ``check_url`` returned, request nothing that the product's rules for addresses refuse
(SCR-01) and ``robots.txt`` disallows (SCR-03), and raise the kernel's errors: ``InvalidRequestError`` for an
address or a page that is never read, ``DependencyUnavailableError`` for one that cannot be read just now. A provider
that is another company's service raises ``ProviderUnavailableError``, a kind of the latter, when that service cannot
answer, so that a caller can tell its failure from the site's. No error names the address or holds anything of the page
(SCR-07).
"""

from __future__ import annotations

from typing import Protocol

from app.modules.scrape.domain import PageContent, SitePages


class PageReader(Protocol):
    def check_url(self, url: str) -> str:
        """The address as it will be requested. Asks no one."""
        ...

    def read(self, url: str) -> PageContent: ...

    def close(self) -> None: ...


class SiteLister(Protocol):
    def check_url(self, url: str) -> str: ...

    def list_pages(self, url: str) -> SitePages: ...
