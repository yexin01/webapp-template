"""The assistant: the agent inside the application. A conversation belongs to the user who started it; a run is a
bounded loop in which the model answers and may call the tools the modules offer, all of which only read, and the
answer streams (AST-01 to AST-09)."""
