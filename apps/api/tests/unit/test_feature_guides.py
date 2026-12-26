"""The copy list of each feature guide (REPO-14): what a guide tells an agent to take into another app is whole.

Under "Take it elsewhere", a guide of ``docs/features/`` gives one fenced block marked ``take``: the files to copy as
they are, the tests that run there with them, and the packages both need. A heading is a line that ends with a colon,
and an entry is indented by two spaces below it::

    needs           another guide, whose list is taken first
    files           Python files under apps/api/
    tests           their tests, and the helpers of those
    packages        as apps/api/pyproject.toml asks for them
    web files       files under apps/web/ that need no part of the template
    web tests       their tests
    web packages    name@version, as apps/web/package.json has it

An entry that another pack brings ends with that pack's marker (``<!-- pack:name -->``), so that it goes with the pack.

The check reads Python with ``ast`` and TypeScript by its import lines, and executes nothing. It fails when a listed
file is missing or imports something the list does not bring, when a package is named that no listed file imports or at
another range than the project's, and when a test needs what stays behind: a fixture of a conftest.py, the database, or
a global of the web test setup.
"""

from __future__ import annotations

import ast
import json
import os
import re
import stat
import subprocess
import textwrap
from collections.abc import Iterator
from functools import cache, partial
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.feature_guides import (
    block_of,
    check,
    no_checkout,
    parse,
    source_files,
    unlisted,
)
from tests.integration.test_document_metadata import OPERATION_ID

REPO = Path(__file__).resolve().parents[4]
GUIDES = REPO / "docs" / "features"
# GUIDES holds no folder, so the search for pages below it finds its own alone.
PAGES = sorted(page.name for page in source_files(GUIDES, "*.md"))

# Pages of docs/features/ that give no block, each with why. A page that has a block is not listed here, and a name
# whose page is not there (a pack that was removed, or is not merged yet) is nothing to check.
WITHOUT_BLOCK = {
    "README.md": "the index of the features, not one of them",
    "recipes.md": "combines features: each recipe names the guides, whose blocks say what to take",
    "worked-example.md": "writes a module of the reader's own on features whose guides say what to take",
}


@pytest.mark.parametrize("guide", PAGES)
def test_what_a_guide_says_to_copy_is_whole(guide: str) -> None:
    assert check(REPO, guide, WITHOUT_BLOCK) == []


@cache
def pack_files() -> dict[str, list[str]]:
    """The tracked files each pack owns, as the manifest says (``scripts/lib/packs.mjs``, read with node)."""
    script = (
        'const m = await import("./scripts/lib/packs.mjs"); const files = m.trackedFiles(".");'
        "const owned = m.PACKS.map((p) => [p.name, files.filter((f) => m.ownedBy(f, p.owns))]);"
        "console.log(JSON.stringify(Object.fromEntries(owned)));"
    )
    command = ["node", "--input-type=module", "-e", script]
    out = subprocess.run(command, cwd=REPO, check=True, capture_output=True, text=True, timeout=60)  # noqa: S603
    found: dict[str, list[str]] = json.loads(out.stdout)
    return found


@pytest.mark.parametrize("guide", [page for page in PAGES if page not in WITHOUT_BLOCK])
def test_every_module_and_test_of_the_pack_is_listed_or_named(guide: str) -> None:
    """A test dropped from a list, or a module that is run or loaded by its name alone, is noticed."""
    if reason := no_checkout(REPO):
        pytest.skip(reason)
    owned = pack_files()[guide.removesuffix(".md")]
    assert unlisted(REPO, guide, owned) == []


# -- What an app has of a guide -------------------------------------------------------------------------------------

# What ``pnpm init-template`` takes away, or what is true of this repository only.
TEMPLATE_ONLY = (
    "pack:show",
    "check:packs",
    "test:compose",
    "test:recipe",
    "pack:take",
    "catalog.json",
    "toolkit-mcp",
    "init-template --with",
    "README.md#take-a-feature",
    "scripts/lib/packs.mjs",
    "dev-docs/evidence/2",
)
# Pages that go with the template as a whole.
TEMPLATE_PAGES = ("recipes.md", "worked-example.md")
TEMPLATE_LINES = re.compile(
    r"^<!-- pack:template:start -->$.*?^<!-- pack:template:end -->$|^.*<!-- pack:template -->$", re.M | re.S
)


@pytest.mark.parametrize("guide", [page for page in PAGES if page not in TEMPLATE_PAGES])
def test_a_guide_in_an_initialized_app_names_nothing_that_the_app_lacks(guide: str) -> None:
    """``TEMPLATE_PAGES`` go with the template; in every other page, what only the template has stands on lines marked
    ``pack:template``, which ``init-template`` removes."""
    kept = TEMPLATE_LINES.sub("", (GUIDES / guide).read_text(encoding="utf-8"))
    assert [line[:100] for line in kept.splitlines() if any(said in line for said in TEMPLATE_ONLY)] == []


def _route_handlers(page: str) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """The functions that the Python examples of a page declare as routes."""
    for block in re.findall(r"^```python\n(.*?)^```", page, re.M | re.S):
        if not re.search(r"^\s*@router\.", block, re.M):
            continue
        for node in ast.walk(ast.parse(textwrap.dedent(block))):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
                ast.unparse(decorator).startswith("router.") for decorator in node.decorator_list
            ):
                yield node


@pytest.mark.parametrize("guide", PAGES)
def test_a_route_a_guide_shows_keeps_the_rules_of_an_operation(guide: str) -> None:
    """A copied example passes the checks every route passes: an ID led by a verb, and a description."""
    problems = []
    for node in _route_handlers((GUIDES / guide).read_text()):
        if not OPERATION_ID.fullmatch(node.name):
            problems.append(f"{node.name}: not snake_case led by a verb (tests/integration/test_document_metadata.py)")
        if ast.get_docstring(node) is None:
            problems.append(f"{node.name}: no docstring, so the operation has no description")
    assert problems == []


@pytest.mark.parametrize("guide", [page for page in PAGES if page not in WITHOUT_BLOCK])
def test_a_guide_says_that_the_routes_one_writes_answer_the_refusals(guide: str) -> None:
    """A feature refuses by raising ``DomainError``: routes that do not answer it say 500 to every refusal."""
    rows = [line for line in (GUIDES / guide).read_text(encoding="utf-8").splitlines() if line.startswith("|")]
    pointer = "README.md#what-the-template-does-around-every-feature"
    assert [row for row in rows if "DomainError" in row and pointer in row]


# The core's own tables of who is who, which an app that takes a feature has under names of its own.
IDENTITY_TABLES = frozenset({"users", "organizations", "organization_memberships"})


@pytest.mark.parametrize("guide", [page for page in PAGES if page not in WITHOUT_BLOCK])
def test_a_guide_names_the_identity_tables_that_the_copied_files_read(guide: str) -> None:
    """Copied SQL that reads them fails on an app that has none, and nothing but the guide can say so beforehand."""
    section = (GUIDES / guide).read_text(encoding="utf-8").split("## Take it elsewhere", 1)[1].split("\n## ", 1)[0]
    listed_files = parse(block_of(REPO, guide) or "")["files"]
    queried = {
        table
        for path in listed_files
        for table in re.findall(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+app\.([a-z_]+)", (REPO / path).read_text("utf-8"))
    }
    assert sorted(table for table in queried & IDENTITY_TABLES if f"app.{table}" not in section) == []


def test_the_index_says_how_a_transaction_names_its_user_to_the_copied_policies() -> None:
    """The migrations a guide says to copy read the user and the organization from settings that the template's
    transactions set. An app that copies them and sets none reads nothing, and no error says so."""
    index = (GUIDES / "README.md").read_text(encoding="utf-8")
    section = index.split("## What the template does around every feature", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|") and "app.ctx_" in line]

    assert [row for row in rows if "app.user_id" in row and "app.org_id" in row and "UUID" in row]


def test_the_body_limit_and_its_test_are_taken_alone(tmp_path: Path) -> None:
    """The index says: copy that file, with its test. So the two need starlette and the test's own tools alone."""
    api = "apps/api/"
    files = [f"{api}app/__init__.py", f"{api}app/kernel/__init__.py", f"{api}app/kernel/http/__init__.py"]
    files.append(f"{api}app/kernel/http/body_limit.py")
    tests = [f"{api}tests/__init__.py", f"{api}tests/unit/__init__.py", f"{api}tests/unit/test_body_size_limit.py"]
    block = listed("files", *files) + listed("tests", *tests)
    block += listed("packages", "anyio", "pytest>=9.1,<10", "starlette")
    taken = [*files, *tests, f"{api}pyproject.toml", f"{api}uv.lock"]
    copied = {path: (REPO / path).read_text(encoding="utf-8") for path in taken if (REPO / path).is_file()}
    assert check(tree(tmp_path, block, copied), "pack.md", {}) == []


# -- The check itself, on trees of its own --------------------------------------------------------------------------

PYPROJECT = """
[project]
dependencies = ["httpx>=0.28,<0.29", "pyjwt[crypto]>=2.15,<3", "pymupdf>=1,<2"]

[dependency-groups]
dev = ["pytest>=9.1,<10"]
"""
LOCK = "".join(f'[[package]]\nname = "{name}"\n' for name in ("anyio", "httpx", "pyjwt", "pymupdf", "pytest"))
PACKAGE_JSON = json.dumps({"dependencies": {"react": "19.3.1"}, "devDependencies": {"vitest": "5.0.5"}})


# -- The commands of the index --------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["websearch", "files"])
def test_the_commands_of_the_index_copy_a_list_and_leave_what_the_host_has(tmp_path: Path, name: str) -> None:
    """Way 3 of "Take a feature", run as written on a host that has some of it already: a folder shut to others, a
    folder that is a link, a file of its own at a listed path, and a space in its path. The list of ``files`` has an
    entry that another pack brings, and so a marker after its path."""
    index = (GUIDES / "README.md").read_text(encoding="utf-8")
    [block] = [b for b in re.findall(r"^ *```bash\n(.*?)^ *```$", index, re.M | re.S) if "```take" in b]
    host, web, shared = tmp_path / "my api", tmp_path / "my web", tmp_path / "shared kernel"
    for folder in (host / "app", web, shared):
        folder.mkdir(parents=True)
    (shared / "mine.py").write_text("mine\n", encoding="utf-8")
    (host / "app" / "kernel").symlink_to(shared)
    (host / "app" / "__init__.py").write_text("# mine\n", encoding="utf-8")
    (host / "app").chmod(0o700)
    places = {"<clone>": str(REPO), "<your-api>": str(host), "<your-web>": str(web), "<name>": name}
    script = textwrap.dedent(block)
    for placeholder, place in places.items():
        script = script.replace(placeholder, place)

    done = subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=60)  # noqa: S603, S607

    assert (done.returncode, done.stderr) == (0, "")
    assert stat.S_IMODE((host / "app").stat().st_mode) == 0o700
    assert (host / "app" / "kernel").is_symlink()
    assert (host / "app" / "__init__.py").read_text(encoding="utf-8") == "# mine\n"
    assert "app/__init__.py" in done.stdout
    own = parse(block_of(REPO, f"{name}.md") or "")
    for heading, root, part in (
        ("files", host, "apps/api/"),
        ("tests", host, "apps/api/"),
        ("web files", web, "apps/web/"),
        ("web tests", web, "apps/web/"),
    ):
        for path in own[heading]:
            assert (root / path.removeprefix(part)).is_file(), path


# -- A tree that is not a checkout ----------------------------------------------------------------------------------


def test_which_files_a_pack_owns_is_asked_of_git_only_where_git_can_say(tmp_path: Path) -> None:
    """A tree unpacked from an archive has no repository, and one unpacked inside another has one that tracks nothing
    of it: the check of what each pack owns is skipped there with that reason, not failed by git's."""
    unpacked, parent = tmp_path / "unpacked", tmp_path / "parent"
    for folder in (unpacked, parent / "unpacked"):
        folder.mkdir(parents=True)
        (folder / "a.py").write_text("", encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    run = partial(subprocess.run, check=True, capture_output=True, env=env)
    run(["git", "init", "--quiet"], cwd=parent)

    with patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(tmp_path)}):
        assert "git" in (no_checkout(unpacked) or "")
        assert "git" in (no_checkout(parent / "unpacked") or "")
        run(["git", "init", "--quiet"], cwd=unpacked)
        run(["git", "add", "--all"], cwd=unpacked)
        assert no_checkout(unpacked) is None


def test_a_hidden_file_is_no_guide_and_no_module(tmp_path: Path) -> None:
    """On a volume that keeps no extended attributes, a Mac writes ``._name`` beside each file it writes."""
    for name in ("pack.md", "._pack.md", "routes.py", "._routes.py"):
        (tmp_path / name).write_bytes(b"\x00\x05\x16\x07" if name.startswith(".") else b"")

    assert [path.name for path in source_files(tmp_path, "*.md")] == ["pack.md"]
    assert [path.name for path in source_files(tmp_path, "*.py")] == ["routes.py"]


def tree(root: Path, block: str, files: dict[str, str], guide: str = "pack.md") -> Path:
    """A repository with one guide whose block is ``block``, and ``files`` by their paths."""
    every = {
        f"docs/features/{guide}": f"# A pack\n\n```take\n{block}```\n",
        "apps/api/pyproject.toml": PYPROJECT,
        "apps/api/uv.lock": LOCK,
        "apps/api/app/__init__.py": "",
        "apps/web/package.json": PACKAGE_JSON,
        **files,
    }
    for name, text in every.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def listed(heading: str, *entries: str) -> str:
    return f"{heading}:\n" + "".join(f"  {entry}\n" for entry in entries)


def test_a_whole_list_is_accepted(tmp_path: Path) -> None:
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/a.py") + listed("packages", "httpx>=0.28,<0.29")
    root = tree(tmp_path, block, {"apps/api/app/a.py": "import os\n\nimport httpx\nfrom app import a\n"})

    assert check(root, "pack.md", {}) == []


def test_a_listed_file_that_is_not_there(tmp_path: Path) -> None:
    root = tree(tmp_path, listed("files", "apps/api/app/gone.py"), {})

    assert check(root, "pack.md", {}) == ["apps/api/app/gone.py does not exist"]


def test_a_relative_import_is_followed(tmp_path: Path) -> None:
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/p/__init__.py", "apps/api/app/p/a.py")
    files = {
        "apps/api/app/p/__init__.py": "",
        "apps/api/app/p/a.py": "from . import b\nfrom .b import thing\nfrom .. import c\n",
        "apps/api/app/p/b.py": "",
        "apps/api/app/c.py": "",
    }

    assert check(tree(tmp_path, block, files), "pack.md", {}) == [
        "apps/api/app/p/a.py imports apps/api/app/c.py, which the list does not bring",
        "apps/api/app/p/a.py imports apps/api/app/p/b.py, which the list does not bring",
    ]


def test_an_import_inside_a_function_or_for_types_only_is_read(tmp_path: Path) -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from app.typed import Thing\n"
        "def later() -> None:\n    import jwt\n"
    )
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/a.py")
    root = tree(tmp_path, block, {"apps/api/app/a.py": source, "apps/api/app/typed.py": ""})

    assert check(root, "pack.md", {}) == [
        "apps/api/app/a.py imports apps/api/app/typed.py, which the list does not bring",
        "apps/api/app/a.py imports jwt: the list names no package for it",
    ]


def test_a_dotted_import_under_another_name_needs_each_step(tmp_path: Path) -> None:
    files = {
        "apps/api/app/a.py": "import app.p.q.c as d\n",
        "apps/api/app/p/__init__.py": "",
        "apps/api/app/p/q/__init__.py": "",
        "apps/api/app/p/q/c.py": "",
    }
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/a.py")

    assert check(tree(tmp_path, block, files), "pack.md", {}) == [
        f"apps/api/app/a.py imports apps/api/app/{name}, which the list does not bring"
        for name in ("p/__init__.py", "p/q/__init__.py", "p/q/c.py")
    ]


def test_the_init_of_a_package_reads_its_own_folder(tmp_path: Path) -> None:
    files = {"apps/api/app/p/__init__.py": "from .b import thing\n", "apps/api/app/p/b.py": ""}
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/p/__init__.py")

    assert check(tree(tmp_path, block, files), "pack.md", {}) == [
        "apps/api/app/p/__init__.py imports apps/api/app/p/b.py, which the list does not bring"
    ]


def test_a_file_comes_with_its_packages(tmp_path: Path) -> None:
    """Without their ``__init__.py`` the copied file sits in another kind of package than the one it was written for."""
    block = listed("files", "apps/api/app/p/q/a.py")
    files = {"apps/api/app/p/__init__.py": "", "apps/api/app/p/q/__init__.py": "", "apps/api/app/p/q/a.py": ""}

    assert check(tree(tmp_path, block, files), "pack.md", {}) == [
        f"apps/api/app/p/q/a.py comes with apps/api/app/{name}, which the list does not bring"
        for name in ("__init__.py", "p/__init__.py", "p/q/__init__.py")
    ]


def test_a_path_under_another_folder(tmp_path: Path) -> None:
    root = tree(tmp_path, listed("files", "apps/web/src/a.ts") + listed("web files", "apps/api/app/__init__.py"), {})

    assert check(root, "pack.md", {}) == [
        "apps/web/src/a.ts is not under apps/api/",
        "apps/api/app/__init__.py is not under apps/web/",
    ]


def test_a_test_that_needs_the_harness_or_the_database(tmp_path: Path) -> None:
    conftest = (
        "import pytest\n@pytest.fixture\ndef db():\n    pass\n@pytest.fixture(name='harness')\ndef h():\n    pass\n"
    )
    source = (
        "import pytest\n"
        "pytestmark = pytest.mark.db\n"
        "@pytest.fixture\ndef own(tmp_path, db): ...\n"
        "def test_a(own, monkeypatch): ...\n"
        "class TestB:\n    @pytest.mark.usefixtures('harness')\n    def test_c(self): ...\n"
    )
    block = listed("files", "apps/api/app/__init__.py") + listed("tests", "apps/api/tests/test_a.py")
    block += listed("packages", "pytest>=9.1,<10")
    root = tree(tmp_path, block, {"apps/api/tests/conftest.py": conftest, "apps/api/tests/test_a.py": source})

    assert check(root, "pack.md", {}) == [
        "apps/api/tests/test_a.py is marked db: it needs the database",
        "apps/api/tests/test_a.py uses the fixture db of a conftest.py",
        "apps/api/tests/test_a.py uses the fixture harness of a conftest.py",
    ]


def test_a_fixture_or_an_argument_of_the_test_s_own_is_not_the_harness_s(tmp_path: Path) -> None:
    conftest = "import pytest\n@pytest.fixture\ndef db():\n    pass\n@pytest.fixture\ndef user():\n    pass\n"
    source = (
        "import pytest\n"
        "@pytest.fixture\ndef db(): ...\n"
        "@pytest.mark.parametrize('user, other', [(1, 2)])\ndef test_a(db, user, other, value=3): ...\n"
    )
    block = listed("files", "apps/api/app/__init__.py") + listed("tests", "apps/api/tests/test_a.py")
    block += listed("packages", "pytest>=9.1,<10")
    root = tree(tmp_path, block, {"apps/api/tests/conftest.py": conftest, "apps/api/tests/test_a.py": source})

    assert check(root, "pack.md", {}) == []


def test_a_package_named_otherwise_than_its_import(tmp_path: Path) -> None:
    """``jwt`` comes from pyjwt and ``fitz`` from pymupdf; the range is the project's, and a package nobody imports
    is named for nothing."""
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/a.py")
    source = {"apps/api/app/a.py": "import fitz\nimport jwt\n"}

    whole = listed("packages", "pyjwt[crypto]>=2.15,<3", "pymupdf>=1,<2")
    assert check(tree(tmp_path / "whole", block + whole, source), "pack.md", {}) == []

    wrong = listed("packages", "pyjwt>=2", "pymupdf>=1,<2", "httpx>=0.28,<0.29", "anyio>=4", "nothing")
    assert check(tree(tmp_path / "wrong", block + wrong, source), "pack.md", {}) == [
        "the project asks for pyjwt[crypto]>=2.15,<3, not pyjwt>=2",
        "the project asks for no range of anyio, not anyio>=4",
        "the project has no package nothing",
        "no listed file imports the package httpx>=0.28,<0.29",
        "no listed file imports the package anyio>=4",
        "no listed file imports the package nothing",
    ]


def test_what_another_guide_brings_first(tmp_path: Path) -> None:
    base = listed("files", "apps/api/app/__init__.py", "apps/api/app/b.py") + listed("packages", "httpx>=0.28,<0.29")
    block = listed("needs", "base.md") + listed("files", "apps/api/app/a.py")
    files = {
        "docs/features/base.md": f"```take\n{base}```\n",
        "apps/api/app/a.py": "import httpx\n\nfrom app import b\n",
        "apps/api/app/b.py": "import httpx\n",
    }

    assert check(tree(tmp_path, block, files), "pack.md", {}) == []


def test_a_line_that_a_pack_marks_is_read_without_its_marker(tmp_path: Path) -> None:
    """A list may name what another pack brings. The line carries that pack's marker, so that it goes with the pack."""
    block = listed("needs", "base.md <!-- pack:base -->") + listed("files", "apps/api/app/a.py")
    base = listed("files", "apps/api/app/__init__.py", "apps/api/app/b.py")
    files = {
        "docs/features/base.md": f"```take\n{base}```\n",
        "apps/api/app/a.py": "from app import b\n",
        "apps/api/app/b.py": "",
    }

    assert check(tree(tmp_path, block, files), "pack.md", {}) == []


def test_a_guide_of_a_removed_pack(tmp_path: Path) -> None:
    """Its page is gone: its line of the list of pages without a block is nothing to check, a block that needs it
    is, and so is a block that still names one of its files."""
    block = listed("needs", "gone.md") + listed("files", "apps/api/app/modules/gone/a.py")
    root = tree(tmp_path, block, {})

    assert check(root, "pack.md", {"gone.md": "removed"}) == [
        "needs gone.md, which has no take block",
        "apps/api/app/modules/gone/a.py does not exist",
    ]


def test_a_page_without_a_block(tmp_path: Path) -> None:
    root = tree(tmp_path, listed("files", "apps/api/app/__init__.py"), {"docs/features/other.md": "# Other\n"})

    assert check(root, "other.md", {}) == ["has no take block, and is not listed with a reason"]
    assert check(root, "other.md", {"other.md": "why"}) == []
    assert check(root, "pack.md", {"pack.md": "why"}) == ["is listed as a page without a block, and has one"]


@pytest.mark.parametrize("block", ["paths:\n  a\n", "apps/api/app/__init__.py\n", "  apps/api/app/__init__.py\n"])
def test_a_block_of_another_form(tmp_path: Path, block: str) -> None:
    [problem] = check(tree(tmp_path, block, {}), "pack.md", {})

    assert problem.startswith("neither a heading nor an entry under one: ")


def test_the_web_s_imports_are_followed(tmp_path: Path) -> None:
    source = (
        'import { useState } from "react";\n'
        'import type { Schemas } from "@/lib/api/client";\n'
        "import {\n  one,\n  two,\n} from './one';\n"
        'import styles from "./a.module.css";\n'
        'export * from "../b/c";\n'
        'const later = () => import("next/link");\n'
        '// import gone from "./gone";\n'
    )
    block = listed("files", "apps/api/app/__init__.py")
    block += listed("web files", "apps/web/src/a/a.ts", "apps/web/src/a/a.module.css")
    block += listed("web packages", "react@19.3.1", "vitest@4")
    files = {
        "apps/web/src/a/a.ts": source,
        "apps/web/src/a/a.module.css": '.a { composes: b from "./b.module.css"; }\n',
        "apps/web/src/a/one.tsx": "",
        "apps/web/src/b/c.ts": "",
        "apps/web/src/lib/api/client.ts": "",
    }

    assert check(tree(tmp_path, block, files), "pack.md", {}) == [
        "package.json has vitest@5.0.5, not vitest@4",
        "apps/web/src/a/a.ts imports apps/web/src/a/one.tsx, which the list does not bring",
        "apps/web/src/a/a.ts imports apps/web/src/b/c.ts, which the list does not bring",
        "apps/web/src/a/a.ts imports apps/web/src/lib/api/client.ts, which the list does not bring",
        "apps/web/src/a/a.ts imports next: the list names no package for it",
        "apps/web/src/a/a.module.css imports ./b.module.css, which is no file",
        "no listed file imports the package vitest@4",
    ]


def test_a_web_test_brings_the_globals_it_uses(tmp_path: Path) -> None:
    """The template's test setup makes ``describe`` and ``expect`` global; another app's may not."""
    block = listed("files", "apps/api/app/__init__.py") + listed("web tests", "apps/web/src/a.test.ts")
    block += listed("web packages", "vitest@5.0.5")
    source = (
        'import { it } from "vitest";\ndescribe("a", () => {\n  it("b", () => {\n    expect(1).toBe(1);\n  });\n});\n'
    )

    assert check(tree(tmp_path, block, {"apps/web/src/a.test.ts": source}), "pack.md", {}) == [
        "apps/web/src/a.test.ts uses describe and expect without importing them from vitest"
    ]


def test_a_web_test_that_runs_in_a_dom_brings_the_dom(tmp_path: Path) -> None:
    """``// @vitest-environment jsdom`` is a package the test cannot run without, and no import names it."""
    block = listed("files", "apps/api/app/__init__.py") + listed("web tests", "apps/web/src/a.test.ts")
    block += listed("web packages", "vitest@5.0.5")
    source = '// @vitest-environment jsdom\nimport { expect, it } from "vitest";\nit("b", () => expect(1).toBe(1));\n'

    assert check(tree(tmp_path, block, {"apps/web/src/a.test.ts": source}), "pack.md", {}) == [
        "apps/web/src/a.test.ts runs in jsdom: the list names no package for it"
    ]


# -- The calls of a guide's tables ------------------------------------------------------------------------------------

WIRING_CODE = """
from dataclasses import dataclass, field

class Meter:
    def __init__(self, transactions, clock, *, per_day: int = 1) -> None: ...
    def today(self, ctx): ...

class Report:
    def report(self, ctx): ...

class Base:
    def __init__(self, *, model: str, timeout_seconds: float, api_key=None) -> None: ...

class Provider(Base):
    pass

class Compatible(Base):
    def __init__(self, *, base_url=None, **options) -> None:
        super().__init__(**options)

class Named(Base):
    def __init__(self, *, api_key: str, **calls) -> None:
        super().__init__(model="its-own", api_key=api_key, **calls)

@dataclass(frozen=True)
class Limits:
    steps: int
    seconds: int = 1
    tools: list = field(default_factory=list)

class Service:
    def list(self, ctx, *, after=None): ...
"""


def wired(tmp_path: Path, *rows: str, outside: str = "") -> list[str]:
    """The problems of a guide whose table has ``rows``, with the pack ``pack`` and a core file that is listed."""
    table = "| File | Give it |\n|---|---|\n" + "".join(f"| {row} | x |\n" for row in rows)
    block = listed("files", "apps/api/app/__init__.py", "apps/api/app/core.py")
    files = {
        "docs/features/pack.md": f"# A pack\n\n## Take it elsewhere\n\n```take\n{block}```\n\n{table}{outside}",
        "apps/api/app/core.py": "class Clock:\n    def now(self): ...\n",
        "apps/api/app/other.py": "class Elsewhere: ...\n",
        "apps/api/app/modules/__init__.py": "",
        "apps/api/app/modules/pack/__init__.py": "",
        "apps/api/app/modules/pack/module.py": WIRING_CODE,
    }
    return check(tree(tmp_path, block, {**files}, guide="unused.md"), "pack.md", {})


def test_a_call_that_is_written_as_the_code_has_it(tmp_path: Path) -> None:
    rows = [
        "`meter = Meter(transactions, clock, per_day=…)`, then `meter.today(ctx)`",
        "`Provider(model=\u2026, timeout_seconds=10.0)` or `Compatible(model=…, timeout_seconds=1.0, base_url=…)`",
        "`Limits(steps=…, tools=[*yours])`, `Limits(…)` and `lambda: Clock().now()`",
        "`await Service().list(ctx, after=…)`; raises `TypeError(…)` \\| `.now() -> datetime`",
        "a `repo` with `today(ctx)` and `now()`; `Named(api_key=…, timeout_seconds=1.0)`",
        "the function `app.ctx_user_id()` of the database, whose schema is called `app` too",
    ]

    assert wired(tmp_path, *rows) == []


@pytest.mark.parametrize(
    ("row", "says"),
    [
        ("`service.documents(ctx)`", "`service.documents(ctx)`: nothing of this pack or of a listed file is documents"),
        (
            "`AnthropicChatModel(model=…)`",
            "`AnthropicChatModel(model=…)`: nothing of this pack or of a listed file is AnthropicChatModel",
        ),
        ("`Elsewhere()`", "`Elsewhere()`: nothing of this pack or of a listed file is Elsewhere"),
        ("`Meter(t, c, per_user_per_day=…)`", "`Meter(t, c, per_user_per_day=…)`: Meter takes no per_user_per_day"),
        (
            "`Provider(model=…, timeout_seconds=1, max_retries=…)`",
            "`Provider(model=…, timeout_seconds=1, max_retries=…)`: Provider takes no max_retries",
        ),
        (
            "`Compatible(model=…, timeout_seconds=1, retries=…)`",
            "`Compatible(model=…, timeout_seconds=1, retries=…)`: Compatible takes no retries",
        ),
        ("`Meter(transactions)`", "`Meter(transactions)`: Meter also needs clock"),
        ("`Meter(t, c, 5)`", "`Meter(t, c, 5)`: Meter takes 2 arguments by position, not 3"),
        ("`Limits(seconds=2)`", "`Limits(seconds=2)`: Limits also needs steps"),
        (
            "`Named(api_key=1, timeout_seconds=1, model=2)`",
            "`Named(api_key=1, timeout_seconds=1, model=2)`: Named takes no model",
        ),
        ("`documents(ctx)`", "`documents(ctx)`: nothing of this pack or of a listed file is documents"),
    ],
)
def test_a_call_that_the_code_does_not_have(tmp_path: Path, row: str, says: str) -> None:
    assert wired(tmp_path, row) == [says]


def test_a_method_is_of_the_class_its_name_was_made_of(tmp_path: Path) -> None:
    """``report`` is a method of another class: the row that made a ``Meter`` cannot call it on that."""
    row = "`meter = Meter(t, c)`, then `meter.report(ctx)`"

    assert wired(tmp_path, row) == ["`meter.report(ctx)`: Meter takes no call report"]


def test_only_what_is_to_be_written_is_read(tmp_path: Path) -> None:
    """A call in another section, or in a fenced block, is not the table's."""
    outside = "\n```python\nnothing_at_all()\n```\n\n## In the UI\n\n`api.nothing()`\n"

    assert wired(tmp_path, "`Clock().now()`", outside=outside) == []


# -- The rename of a copy -------------------------------------------------------------------------------------------


def test_a_listed_file_that_names_the_package_where_a_rename_would_miss_it(tmp_path: Path) -> None:
    """A copy may give the package ``app`` another name (the index, "Take a feature"): the command rewrites
    ``app.kernel`` and ``app.modules``, and nothing else."""
    source = '''"""See app/a.py, and app. That is all."""
PREFIX = "app."
FOLDER = "app/kernel/errors.py"
WHOLE = f"{__file__}/app/modules"
JOINED = Path(__file__).parent / "app" / "modules"
RENAMED = ("app.kernel.errors", "-m", "app.modules.a")
SQL = "SELECT app.ctx_user_id() FROM app.users"
OTHER = ("app", "an app", "webapp.", "myapp/x")
STARTS = __name__.startswith("app")
FIRST = __name__.split(".")[0] == "app"
'''
    files = {"apps/api/app/a.py": "from pathlib import Path\n" + source}
    root = tree(tmp_path, listed("files", "apps/api/app/__init__.py", "apps/api/app/a.py"), files)
    said = "names the package where the rename of a copy would miss it"
    assert check(root, "pack.md", {}) == [
        f"apps/api/app/a.py:3: 'app.' {said}",
        f"apps/api/app/a.py:4: 'app/kernel/errors.py' {said}",
        f"apps/api/app/a.py:5: '/app/modules' {said}",
        f"apps/api/app/a.py:6: 'app' {said}",
        f"apps/api/app/a.py:10: 'app' {said}",
        f"apps/api/app/a.py:11: 'app' {said}",
    ]


# -- What a list leaves out ------------------------------------------------------------------------------------------


def test_a_second_block_would_not_be_read(tmp_path: Path) -> None:
    root = tree(tmp_path, listed("files", "apps/api/app/__init__.py"), {})
    page = root / "docs/features/pack.md"
    page.write_text(page.read_text() + "\n```take\nfiles:\n  apps/api/app/missing.py\n```\n", encoding="utf-8")
    assert check(root, "pack.md", {}) == ["has 2 take blocks, and only the first would be read"]


def test_a_module_named_in_a_string_is_needed_as_an_imported_one_is(tmp_path: Path) -> None:
    source = 'CHILD = ["-m", "app.child"]\nPATCHED = "app.other.thing"\nSQL = "app.users"\nLOG = "app.access"\n'
    files = {"apps/api/app/a.py": source, "apps/api/app/child.py": "", "apps/api/app/other.py": "thing = 1\n"}
    root = tree(tmp_path, listed("files", "apps/api/app/__init__.py", "apps/api/app/a.py"), files)
    assert check(root, "pack.md", {}) == [
        "apps/api/app/a.py imports apps/api/app/child.py, which the list does not bring",
        "apps/api/app/a.py imports apps/api/app/other.py, which the list does not bring",
    ]


def test_a_unit_test_of_an_edge_case_that_the_list_leaves_out(tmp_path: Path) -> None:
    """A test of a file of the core, which no pack owns: dropped from a list, an edge case still names it."""
    block = listed("tests", "apps/api/tests/unit/test_kept.py")
    section = (
        f"## Take it elsewhere\n\n```take\n{block}```\n\n| `tests/unit/test_stays.py` | yours |\n\n"
        "## Edge cases handled\n\n`unit/test_kept.py`, `unit/test_stays.py`: `test_x`; `unit/test_dropped.py`: `test_y`.\n"
    )
    root = tree(tmp_path, "", {"docs/features/pack.md": f"# A pack\n\n{section}"})
    said = "is a test of an edge case, and the guide neither lists it nor names it under Take it elsewhere"
    assert unlisted(root, "pack.md", []) == [f"apps/api/tests/unit/test_dropped.py {said}"]


def test_a_module_or_a_test_of_the_pack_that_the_guide_leaves_out(tmp_path: Path) -> None:
    owned = [
        "apps/api/app/modules/pack/listed.py",
        "apps/api/app/modules/pack/settings.py",
        "apps/api/app/modules/pack/probe.py",
        "apps/api/tests/unit/test_pack.py",
        "apps/api/tests/unit/test_pack_dropped.py",
        "apps/api/tests/integration/test_pack_model_tools.py",
        "apps/web/src/features/pack/panel.test.tsx",
        "apps/web/src/features/pack/queue.test.ts",
        "apps/web/src/features/pack/panel.tsx",
        "docs/features/pack.md",
    ]
    block = listed("files", "apps/api/app/modules/pack/listed.py")
    block += listed("tests", "apps/api/tests/unit/test_pack.py")
    section = (
        f"## Take it elsewhere\n\n```take\n{block}```\n\n"
        "| `modules/pack/settings.py` | yours |\n| `tests/integration/test_*_model_tools.py` | yours |\n"
        "Stays: `features/pack/panel.test.tsx`, and the rest of `features/pack/`.\n\n"
        "## Edge cases\n\n`unit/test_pack_dropped.py` and `probe.py` hold them.\n"
    )
    root = tree(tmp_path, "", {"docs/features/pack.md": f"# A pack\n\n{section}"})
    said = "is of the pack, and the guide neither lists it nor names it under Take it elsewhere"
    assert unlisted(root, "pack.md", owned) == [
        f"apps/api/app/modules/pack/probe.py {said}",
        f"apps/api/tests/unit/test_pack_dropped.py {said}",
        f"apps/web/src/features/pack/queue.test.ts {said}",
    ]
