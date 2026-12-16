"""The MCP surface (DEC-016): an endpoint through which AI agents call the read-only tools that other
modules contribute, authenticated with OAuth access tokens that Clerk issues for this resource.

Off by default (``MCP_ENABLED``). The module never imports the modules whose tools it serves: they
reach it as ``AgentTool`` objects (``app.kernel.http.agent_tools``) at composition, and each tool runs
the same use case, with the same authorization, as the module's own route.
"""
