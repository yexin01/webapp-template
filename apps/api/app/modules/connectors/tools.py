"""What other systems offer the assistant (CONN-01, CONN-04): a source asked at the start of each run, since what a
server declares is not known before.

Every such tool is ``untrusted``, its result being somebody else's text, and teaches no address: nothing here can
promise that another system's result repeats no argument, so no address in it may be opened (AST-05, T-29).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from pydantic import ConfigDict

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool, ModelToolSource
from app.kernel.tenancy import TenantContext
from app.modules.connectors.domain import CONNECTOR_USE, Offer
from app.modules.connectors.service import ConnectorsService

MAX_ARGUMENT_ITEMS = 100


class RemoteArguments(StrictInput):
    """Arguments whose names only the other system knows: any, within the bounds of every input and of
    ``MAX_ARGUMENT_BYTES``. The server checks them against its own schema."""

    model_config = ConfigDict(extra="allow")
    max_items: ClassVar[int] = MAX_ARGUMENT_ITEMS


def build_model_tools(service: ConnectorsService, offers: Sequence[Offer]) -> list[ModelTool]:
    return [_tool(service, offer) for offer in offers]


def build_tool_source(service: ConnectorsService) -> ModelToolSource:
    def source(ctx: TenantContext, seconds: float) -> list[ModelTool]:
        return build_model_tools(service, service.offers(ctx, seconds))

    return source


def _tool(service: ConnectorsService, offer: Offer) -> ModelTool:
    def call(ctx: TenantContext, args: RemoteArguments) -> str:
        return service.call(ctx, offer, args.model_dump())

    return ModelTool(
        name=offer.name,
        label=f"{offer.server}: {offer.declared}",  # the operator's names: nothing the server says is shown
        description=offer.description,
        input=RemoteArguments,
        requirement=CONNECTOR_USE,
        run=call,
        untrusted=True,
        parameters=offer.schema,
        teaches_addresses=False,
    )
