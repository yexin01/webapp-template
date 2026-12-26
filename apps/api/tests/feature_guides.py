"""What a guide of ``docs/features/`` says to copy, checked (REPO-14). Its form, and why, are in
``tests/unit/test_feature_guides.py``, which holds every guide to it.

Nothing here runs the code of a list: Python is read with ``ast``, TypeScript and CSS by their import lines.
"""

from __future__ import annotations

import ast
import builtins
import json
import posixpath
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from fnmatch import fnmatch
from pathlib import Path

GUIDES = "docs/features"
BLOCK = re.compile(r"^```take\n(.*?)^```$", re.M | re.S)
HEADINGS = ("needs", "files", "tests", "packages", "web files", "web tests", "web packages")
FOLDERS = {"files": "apps/api/", "tests": "apps/api/", "web files": "apps/web/", "web tests": "apps/web/"}
# A distribution whose import name is not its own.
DISTRIBUTIONS = {"fitz": "pymupdf", "jwt": "pyjwt", "yaml": "pyyaml"}
# What the template's web test setup makes global, and another app's may not.
WEB_GLOBALS = ("afterAll", "afterEach", "beforeAll", "beforeEach", "describe", "expect", "it", "test", "vi")
STRINGS = r""""(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"""
# A comment, or a string, which is matched so that the ``//`` of an address in one is not taken for a comment.
WEB_COMMENTS = re.compile(rf"({STRINGS})|//[^\n]*|/\*.*?\*/", re.S)
WEB_IMPORTS = (
    re.compile(r"""^\s*(?:import|export)\b[^;]*?\bfrom\s*["']([^"']+)["']""", re.M),
    re.compile(r"""^\s*import\s*["']([^"']+)["']""", re.M),
    re.compile(r"""\b(?:import|require|vi\.mock|vi\.doMock|vi\.importActual)\s*\(\s*["']([^"']+)["']"""),
)
# A test that says which DOM it runs in cannot run without that package, and imports it nowhere.
WEB_ENVIRONMENT = re.compile(r"^\s*(?://|\*|/\*\*?)\s*@vitest-environment\s+(jsdom|happy-dom)\b", re.M)
CSS_IMPORTS = re.compile(r"""(?:@import\s+(?:url\()?|\bfrom\s+)["']([^"']+)["']""")
WEB_ENDINGS = ("", ".ts", ".tsx", ".d.ts", ".js", ".mjs", ".json", "/index.ts", "/index.tsx", "/index.js")

Entries = dict[str, list[str]]
FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


# The marker of a pack at the end of a line (scripts/lib/pack-markers.mjs), in the form a Markdown file takes.
# A module of the application named in a string (``-m``, ``patch``, an import by name), perhaps with what is in it.
MODULE_NAME = re.compile(r"app(\.\w+)+")
# What a list must hold, or its guide name: every Python file of a pack's application and tests, and its web tests.
TEST_OR_MODULE = re.compile(r"apps/api/(app|tests)/.*\.py|apps/web/.*\.(test|testing)\.tsx?")
UNIT_TEST = re.compile(r"(?:apps/api/)?(?:tests/)?unit/(test_\w+\.py)")
PACK_MARKER = re.compile(r"\s*<!-- pack:[a-z0-9-]+ -->\s*$")


def source_files(folder: Path, pattern: str) -> list[Path]:
    """``folder.rglob(pattern)`` without hidden files: on a volume that keeps no extended attributes, a Mac writes
    ``._name``, which is no source, beside each file it writes."""
    return [path for path in folder.rglob(pattern) if not path.name.startswith(".")]


def no_checkout(root: Path) -> str | None:
    """Why git cannot say which files ``root`` holds, or None when it can. A tree unpacked from an archive has no
    repository, and one unpacked inside another has a repository that tracks nothing of it."""
    git = shutil.which("git")
    if git is None:
        return "git is not installed"
    listed = subprocess.run([git, "ls-files", "-z"], cwd=root, capture_output=True, timeout=60)  # noqa: S603
    if listed.returncode != 0 or not listed.stdout:
        return f"git tracks no file under {root}: which files a pack owns is read from a git checkout"
    return None


def parse(block: str) -> Entries:
    """The entries of a block under their headings. Raises ValueError at the first line that is neither."""
    entries: Entries = {heading: [] for heading in HEADINGS}
    current: list[str] | None = None
    for line in block.splitlines():
        if not line.strip():
            continue
        if line.endswith(":") and line[:-1] in HEADINGS:
            current = entries[line[:-1]]
        elif current is not None and line.startswith("  ") and line[2:3].strip():
            current.append(PACK_MARKER.sub("", line[2:]).rstrip())
        else:
            raise ValueError(f"neither a heading nor an entry under one: {line!r}")
    return entries


def block_of(root: Path, guide: str) -> str | None:
    page = root / GUIDES / guide
    found = BLOCK.search(page.read_text(encoding="utf-8")) if page.is_file() else None
    return found[1] if found else None


def needed(root: Path, names: list[str], seen: set[str]) -> tuple[Entries, list[str]]:
    """What the guides a block ``needs`` bring, and theirs in turn."""
    brought: Entries = {heading: [] for heading in HEADINGS}
    problems: list[str] = []
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        block = block_of(root, name)
        if block is None:
            problems.append(f"needs {name}, which has no take block")
            continue
        entries = parse(block)
        further, more = needed(root, entries["needs"], seen)
        problems += more
        for heading in HEADINGS:
            brought[heading] += entries[heading] + further[heading]
    return brought, problems


def check(root: Path, guide: str, without: dict[str, str]) -> list[str]:
    """What is wrong with the list of one guide: nothing, for a list that can be copied as it says."""
    block = block_of(root, guide)
    if block is None:
        return [] if guide in without else ["has no take block, and is not listed with a reason"]
    if guide in without:
        return ["is listed as a page without a block, and has one"]
    if (blocks := len(BLOCK.findall((root / GUIDES / guide).read_text(encoding="utf-8")))) > 1:
        return [f"has {blocks} take blocks, and only the first would be read"]
    try:
        own = parse(block)
        brought, problems = needed(root, own["needs"], {guide})
    except ValueError as error:
        return [str(error)]
    for heading, folder in FOLDERS.items():
        for path in own[heading]:
            if not path.startswith(folder):
                problems.append(f"{path} is not under {folder}")
            elif not (root / path).is_file():
                problems.append(f"{path} does not exist")
    listed = {path for heading in FOLDERS for path in own[heading] + brought[heading]}
    problems += python_problems(root, own, brought, listed) + web_problems(root, own, brought, listed)
    return problems + rename_problems(root, listed) + wiring_problems(root, guide, listed)


def unlisted(root: Path, guide: str, owned: Iterable[str]) -> list[str]:
    """The files of the guide's pack, and the unit tests its edge cases name, that are neither in its list, nor in a
    list it needs, nor named by file (or by a pattern) under Take it elsewhere, where what stays behind is told."""
    own = parse(block_of(root, guide) or "")
    brought, _ = needed(root, own["needs"], {guide})
    listed = {path for heading in FOLDERS for path in own[heading] + brought[heading]}
    page = (root / GUIDES / guide).read_text(encoding="utf-8")
    section = SECTION.search(page)
    spans = CODE_SPAN.findall(FENCE.sub("", section[0])) if section else []
    named = [span for span in spans if span.endswith((".py", ".ts", ".tsx"))]
    cases = EDGE_CASES.search(page)
    mentioned = CODE_SPAN.findall(FENCE.sub("", cases[0])) if cases else []
    units = {f"apps/api/tests/unit/{found[1]}" for span in mentioned if (found := UNIT_TEST.match(span))}

    def left_out(path: str) -> bool:
        return path not in listed and not any(fnmatch(path, f"*/{name}") for name in named)

    mine = [path for path in sorted(owned) if TEST_OR_MODULE.fullmatch(path) and left_out(path)]
    others = [path for path in sorted(units) if path not in mine and left_out(path)]
    unnamed = "neither lists it nor names it under Take it elsewhere"
    return [f"{path} is of the pack, and the guide {unnamed}" for path in mine] + [
        f"{path} is a test of an edge case, and the guide {unnamed}" for path in others
    ]


# -- Python ----------------------------------------------------------------------------------------------------------


def distribution(requirement: str) -> str:
    found = re.match(r"[A-Za-z0-9._-]+", requirement)
    return found[0].lower().replace("_", "-") if found else ""


def package_problems(root: Path, entries: list[str]) -> list[str]:
    """A range is the project's own, so that the other app installs what these tests ran with. A package the project
    does not ask for itself, which comes with another one, is named without a range."""
    project = tomllib.loads((root / "apps/api/pyproject.toml").read_text(encoding="utf-8"))
    groups = project.get("dependency-groups", {}).values()
    wanted = [*project["project"]["dependencies"], *(r for group in groups for r in group if isinstance(r, str))]
    declared = {distribution(requirement): requirement for requirement in wanted}
    lock = tomllib.loads((root / "apps/api/uv.lock").read_text(encoding="utf-8"))
    locked = {package["name"] for package in lock["package"]}
    problems = []
    for entry in entries:
        name = distribution(entry)
        if name in declared:
            if entry != declared[name]:
                problems.append(f"the project asks for {declared[name]}, not {entry}")
        elif name not in locked:
            problems.append(f"the project has no package {entry}")
        elif entry != name:
            problems.append(f"the project asks for no range of {name}, not {entry}")
    return problems


def module_file(root: Path, parts: list[str]) -> str | None:
    stem = "apps/api/" + "/".join(parts)
    return next((path for path in (f"{stem}.py", f"{stem}/__init__.py") if (root / path).is_file()), None)


def imported(root: Path, path: str, tree: ast.AST) -> set[str]:
    """Every module an import of the file runs, wherever it stands: each package on the way, and a name that is a
    module itself."""
    package = path.removeprefix("apps/api/").split("/")[:-1]
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name.split(".") for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            base += node.module.split(".") if node.module else []
            modules = [base, *([*base, a.name] for a in node.names if module_file(root, [*base, a.name]))]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and MODULE_NAME.fullmatch(node.value):
            steps = node.value.split(".")
            # The longest beginning that is a module; a logger or a table of the database is none.
            modules = [steps[:end] for end in range(len(steps), 1, -1) if module_file(root, steps[:end])][:1]
        else:
            continue
        for parts in modules:
            names.update(".".join(parts[: end + 1]) for end in range(len(parts)))
    return names


def file_problems(
    root: Path, path: str, tree: ast.AST, listed: set[str], packages: set[str]
) -> tuple[set[str], set[str]]:
    """What the file needs that the list does not bring, and the distributions it imports."""
    problems: set[str] = set()
    used: set[str] = set()
    parts = path.removeprefix("apps/api/").split("/")
    for end in range(1, len(parts)):
        init = f"apps/api/{'/'.join(parts[:end])}/__init__.py"
        if init not in listed and (root / init).is_file():
            problems.add(f"{path} comes with {init}, which the list does not bring")
    for name in imported(root, path, tree):
        steps = name.split(".")
        top = steps[0]
        if (root / "apps/api" / top).is_dir() or (root / "apps/api" / f"{top}.py").is_file():
            file = module_file(root, steps)
            if file is None and not (root / "apps/api" / "/".join(steps)).is_dir():
                problems.add(f"{path} imports {name}, which is no file")
            elif file is not None and file not in listed:
                problems.add(f"{path} imports {file}, which the list does not bring")
        elif top not in sys.stdlib_module_names:
            used.add(DISTRIBUTIONS.get(top, top.replace("_", "-")))
            if DISTRIBUTIONS.get(top, top.replace("_", "-")) not in packages:
                problems.add(f"{path} imports {top}: the list names no package for it")
    return problems, used


TAKES_A_NAME = ("Path", "joinpath", "join", "startswith")


def bare_names(tree: ast.AST) -> Iterator[ast.expr]:
    """Where a bare ``app`` is a name: around ``/``, given to ``Path``, ``joinpath``, ``join`` or ``startswith``,
    and compared."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            yield from (node.left, *node.comparators)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            yield from (node.left, node.right)
        elif isinstance(node, ast.Call) and dotted(node.func).split(".")[-1] in TAKES_A_NAME:
            yield from node.args


def rename_problems(root: Path, listed: set[str]) -> list[str]:
    """A copy may give the package ``app`` another name (the index, "Take a feature"). The command there rewrites
    ``app.kernel`` and ``app.modules``: a listed file must not name the package in another way, as the bare prefix
    ``app.``, as a path or as a part of one. A test that filtered by ``app.`` would then pass whatever was logged."""
    problems = []
    for path in sorted(listed):
        if not (path.startswith("apps/api/") and path.endswith(".py") and (root / path).is_file()):
            continue
        parsed = ast.parse((root / path).read_text(encoding="utf-8"))
        names = {id(node) for node in bare_names(parsed)}
        for node in ast.walk(parsed):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or re.search(r"\s", node.value):
                continue
            value = node.value
            a_path = value.startswith("app/") or "/app/" in value or (value == "app" and id(node) in names)
            if a_path or value == "app.":
                said = "names the package where the rename of a copy would miss it"
                problems.append((path, node.lineno, f"{path}:{node.lineno}: {value!r} {said}"))
    return [problem for _, _, problem in sorted(problems)]


def dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute):
        return f"{dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


def fixtures(tree: ast.AST) -> Iterator[tuple[str, FunctionNode]]:
    for node in ast.walk(tree):
        if not isinstance(node, FunctionNode):
            continue
        for decorator in node.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            if dotted(call.func if call else decorator).split(".")[-1] == "fixture":
                named = [k.value for k in (call.keywords if call else []) if k.arg == "name"]
                yield (str(named[0].value) if named and isinstance(named[0], ast.Constant) else node.name), node


def parametrized(expressions: Iterable[ast.expr]) -> set[str]:
    """The argument names that ``parametrize`` fills: they are no fixtures."""
    names: set[str] = set()
    for call in (node for expression in expressions for node in ast.walk(expression) if isinstance(node, ast.Call)):
        if dotted(call.func).endswith("parametrize") and call.args:
            first = call.args[0]
            for value in first.elts if isinstance(first, ast.Tuple | ast.List) else [first]:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    names.update(part.strip() for part in value.value.split(","))
    return names


def arguments(function: FunctionNode) -> set[str]:
    """The arguments pytest fills: those without a default."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    keywords = [a for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None]
    filled = [*positional[: len(positional) - len(args.defaults)], *keywords]
    return {argument.arg for argument in filled} - {"self", "cls", "request"}


def test_problems(path: str, tree: ast.Module, harness: set[str]) -> list[str]:
    problems = []
    nodes = list(ast.walk(tree))
    if any(isinstance(node, ast.Attribute) and dotted(node).endswith("mark.db") for node in nodes):
        problems.append(f"{path} is marked db: it needs the database")
    own = dict(fixtures(tree))
    brought = {a.asname or a.name for node in nodes if isinstance(node, ast.ImportFrom) for a in node.names}
    of_the_module = [n.value for n in tree.body if isinstance(n, ast.Assign) and "pytestmark" in map(dotted, n.targets)]
    of_classes = [d for node in nodes if isinstance(node, ast.ClassDef) for d in node.decorator_list]
    everywhere = parametrized([*of_the_module, *of_classes])
    asked: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Call) and dotted(node.func).endswith(("usefixtures", "getfixturevalue")):
            asked.update(str(a.value) for a in node.args if isinstance(a, ast.Constant))
        elif isinstance(node, FunctionNode) and (node.name.startswith("test_") or node in own.values()):
            asked |= arguments(node) - parametrized(node.decorator_list) - everywhere
    for name in sorted((asked - set(own) - brought) & harness):
        problems.append(f"{path} uses the fixture {name} of a conftest.py")
    return problems


def python_problems(root: Path, own: Entries, brought: Entries, listed: set[str]) -> list[str]:
    paths = [p for p in own["files"] + own["tests"] if p.endswith(".py") and (root / p).is_file()]
    if not paths and not own["packages"]:
        return []
    problems = package_problems(root, own["packages"])
    packages = {distribution(entry) for entry in own["packages"] + brought["packages"]}
    harness = {
        name
        for conftest in (root / "apps/api/tests").rglob("conftest.py")
        if conftest.relative_to(root).as_posix() not in listed
        for name, _ in fixtures(ast.parse(conftest.read_text(encoding="utf-8")))
    }
    used: set[str] = set()
    for path in paths:
        tree = ast.parse((root / path).read_text(encoding="utf-8"), path)
        found, names = file_problems(root, path, tree, listed, packages)
        used |= names
        problems += sorted(found)
        if path in own["tests"]:
            problems += test_problems(path, tree, harness)
    unused = [entry for entry in own["packages"] if distribution(entry) not in used]
    return problems + [f"no listed file imports the package {entry}" for entry in unused]


# -- Web -------------------------------------------------------------------------------------------------------------


def without_comments(text: str) -> str:
    return WEB_COMMENTS.sub(lambda match: match[1] or "", text)


def web_file(root: Path, path: str, spec: str) -> str | None:
    if spec.startswith("@/"):
        base = "apps/web/src/" + spec.removeprefix("@/")
    else:
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    return next((base + ending for ending in WEB_ENDINGS if (root / (base + ending)).is_file()), None)


def missing_globals(source: str) -> list[str]:
    code = re.sub(STRINGS, "''", source)
    used = {name for name in WEB_GLOBALS if re.search(rf"(?<![.\w]){name}\s*[(.]", code)}
    clauses = re.findall(r"""import\s*\{([^}]*)\}\s*from\s*["']vitest["']""", source)
    named = {name.split()[0] for clause in clauses for name in clause.split(",") if name.strip()}
    return sorted(used - named)


def web_problems(root: Path, own: Entries, brought: Entries, listed: set[str]) -> list[str]:
    problems: list[str] = []
    if own["web packages"]:
        manifest = json.loads((root / "apps/web/package.json").read_text(encoding="utf-8"))
        have = {**manifest.get("dependencies", {}), **manifest.get("devDependencies", {})}
        for entry in own["web packages"]:
            name, _, version = entry.rpartition("@")
            name, version = (name, version) if name else (entry, "")
            if name not in have:
                problems.append(f"package.json has no {name}")
            elif have[name] != version:
                problems.append(f"package.json has {name}@{have[name]}, not {entry}")
    packages = {entry.rpartition("@")[0] or entry for entry in own["web packages"] + brought["web packages"]}
    used: set[str] = set()
    for path in own["web files"] + own["web tests"]:
        if not path.endswith((".ts", ".tsx", ".js", ".mjs", ".css")) or not (root / path).is_file():
            continue
        source = without_comments((root / path).read_text(encoding="utf-8"))
        patterns = (CSS_IMPORTS,) if path.endswith(".css") else WEB_IMPORTS
        found: set[str] = set()
        for spec in {spec for pattern in patterns for spec in pattern.findall(source)}:
            if spec.startswith("node:"):
                continue
            if spec.startswith((".", "@/")):
                file = web_file(root, path, spec)
                if file is None:
                    found.add(f"{path} imports {spec}, which is no file")
                elif file not in listed:
                    found.add(f"{path} imports {file}, which the list does not bring")
                continue
            name = "/".join(spec.split("/")[: 2 if spec.startswith("@") else 1])
            used.add(name)
            if name not in packages:
                found.add(f"{path} imports {name}: the list names no package for it")
        for environment in WEB_ENVIRONMENT.findall((root / path).read_text(encoding="utf-8")):
            used.add(environment)
            if environment not in packages:
                found.add(f"{path} runs in {environment}: the list names no package for it")
        problems += sorted(found)
        if path in own["web tests"] and (names := missing_globals(source)):
            spoken = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
            problems.append(f"{path} uses {spoken} without importing them from vitest")
    unused = [entry for entry in own["web packages"] if (entry.rpartition("@")[0] or entry) not in used]
    return problems + [f"no listed file imports the package {entry}" for entry in unused]


# -- What the tables say to write -------------------------------------------------------------------------------------

SECTION = re.compile(r"^## Take it elsewhere\n.*?(?=^## |\Z)", re.M | re.S)
EDGE_CASES = re.compile(r"^## Edge cases handled\n.*?(?=^## |\Z)", re.M | re.S)
FENCE = re.compile(r"^ *```.*?^ *```$", re.M | re.S)
CODE_SPAN = re.compile(r"`([^`\n]+)`")


@dataclass(frozen=True)
class Signature:
    """What a call of a function or of a class may pass."""

    positional: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()  # those passed by keyword alone
    required: frozenset[str] = frozenset()
    any_position: bool = False
    any_keyword: bool = False


@dataclass(frozen=True)
class Definition:
    """A class as its file writes it."""

    bases: tuple[str, ...]
    methods: dict[str, Signature]
    fields: tuple[tuple[str, bool], ...]  # of a dataclass, a model or a named tuple: the name, and whether required
    has_fields: bool
    passed: frozenset[str]  # what its ``__init__`` passes to ``super().__init__`` itself


def signature_of(function: FunctionNode, *, bound: bool) -> Signature:
    args = function.args
    positional = [argument.arg for argument in (*args.posonlyargs, *args.args)]
    required = positional[: len(positional) - len(args.defaults)]
    if bound:
        positional, required = positional[1:], required[1:]
    keywords = [argument.arg for argument in args.kwonlyargs]
    required += [a.arg for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None]
    return Signature(
        tuple(positional), tuple(keywords), frozenset(required), args.vararg is not None, args.kwarg is not None
    )


def definition_of(node: ast.ClassDef) -> Definition:
    decorators = [dotted(d.func if isinstance(d, ast.Call) else d).split(".")[-1] for d in node.decorator_list]
    bases = tuple(dotted(base.value if isinstance(base, ast.Subscript) else base).split(".")[-1] for base in node.bases)
    methods: dict[str, Signature] = {}
    for function in (item for item in node.body if isinstance(item, FunctionNode)):
        static = "staticmethod" in map(dotted, function.decorator_list)
        methods[function.name] = signature_of(function, bound=not static)
    fields = tuple(
        (item.target.id, item.value is None)
        for item in node.body
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
        if "ClassVar" not in ast.dump(item.annotation)
    )
    has_fields = "dataclass" in decorators or bool({"BaseModel", "NamedTuple"} & set(bases))
    passed = frozenset(
        keyword.arg
        for init in node.body
        if isinstance(init, FunctionNode) and init.name == "__init__"
        for call in ast.walk(init)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "__init__"
        for keyword in call.keywords
        if keyword.arg
    )
    return Definition(bases, methods, fields, has_fields, passed)


class Definitions:
    """The classes and functions of some files, as a call would find them by name."""

    def __init__(self, root: Path, paths: Iterable[str]) -> None:
        self.classes: dict[str, list[Definition]] = {}
        self.functions: dict[str, list[Signature]] = {}
        for path in sorted(set(paths)):
            tree = ast.parse((root / path).read_text(encoding="utf-8"), path)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    self.classes.setdefault(node.name, []).append(definition_of(node))
            for node in tree.body:
                if isinstance(node, FunctionNode):
                    self.functions.setdefault(node.name, []).append(signature_of(node, bound=False))

    def base_of(self, definition: Definition) -> Definition | None:
        return next((self.classes[base][0] for base in definition.bases if base in self.classes), None)

    def constructor(self, definition: Definition) -> Signature:
        base = self.base_of(definition)
        own = definition.methods.get("__init__")
        if own is not None:
            if not own.any_keyword or base is None:
                return own
            above = self.constructor(base)  # ``**options``, handed on to the class above
            settled = {*own.positional, *own.keywords, *definition.passed}
            more = tuple(name for name in (*above.positional, *above.keywords) if name not in settled)
            return replace(
                own,
                keywords=(*own.keywords, *more),
                required=own.required | (above.required - settled),
                any_keyword=above.any_keyword,
            )
        if definition.has_fields:
            fields = self.fields(definition)
            return Signature(tuple(fields), (), frozenset(name for name, required in fields.items() if required))
        if base is not None:
            return self.constructor(base)
        # A class of the standard library above, as an exception has one, takes what that class takes.
        unknown = bool(definition.bases)
        return Signature(any_position=unknown, any_keyword=unknown)

    def fields(self, definition: Definition) -> dict[str, bool]:
        base = self.base_of(definition)
        above = self.fields(base) if base is not None else {}
        return above | dict(definition.fields)

    def methods_of(self, name: str, method: str) -> list[Signature]:
        found = []
        for definition in self.classes.get(name, []):
            at: Definition | None = definition
            while at is not None and method not in at.methods:
                at = self.base_of(at)
            if at is not None:
                found.append(at.methods[method])
        return found

    def any_named(self, method: str) -> list[Signature]:
        of_classes = [d.methods[method] for found in self.classes.values() for d in found if method in d.methods]
        return of_classes + self.functions.get(method, [])


def code_of(span: str) -> ast.Module | None:
    """A span of a table read as Python: ``…`` stands for what is left out, and ``-> type`` for what comes back."""
    text = span.replace("\\|", "|").replace("\u2026", "...")
    text = re.sub(r"\s*->\s*[\w\[\]., |]+$", "", text)
    try:
        return ast.parse(f"_{text}" if text.startswith(".") else text)
    except SyntaxError:
        return None


def left_out(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def refusal(signature: Signature, call: ast.Call, name: str) -> str | None:
    """Why the call would not run, if it would not. An argument written ``…`` says that there are more."""
    given = [argument for argument in call.args if not left_out(argument)]
    if len(given) > len(signature.positional) and not signature.any_position:
        return f"{name} takes {len(signature.positional)} arguments by position, not {len(given)}"
    taken = set(signature.positional[: len(given)])
    named = [keyword.arg for keyword in call.keywords if keyword.arg]
    for keyword in named:
        if keyword not in (*signature.positional, *signature.keywords) and not signature.any_keyword:
            return f"{name} takes no {keyword}"
        if keyword in taken:
            return f"{name} takes {keyword} twice"
    open_ended = len(given) < len(call.args) or any(isinstance(a, ast.Starred) for a in call.args)
    if open_ended or any(keyword.arg is None for keyword in call.keywords):
        return None
    wanted = [n for n in (*signature.positional, *signature.keywords) if n in signature.required]
    missing = [n for n in wanted if n not in taken and n not in named]
    return f"{name} also needs {', '.join(missing)}" if missing else None


def call_problem(definitions: Definitions, call: ast.Call, made: dict[str, str]) -> str | None:
    """``made`` says of which class a name of the tables is, from where a table made it."""
    func = call.func
    if isinstance(func, ast.Name):
        name = func.id
        candidates = [definitions.constructor(d) for d in definitions.classes.get(name, [])]
        candidates += definitions.functions.get(name, [])
        if not candidates and hasattr(builtins, name):
            return None
        candidates = candidates or definitions.any_named(name)  # a method, named after the object that has it
    elif isinstance(func, ast.Attribute):
        name, owner = func.attr, func.value
        if isinstance(owner, ast.Name) and owner.id == "app":
            return None  # a function of the database, whose schema is called ``app`` too
        of = owner.func if isinstance(owner, ast.Call) else owner
        written = of.id if isinstance(of, ast.Name) else ""
        known = made.get(written, written) if isinstance(owner, ast.Name) else written
        if known in definitions.classes:
            candidates = definitions.methods_of(known, name)
            if not candidates:
                return f"{known} takes no call {name}"
        else:
            candidates = definitions.any_named(name)
    else:
        return None
    if not candidates:
        return f"nothing of this pack or of a listed file is {name}"
    refusals = [refusal(signature, call, name) for signature in candidates]
    return None if None in refusals else refusals[0]


def wiring_problems(root: Path, guide: str, listed: set[str]) -> list[str]:
    """Each call written under "Take it elsewhere" is one the pack or a listed file has, with arguments it takes."""
    section = SECTION.search((root / GUIDES / guide).read_text(encoding="utf-8"))
    if section is None:
        return []
    spans = [(span, code_of(span)) for span in CODE_SPAN.findall(FENCE.sub("", section[0]))]
    pack = root / "apps/api/app/modules" / guide.removesuffix(".md").replace("-", "_")
    paths = [path.relative_to(root).as_posix() for path in source_files(pack, "*.py")]
    paths += [path for path in listed if path.startswith("apps/api/") and (root / path).is_file()]
    definitions = Definitions(root, paths)
    made = {
        target.id: node.value.func.id
        for _, code in spans
        if code is not None
        for node in ast.walk(code)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
        for target in node.targets
        if isinstance(target, ast.Name) and node.value.func.id in definitions.classes
    }
    problems: dict[str, None] = {}  # each once, in the order written
    for span, code in spans:
        if code is None:
            if re.search(r"\w\(", span):
                problems[f"`{span}`: is not read as Python"] = None
            continue
        for call in (node for node in ast.walk(code) if isinstance(node, ast.Call)):
            if found := call_problem(definitions, call, made):
                problems[f"`{span}`: {found}"] = None
    return list(problems)
