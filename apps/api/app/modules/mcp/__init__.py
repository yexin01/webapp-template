"""The MCP surface (DEC-016): an endpoint through which AI agents call the read-only tools, and read the
resources and prompts, that other modules contribute, authenticated with OAuth access tokens that Clerk issues
for this resource.

Off by default (``MCP_ENABLED``). The module never imports the modules it serves: they reach it as
``AgentTool``, ``AgentResource`` and ``AgentPrompt`` objects (``app.kernel.http.agent_tools`` and
``agent_resources``) at composition, and each runs the same use case, with the same authorization, as the
module's own route.
"""
