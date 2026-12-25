"""Search over the application's own rows (DEC-018, FIND-01 to FIND-06): one search that asks every source the
modules declare (``app.kernel.search_sources``), for a page, for the dialog in the header and for a tool of the models.

The module reads no table of another module: each source reads through its own module's service, with the caller's
context. No provider, no mode, no migration.
"""
