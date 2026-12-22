"""What the scrape module offers to the assistant: reading one web page."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.scrape.domain import MAX_ADDRESS, SCRAPE_RUN, cut_markdown
from app.modules.scrape.service import ScrapeService

# The most of a page the model is given, so that one page cannot fill its context.
MAX_TOOL_TEXT = 20_000


class ReadWebPage(StrictInput):
    url: str = Field(
        min_length=1,
        max_length=MAX_ADDRESS,
        description="The address of the page, starting with http:// or https://, as the user gave it or as an "
        "earlier result contained it",
    )


class WebPageText(BaseModel):
    title: str
    url: str  # where the page came from, after redirects
    markdown: str
    truncated: bool
    needs_javascript: bool  # the page holds no text without running its scripts


def build_model_tools(scrape: ScrapeService) -> list[ModelTool]:
    def read_web_page(ctx: TenantContext, args: ReadWebPage) -> WebPageText:
        page = scrape.read(ctx, args.url)
        return WebPageText(
            title=page.title,
            url=page.final_url,
            markdown=cut_markdown(page.markdown, MAX_TOOL_TEXT),
            truncated=page.truncated or len(page.markdown) > MAX_TOOL_TEXT,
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
