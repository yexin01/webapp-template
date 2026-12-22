"""What the scrape module offers to the assistant: reading one web page."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import TenantContext
from app.modules.scrape.domain import MAX_ADDRESS, SCRAPE_RUN, cut_markdown, page_form
from app.modules.scrape.service import ScrapeService

# The most one result is as JSON, so that one page cannot fill a model's context, and under what the assistant keeps of
# a result: a longer one would be cut there, with what says that the page goes on.
MAX_RESULT_CHARACTERS = 18_000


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
    truncated: bool
    needs_javascript: bool  # the page holds no text without running its scripts
    markdown: str  # last, so that whatever cuts a result leaves what says that it is cut


def _fitting(result: WebPageText, markdown: str) -> str:
    """As much of ``markdown`` as keeps ``result``, which has none yet, within ``MAX_RESULT_CHARACTERS``."""

    def size(end: int) -> int:
        return len(result.model_copy(update={"markdown": markdown[:end]}).model_dump_json())

    low, high = 0, min(len(markdown), MAX_RESULT_CHARACTERS)
    while low < high:  # the longest beginning that fits
        middle = (low + high + 1) // 2
        low, high = (middle, high) if size(middle) <= MAX_RESULT_CHARACTERS else (low, middle - 1)
    return cut_markdown(markdown, low)  # at most that, and never inside code or a link


def build_model_tools(scrape: ScrapeService) -> list[ModelTool]:
    def read_web_page(ctx: TenantContext, args: ReadWebPage) -> WebPageText:
        page = scrape.read(ctx, args.url)
        result = WebPageText(
            title=page.title,
            redirected_to=None if page_form(page.final_url) == page_form(args.url) else page.final_url,
            truncated=False,
            needs_javascript=page.needs_javascript,
            markdown="",
        )
        result.markdown = _fitting(result, page.markdown)  # it links to neither address of the page
        result.truncated = page.truncated or len(result.markdown) < len(page.markdown)
        return result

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
