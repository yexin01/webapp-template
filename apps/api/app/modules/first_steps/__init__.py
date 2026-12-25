"""The first steps of a new user or organization (STEP-01 to STEP-05): the steps the modules declare
(``app.kernel.first_steps``), each with whether it is done, and whether the caller put the list away.

Nothing about a step is stored: a step is done while the thing it asks for exists. The one row the module keeps is
that a user put the list away in a context. The module reads no table of another module: each check is the declaring
module's own use case, asked with the caller's context. No provider, no mode, no setting.
"""
