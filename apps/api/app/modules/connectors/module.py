"""Wiring for the tools of other systems."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.kernel.diagnostics import IntegrationInfo, IntegrationKey, IntegrationMode
from app.kernel.infrastructure.config import Mode
from app.kernel.wiring import Contribution, Kernel, pick
from app.modules.connectors.adapters import BuiltInServer, HttpToolServer
from app.modules.connectors.ports import ToolServer
from app.modules.connectors.probe import ConnectorsProbe
from app.modules.connectors.service import ConnectorsService
from app.modules.connectors.settings import ConnectorsSettings, configured_servers
from app.modules.connectors.tools import build_tool_source


@dataclass
class ConnectorsModule:
    service: ConnectorsService
    contribution: Contribution


def build_connectors(settings: ConnectorsSettings, kernel: Kernel, overrides: Mapping[str, Any]) -> ConnectorsModule:
    servers: Sequence[ToolServer] = pick(overrides, "tool_servers", lambda: _servers(settings))
    service = ConnectorsService(
        servers,
        kernel.rate_limiter,
        timeout_seconds=settings.connectors_timeout_seconds,
        listing_timeout_seconds=settings.connectors_listing_timeout_seconds,
        calls_per_user_per_minute=settings.connectors_calls_per_user_per_minute,
        calls_per_user_per_day=settings.connectors_calls_per_user_per_day,
        max_concurrent_calls=settings.connectors_max_concurrent_calls,
    )
    contribution = Contribution(
        probes=[ConnectorsProbe(describe(settings), service)],
        model_tool_sources=[build_tool_source(service)] if servers else [],
    )
    return ConnectorsModule(service, contribution)


def _servers(settings: ConnectorsSettings) -> list[ToolServer]:
    if settings.connectors_mode is Mode.DISABLED:
        return []
    if settings.connectors_mode is Mode.MOCK:  # whatever is configured: mock mode opens no connection
        return [BuiltInServer()]
    return [
        HttpToolServer(server.name, server.url, server.tools, server.token) for server in configured_servers(settings)
    ]


def describe(settings: ConnectorsSettings) -> IntegrationInfo:
    mode = IntegrationMode(settings.connectors_mode.value)
    title = "Tools of other systems"
    if mode is IntegrationMode.DISABLED:
        return IntegrationInfo(IntegrationKey.CONNECTORS, title, mode, ("Disabled: no server is asked",))
    listed = [f"{server.name} ({server.where}): {', '.join(server.tools)}" for server in _servers(settings)]
    listing = min(settings.connectors_listing_timeout_seconds, settings.connectors_timeout_seconds)
    limits = (
        f"Limits: {settings.connectors_calls_per_user_per_minute}/min and "
        f"{settings.connectors_calls_per_user_per_day}/day per user, {settings.connectors_timeout_seconds:g} s a call, "
        f"{listing:g} s for the lists of tools"
    )
    return IntegrationInfo(IntegrationKey.CONNECTORS, title, mode, (*listed, limits))
