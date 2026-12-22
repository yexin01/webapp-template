"""What the scrape module offers to the assistant: reading one web page."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.kernel.web_address import web_address
from app.modules.scrape.domain import MAX_ADDRESS, SCRAPE_RUN, cut_markdown
from app.modules.scrape.service import ScrapeService

# The most of a page the model is given, so that one page cannot fill its context.
MAX_TOOL_TEXT = 20_000
# An escaped character, which is passed over, or a link as this module's Markdown writes it: its text, which holds no
# bracket that is not escaped, and where it leads.
_ESCAPE_OR_LINK = re.compile(r"\\.|\[((?:\\.|[^\\\[\]])*)\]\(([^()\s`]*)\)")
_ESCAPED = re.compile(r"\\(.)")


class ReadWebPage(StrictInput):
    url: str = Field(
        min_length=1,
        max_length=MAX_ADDRESS,
        description="The address of the page, starting with http:// or https://, as the user gave it or as an "
        "earlier result contained it",
    )


class WebPageText(BaseModel):
    title: str
    # Only where the read ended somewhere else. The assistant lets the model open the addresses its results contain,
    # so a result never gives back the one the model asked for: asking would be enough to approve it.
    redirected_to: str | None
    markdown: str
    truncated: bool
    needs_javascript: bool  # the page holds no text without running its scripts


def _one_form(address: str, page: str | None = None) -> str:
    """An address as this tool compares it: in its one form, without what follows "#", as Markdown writes it."""
    form = web_address(address, page) or address
    return form.partition("#")[0].replace("(", "%28").replace(")", "%29")


def _without_links_to(markdown: str, page: str, itself: set[str]) -> str:
    """``markdown`` with each link to one of ``itself`` shown as its text, or left out where its text is an address
    of them too."""

    def shown(found: re.Match[str]) -> str:
        text, destination = found[1], found[2]
        if destination is None or _one_form(destination, page) not in itself:  # an escaped character, or another link
            return found[0]
        if _one_form(_ESCAPED.sub(r"\1", text)) in itself:
            return " "
        # Kept apart from the backticks around the link, which would join those of its text.
        return f"{' ' if text.startswith('`') else ''}{text}{' ' if text.endswith('`') else ''}"

    return _ESCAPE_OR_LINK.sub(shown, markdown)


def build_model_tools(scrape: ScrapeService) -> list[ModelTool]:
    def read_web_page(ctx: TenantContext, args: ReadWebPage) -> WebPageText:
        page = scrape.read(ctx, args.url)
        asked, final = _one_form(args.url), _one_form(page.final_url)
        markdown = _without_links_to(page.markdown, page.final_url, {asked, final})
        return WebPageText(
            title=page.title,
            redirected_to=None if final == asked else page.final_url,
            markdown=cut_markdown(markdown, MAX_TOOL_TEXT),
            truncated=page.truncated or len(markdown) > MAX_TOOL_TEXT,
            needs_javascript=page.needs_javascript,
        )

    return [
        ModelTool(
            name="read_web_page",
            label="Read a web page",
            description=(
                "The title and main text, as Markdown, of one public web page. Use it when the user gives an address "
                "or an earlier result names one that is worth reading."
            ),
            input=ReadWebPage,
            requirement=SCRAPE_RUN,
            run=read_web_page,
            untrusted=True,  # anyone may have written the page
            opens="url",
        )
    ]
