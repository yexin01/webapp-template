"""The servers the module can ask: one in this process (mock mode) and one over HTTP."""

from app.modules.connectors.adapters.builtin import BuiltInServer
from app.modules.connectors.adapters.client import HttpToolServer

__all__ = ["BuiltInServer", "HttpToolServer"]
