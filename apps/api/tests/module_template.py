"""The module generator's migration template, rendered for a table that a test makes in a transaction it rolls back.

Every module ``pnpm new:module`` generates copies its tenant table and policies from
``scripts/templates/module/migration.sql.tmpl``, so the tests that pin those policies run them on a table made from
the template itself, without generating a module.
"""

from __future__ import annotations

import re

from app.kernel.infrastructure import migrations


def module_migration(module: str) -> str:
    """The template's SQL for a module named ``module`` (snake_case), with the tokens the generator replaces in it."""
    text = migrations.repository_file("scripts", "templates", "module", "migration.sql.tmpl").read_text(
        encoding="utf-8"
    )
    pascal = "".join(word.capitalize() for word in module.split("_"))
    rendered = text.replace("__Module__", pascal).replace("__module__", module)
    left = sorted(set(re.findall(r"__[A-Za-z]+__", rendered)))
    assert not left, f"the migration template has tokens module_migration does not replace: {left}"
    return rendered
