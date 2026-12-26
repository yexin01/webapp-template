"""Every flag asked about is one a module declares (FLAG-01): a mistyped key fails here, never at a user's request.

The scan reads the sources: the server's ``is_on`` and ``values`` calls whose keys are written as strings, every
``Flag`` a module makes, and the web app's ``useFlag`` calls. So that there is nothing it cannot read, a module's
``is_on`` names its key as a string or as a declared flag's ``.key``, and ``useFlag`` takes a string. What is left
unread is a list of keys that a module builds for ``values``, which the kernel refuses when it is asked.
"""

from __future__ import annotations

import ast
import re
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

import app
from app.bootstrap import build_container
from app.kernel.flags import Flag
from tests.conftest import make_settings

API = Path(app.__file__).parent
WEB = Path(__file__).resolve().parents[3] / "web" / "src"
# A call of the hook, with what comes first in it.
USE_FLAG = re.compile(r"""\buseFlag\s*(?:<[^>]*>)?\(\s*(?P<first>["'`][^"'`]*["'`]|[^),\s]+)""")
COMMENTS = re.compile(r"""/\*.*?\*/|(?<![:\\])//[^\n]*""", re.S)


def declared() -> dict[str, Flag]:
    container = build_container(make_settings())
    try:
        return {flag.key: flag for flag in container.kernel.flag_registry.all()}
    finally:
        container.close()


def asked_by_server(source: str) -> Iterator[str]:
    """The keys written in calls of ``is_on`` and ``values`` on flags."""
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        asked = node.func.attr
        if asked not in ("is_on", "values"):
            continue
        key_position = node.args[1:2] or [keyword.value for keyword in node.keywords if keyword.arg in ("key", "keys")]
        for argument in key_position:
            items = argument.elts if isinstance(argument, (ast.List, ast.Tuple, ast.Set)) else [argument]
            for item in items:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    yield item.value


def unreadable_asks(source: str) -> Iterator[int]:
    """The lines of the ``is_on`` calls whose key is neither a string nor the ``.key`` of a flag."""
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "is_on"):
            continue
        keys = node.args[1:2] or [keyword.value for keyword in node.keywords if keyword.arg == "key"]
        for key in keys:
            written = isinstance(key, ast.Constant) and isinstance(key.value, str)
            if not written and not (isinstance(key, ast.Attribute) and key.attr == "key"):
                yield node.lineno


def made_by_modules(source: str) -> Iterator[str]:
    """The key of every ``Flag(...)`` a file makes, where it is written as a string."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Flag":
            keys = node.args[:1] or [keyword.value for keyword in node.keywords if keyword.arg == "key"]
            for key in keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    yield key.value


def asked_by_web(source: str) -> Iterator[tuple[str, bool]]:
    """What each ``useFlag`` call of a file asks for, and whether it is written as a string."""
    for call in USE_FLAG.finditer(COMMENTS.sub("", source)):
        first = call["first"]
        literal = first[0] in "\"'"
        yield (first.strip("\"'") if literal else first), literal


def web_sources() -> list[Path]:
    """The web app's own code: no test, no test support, and not the hook's own module."""
    return [
        path
        for path in sorted(WEB.rglob("*.ts*"))
        if ".test." not in path.name
        and ".testing." not in path.name
        and path.relative_to(WEB).as_posix() != "lib/flags.ts"
    ]


def test_every_flag_the_server_asks_about_is_declared() -> None:
    keys = declared()
    unknown = [
        f"{path.relative_to(API)}: {key}"
        for path in sorted(API.rglob("*.py"))
        for key in asked_by_server(path.read_text(encoding="utf-8"))
        if key not in keys
    ]
    assert unknown == []


def test_a_module_asks_with_a_string_or_a_declared_flags_key() -> None:
    unreadable = [
        f"{path.relative_to(API)}:{line}"
        for path in sorted((API / "modules").rglob("*.py"))
        for line in unreadable_asks(path.read_text(encoding="utf-8"))
    ]
    assert unreadable == []


def test_every_flag_a_module_makes_is_declared_and_named_after_it() -> None:
    keys = declared()
    wrong: list[str] = []
    for path in sorted((API / "modules").rglob("*.py")):
        module = path.relative_to(API / "modules").parts[0]
        for key in made_by_modules(path.read_text(encoding="utf-8")):
            if key not in keys:
                wrong.append(f"{module}: {key} is in no Contribution.flags")
            if key.split(".")[0] != module:
                wrong.append(f"{module}: {key} does not start with the module's name")
    assert wrong == []


def test_every_flag_the_web_app_asks_about_is_a_string_and_one_the_browser_may_see() -> None:
    keys = declared()
    wrong: list[str] = []
    for path in web_sources():
        for key, literal in asked_by_web(path.read_text(encoding="utf-8")):
            name = path.relative_to(WEB).as_posix()
            if not literal:
                wrong.append(f"{name}: useFlag({key}) is not given its key as a string")
            elif key not in keys:
                wrong.append(f"{name}: no module declares {key}")
            elif not keys[key].browser_visible:
                wrong.append(f"{name}: a browser may not see {key}")
    assert wrong == []


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('flags.is_on(ctx, "a.b")', ["a.b"]),
        ('self._flags.is_on(ctx, key="a.b")', ["a.b"]),
        ('flags.values(ctx, ["a.b", KEY, "c.d"])', ["a.b", "c.d"]),
        ("flags.is_on(ctx, WEEKLY.key)", []),
        ('row.values("a.b")\nsettings.is_on', []),
    ],
)
def test_the_server_scan_reads_the_keys_written(source: str, found: list[str]) -> None:
    assert list(asked_by_server(source)) == found


def test_the_server_scan_finds_the_keys_it_cannot_read() -> None:
    source = """
    flags.is_on(ctx, "a.b")
    flags.is_on(ctx, WEEKLY.key)
    flags.is_on(ctx, KEY)
    flags.is_on(ctx, key=f"a.{name}")
    """
    assert list(unreadable_asks(textwrap.dedent(source))) == [4, 5]


def test_the_module_scan_reads_each_flag_made() -> None:
    source = 'A = Flag("a.b", "x")\nB = Flag(key="c.d", description="y")\nOther("e.f")'
    assert list(made_by_modules(source)) == ["a.b", "c.d"]


def test_the_web_scan_reads_each_call_and_no_comment() -> None:
    source = """
    // useFlag("commented.out")
    /* useFlag(key) */
    const a = useFlag("a.b");
    const c = useFlag( 'c.d', true);
    const e = useFlag(KEY);
    const f = useFlag(`e.${x}`);
    const url = "https://example.com"; const g = useFlag("g.h");
    """
    assert list(asked_by_web(source)) == [
        ("a.b", True),
        ("c.d", True),
        ("KEY", False),
        ("`e.${x}`", False),
        ("g.h", True),
    ]
