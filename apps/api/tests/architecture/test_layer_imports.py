"""Layers import an allowlist of third-party packages and kernel modules (ARCH-01, ARCH-04).

Import-linter (``pyproject.toml``) forbids named SDKs and frameworks in the domain, the use cases
and the ports. A deny-list cannot know the next SDK an adopter adds: ``requests``, ``boto3``,
``redis`` or a new provider's client in a service would pass every contract. This test names what
each layer *may* import instead, so anything else, including a package nobody has heard of yet,
fails CI. It reads the kernel-core list from the import-linter contract, so there is one list.

A violation is fixed by moving the use of the package into the module's ``adapters`` (the layers
there may import anything) behind a port. For a utility that is not a vendor SDK, add it to the
layer's allowlist below, in the same change, and say why in the review.

The files those allowlists leave out (``module``, ``api``, ``adapters``, ``settings``) keep the rest of
the module anatomy table in ``docs/architecture.md``, which no contract enforces: the ``layers``
contract lets a layer import every layer below it. Adapters import their module's ports and domain
and no other part of it, so never the service. Settings import kernel config (``config`` and
``reservations`` of ``app.kernel.infrastructure``) and nothing else of the kernel or of their module.
And no module file imports the composition root: ``app.settings`` composes every module's settings,
so a module that imported it could read the others'.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import grimp

API_DIR = Path(__file__).resolve().parents[2]
STDLIB = frozenset(sys.stdlib_module_names) | {"typing_extensions"}


def _kernel_core() -> tuple[str, ...]:
    """The framework-free kernel modules, from the import-linter contract that forbids frameworks there."""
    contracts = tomllib.loads((API_DIR / "pyproject.toml").read_text())["tool"]["importlinter"]["contracts"]
    [contract] = [c for c in contracts if c["name"] == "Kernel core is framework-free"]
    return tuple(contract["source_modules"])


KERNEL_CORE = _kernel_core()


def _within(module: str, packages: tuple[str, ...]) -> bool:
    return any(module == p or module.startswith(f"{p}.") for p in packages)


@dataclass(frozen=True)
class Layer:
    name: str
    # Packages beyond the standard library.
    third_party: frozenset[str] = frozenset()
    # Kernel modules beyond the kernel core.
    kernel: tuple[str, ...] = ()


# ``idna`` is no vendor's SDK: it is how a browser looks up a host name that is not ASCII (``app.kernel.web_address``).
KERNEL = Layer("kernel core", third_party=frozenset({"idna"}))
DOMAIN = Layer("domain")
# What ports, services and probes may import of the kernel besides its core.
USE_CASE_KERNEL: tuple[str, ...] = ()
USE_CASE_KERNEL += ("app.kernel.model_tools",)  # pack:assistant
USE_CASES = Layer("ports, services and probes", third_party=frozenset({"pydantic"}), kernel=USE_CASE_KERNEL)
# ``pydantic_core`` is pydantic's own core, no vendor's SDK: a validator raises its ``PydanticCustomError`` to say a
# rule in its own words, without the prefix the library puts before a ``ValueError``'s.
ROUTES = Layer(
    "routes",
    third_party=frozenset({"anyio", "fastapi", "pydantic", "pydantic_core", "starlette"}),
    kernel=("app.kernel.http", "app.kernel.request_context"),
)
# pack:assistant:start
TOOLS = Layer(
    "tools",
    third_party=frozenset({"pydantic"}),
    kernel=("app.kernel.model_tools", "app.kernel.http.schemas"),
)
# pack:assistant:end
MODULE_LAYERS = {
    "domain": DOMAIN,
    "ports": USE_CASES,
    "service": USE_CASES,
    "probe": USE_CASES,
    "routes": ROUTES,
    "tools": TOOLS,  # pack:assistant
}


def layer_of(module: str) -> Layer | None:
    if _within(module, KERNEL_CORE):
        return KERNEL
    parts = module.split(".")
    if len(parts) >= 4 and parts[:2] == ["app", "modules"]:
        return MODULE_LAYERS.get(parts[3])
    return None


def violations(graph: grimp.ImportGraph) -> list[str]:
    found = []
    for importer in sorted(graph.modules):
        layer = layer_of(importer)
        if layer is None:
            continue
        for imported in sorted(graph.find_modules_directly_imported_by(importer)):
            top = imported.split(".")[0]
            if top == "app":
                # Other modules are reached through their api (test_modules.py); the kernel only as allowed.
                ok = imported.startswith("app.modules.") or _within(imported, (*KERNEL_CORE, *layer.kernel))
                what = "kernel or application module outside this layer's allowance"
            else:
                ok = top in STDLIB or top in layer.third_party
                what = "third-party package outside this layer's allowlist"
            if not ok:
                found.append(f"{importer} ({layer.name}) imports {imported}: {what}")
    return found


def test_layers_import_only_what_they_are_allowed_to() -> None:
    graph = grimp.build_graph("app", include_external_packages=True)
    assert violations(graph) == [], (
        "Move the use of the package into the module's adapters behind a port. For a utility that is "
        "not a vendor SDK, add it to the layer's allowlist in tests/architecture/test_layer_imports.py."
    )


def test_the_real_graph_has_modules_in_every_layer() -> None:
    """Guards the check against matching nothing, for example after a rename of the layer files."""
    graph = grimp.build_graph("app", include_external_packages=True)
    layers = {layer_of(m) for m in graph.modules}
    assert {KERNEL, DOMAIN, USE_CASES, ROUTES} <= layers
    assert TOOLS in layers  # pack:assistant


@dataclass(frozen=True)
class Part:
    """What a module file outside the layers above may import of the application (other modules: their ``api``)."""

    name: str
    # The parts of its own module it may import; ``None`` leaves them to the ``layers`` contract.
    own: frozenset[str] | None = None
    # The kernel modules it may import; ``None`` for the whole kernel.
    kernel: tuple[str, ...] | None = None


PARTS = {
    "module": Part("wiring"),
    "api": Part("public API"),
    "adapters": Part("adapters", own=frozenset({"adapters", "ports", "domain"})),
    "settings": Part(
        "settings",
        own=frozenset({"settings"}),
        kernel=("app.kernel.infrastructure.config", "app.kernel.infrastructure.reservations"),
    ),
}


def in_composition_root(module: str) -> bool:
    """``app.settings``, ``app.bootstrap``, ``app.cli``, ``app.doctor``: what ``app`` holds beside the kernel and modules."""
    parts = module.split(".")
    return len(parts) >= 2 and parts[0] == "app" and parts[1] not in ("kernel", "modules")


def part_violations(graph: grimp.ImportGraph) -> list[str]:
    found = []
    for importer in sorted(graph.modules):
        where = importer.split(".")
        if len(where) < 4 or where[:2] != ["app", "modules"] or where[3] not in PARTS:
            continue
        part = PARTS[where[3]]
        for imported in sorted(graph.find_modules_directly_imported_by(importer)):
            target = imported.split(".")
            if in_composition_root(imported):
                what = "the composition root, which no module file imports"
            elif target[:3] == where[:3] and len(target) >= 4:
                if part.own is None or target[3] in part.own:
                    continue
                what = "a part of its own module outside this file's allowance"
            elif target[:2] == ["app", "kernel"]:
                if part.kernel is None or _within(imported, part.kernel):
                    continue
                what = "kernel module outside this file's allowance"
            else:
                continue  # a package, or another module (through its api: test_modules.py)
            found.append(f"{importer} ({part.name}) imports {imported}: {what}")
    return found


def test_module_files_outside_the_layers_import_only_what_the_anatomy_allows() -> None:
    graph = grimp.build_graph("app", include_external_packages=True)
    assert part_violations(graph) == [], (
        "See docs/architecture.md, Module anatomy: adapters reach their module through its ports and domain, "
        "settings through kernel config only, and no module file imports app.settings, app.bootstrap, app.cli "
        "or app.doctor."
    )


def test_the_real_graph_has_every_part_and_a_composition_root() -> None:
    """Guards the check against matching nothing, for example after a rename of the module files."""
    graph = grimp.build_graph("app", include_external_packages=True)
    parts = {m.split(".")[3] for m in graph.modules if m.startswith("app.modules.") and m.count(".") >= 3}
    assert set(PARTS) <= parts
    root = {m for m in graph.modules if in_composition_root(m)}
    assert {"app.settings", "app.bootstrap", "app.cli", "app.doctor"} <= root
    assert not any(in_composition_root(m) for m in ("app", "app.kernel.wiring", "app.modules.projects.module"))


def synthetic(*imports: tuple[str, str]) -> grimp.ImportGraph:
    graph = grimp.ImportGraph()
    for importer, imported in imports:
        graph.add_import(importer=importer, imported=imported)
    return graph


def test_the_check_flags_a_package_or_kernel_module_outside_the_allowance() -> None:
    graph = synthetic(
        ("app.modules.notes.service", "requests"),
        ("app.modules.notes.domain", "pydantic"),
        ("app.modules.notes.probe", "boto3"),
        ("app.modules.notes.routes", "redis"),
        ("app.kernel.tenancy", "aiohttp"),
        ("app.kernel.application.outbox", "app.kernel.infrastructure.db"),
        ("app.modules.notes.service", "app.kernel.request_context"),
        ("app.modules.notes.service", "app.settings"),
        ("app.modules.notes.ports", "app.kernel.http.auth"),
        ("app.modules.notes.routes", "app.bootstrap"),
    )
    flagged = {line.split(": ")[0] for line in violations(graph)}
    assert flagged == {
        "app.modules.notes.service (ports, services and probes) imports requests",
        "app.modules.notes.domain (domain) imports pydantic",
        "app.modules.notes.probe (ports, services and probes) imports boto3",
        "app.modules.notes.routes (routes) imports redis",
        "app.kernel.tenancy (kernel core) imports aiohttp",
        "app.kernel.application.outbox (kernel core) imports app.kernel.infrastructure.db",
        "app.modules.notes.service (ports, services and probes) imports app.kernel.request_context",
        "app.modules.notes.service (ports, services and probes) imports app.settings",
        "app.modules.notes.ports (ports, services and probes) imports app.kernel.http.auth",
        "app.modules.notes.routes (routes) imports app.bootstrap",
    }


def test_the_check_allows_what_the_layers_need() -> None:
    graph = synthetic(
        ("app.modules.notes.ports", "pydantic"),
        ("app.modules.notes.service", "app.modules.notes.ports"),
        ("app.modules.notes.service", "app.kernel.errors"),
        ("app.modules.notes.service", "app.modules.identity.api"),
        ("app.modules.notes.service", "dataclasses"),
        ("app.modules.notes.service", "typing_extensions"),
        ("app.modules.notes.domain", "dataclasses"),
        ("app.modules.notes.routes", "fastapi"),
        ("app.modules.notes.routes", "app.kernel.http.auth"),
        ("app.modules.notes.routes", "app.kernel.request_context"),
        ("app.modules.notes.adapters", "requests"),  # adapters may use any SDK
        ("app.kernel.tenancy", "app.kernel.errors"),
        ("app.kernel.application.rate_limit", "uuid"),
        ("app.kernel.infrastructure.db", "psycopg"),  # infrastructure is not kernel core
    )
    assert violations(graph) == []


def test_the_check_flags_a_module_file_that_imports_past_the_anatomy() -> None:
    graph = synthetic(
        # Each passed all eight import-linter contracts and the other architecture tests.
        ("app.modules.projects.adapters", "app.modules.projects.service"),
        ("app.modules.identity.settings", "app.modules.identity.domain"),
        ("app.modules.projects.module", "app.settings"),
        # The rest of the same rules.
        ("app.modules.notes.adapters.vendor", "app.modules.notes.routes"),
        ("app.modules.notes.adapters", "app.modules.notes.probe"),
        ("app.modules.notes.adapters", "app.modules.notes.settings"),
        ("app.modules.notes.adapters", "app.modules.notes.module"),
        ("app.modules.notes.settings", "app.kernel.errors"),
        ("app.modules.notes.settings", "app.kernel.infrastructure.db"),
        ("app.modules.notes.settings", "app.modules.notes.ports"),
        ("app.modules.notes.api", "app.bootstrap"),
        ("app.modules.notes.adapters", "app.cli"),
        ("app.modules.notes.settings", "app.doctor"),
    )
    flagged = {line.split(": ")[0] for line in part_violations(graph)}
    assert flagged == {
        "app.modules.projects.adapters (adapters) imports app.modules.projects.service",
        "app.modules.identity.settings (settings) imports app.modules.identity.domain",
        "app.modules.projects.module (wiring) imports app.settings",
        "app.modules.notes.adapters.vendor (adapters) imports app.modules.notes.routes",
        "app.modules.notes.adapters (adapters) imports app.modules.notes.probe",
        "app.modules.notes.adapters (adapters) imports app.modules.notes.settings",
        "app.modules.notes.adapters (adapters) imports app.modules.notes.module",
        "app.modules.notes.settings (settings) imports app.kernel.errors",
        "app.modules.notes.settings (settings) imports app.kernel.infrastructure.db",
        "app.modules.notes.settings (settings) imports app.modules.notes.ports",
        "app.modules.notes.api (public API) imports app.bootstrap",
        "app.modules.notes.adapters (adapters) imports app.cli",
        "app.modules.notes.settings (settings) imports app.doctor",
    }


def test_the_check_allows_what_the_module_files_need() -> None:
    graph = synthetic(
        ("app.modules.notes.adapters", "app.modules.notes.ports"),
        ("app.modules.notes.adapters", "app.modules.notes.domain"),
        ("app.modules.notes.adapters", "app.kernel.infrastructure.tenant_sql"),
        ("app.modules.notes.adapters", "psycopg"),
        ("app.modules.notes.adapters.setup", "app.modules.notes.adapters.vendor"),
        ("app.modules.notes.settings", "app.kernel.infrastructure.config"),
        ("app.modules.notes.settings", "app.kernel.infrastructure.reservations"),
        ("app.modules.notes.settings", "pydantic"),
        ("app.modules.notes.module", "app.modules.notes.service"),
        ("app.modules.notes.module", "app.modules.notes.adapters"),
        ("app.modules.notes.module", "app.modules.notes.settings"),
        ("app.modules.notes.module", "app.kernel.wiring"),
        ("app.modules.notes.module", "app.modules.identity.api"),
        ("app.modules.notes.api", "app.modules.notes.service"),
        ("app.modules.notes.api", "app.modules.notes.domain"),
    )
    assert part_violations(graph) == []
