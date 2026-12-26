#!/usr/bin/env python3
"""Checks what `vercel build` made of the root vercel.json (CI job `deploy-config`, `pnpm test:vercel-build`).

Local packaging evidence only: it says nothing about a deployment, the platform router, or the platform's own build
machines. It asserts that the build output declares both services, routes /api/v1/* and every committed cron path
to the API before the web catch-all, schedules exactly the registered jobs, puts the API function in the configured
region, and that the API bundle is a Python 3.12 x86-64 Linux package without tests, within the documented size.
It also asserts that the web service's build runs the bundle secret scan (scripts/check-bundle-secrets.mjs, ENV-07)
after the web app's own build, so that a hit fails the build, and that the scan passed inside this `vercel build`
having compared at least one value (its line in the build's log).

    python scripts/check_vercel_build.py check --root <export> --output <export>/.vercel/output \
        --build-log <the output of that vercel build> [--api-dir <dir>]
    python scripts/check_vercel_build.py self-test      # fails on planted trees: a tests/ file, a Mach-O library, ...

Run it with an interpreter that has the API's runtime dependencies (the job registry is read from the API package).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BUNDLE_LIMIT_MB = 500  # https://vercel.com/docs/functions/limitations (uncompressed Python bundle)
API_RUNTIME = "python3.12"
VERCEL_REGIONS = {
    "arn1", "bom1", "cdg1", "cle1", "cpt1", "dub1", "fra1", "gru1", "hkg1", "hnd1",
    "iad1", "icn1", "kix1", "lhr1", "pdx1", "sfo1", "sin1", "syd1", "yul1",
}  # fmt: skip
# Request paths and the service that must answer them. ``check`` adds every committed cron path, which the API answers.
ROUTING_CASES = {
    "/api/v1/health": "api",
    "/api/v1/jobs/drain-outbox": "api",
    "/": "web",
    "/dashboard": "web",
    "/api/other": "web",
}

# The bundle secret scan (ENV-07), which the web service's build runs after the web app's own build.
BUNDLE_SCAN = "scripts/check-bundle-secrets.mjs"
# The steps that run the web app's own build: its package script, or Next.js's build itself.
_WEB_BUILD_STEPS = frozenset({("pnpm", "run", "build"), ("pnpm", "build"), ("next", "build")})
# The options it may run with there. Its --self-test scans planted trees, not the build, so it is not one of them.
_SCAN_OPTIONS = frozenset({"--require-values"})
# What would let a failed step pass, or run one in the background, between the steps the build command joins with &&.
_UNCHAINED = re.compile(r"[;|&`\n]|\$\(")
# The line the scan prints when it passes, with the number of server-only values it compared.
_SCAN_PASSED = re.compile(r"No server-only values \((\d+) checked\) or secret-shaped strings found")

_ELF_MACHINES = {3: "x86", 40: "arm", 62: "x86_64", 183: "aarch64"}
_MACHO_MAGICS = {
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"\xce\xfa\xed\xfe",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
}


@dataclass
class Checks:
    items: list[dict[str, Any]] = field(default_factory=list)

    def add(self, name: str, ok: bool, **detail: Any) -> None:
        self.items.append({"name": name, "ok": bool(ok), **detail})

    @property
    def failed(self) -> list[dict[str, Any]]:
        return [c for c in self.items if not c["ok"]]


def header_platform(head: bytes) -> str:
    """Classify a native binary by its first 20 bytes: ``linux-x86_64``, ``elf-<arch>``, ``macos``, or ``unknown``."""
    if head[:4] == b"\x7fELF" and len(head) >= 20:
        machine = int.from_bytes(head[18:20], "little" if head[5] == 1 else "big")
        if machine == 62 and head[4] == 2:  # EM_X86_64, ELFCLASS64
            return "linux-x86_64"
        return f"elf-{_ELF_MACHINES.get(machine, f'machine-{machine}')}-{32 if head[4] == 1 else 64}bit"
    if head[:4] in _MACHO_MAGICS:
        return "macos"
    return "unknown"


def binary_platform(path: Path) -> str:
    with path.open("rb") as f:
        return header_platform(f.read(20))


def registered_jobs(api_dir: Path) -> dict[str, str]:
    """The API's job registry as Vercel Cron paths and schedules. Builds the app without contacting any service."""
    sys.path.insert(0, str(api_dir))
    from app.bootstrap import build_container
    from app.modules.billing.adapters.fakes import InMemoryBillingProvider  # pack:stripe
    from app.settings import load_settings

    settings = load_settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql://unused:unused@127.0.0.1:1/unused",
        billing_mode="mock",  # pack:stripe
        stripe_price_pro_monthly="price_placeholder_monthly",  # pack:stripe
        stripe_price_pro_yearly="price_placeholder_yearly",  # pack:stripe
        llm_mode="mock",  # pack:llm
        websearch_mode="mock",  # pack:websearch
        email_mode="mock",  # pack:resend
        scrape_mode="mock",  # pack:scrape
        connectors_mode="mock",  # pack:connectors
        files_mode="mock",  # pack:files
        outgoing_webhooks_mode="mock",  # pack:outgoing-webhooks
        rerank_mode="mock",  # pack:rerank
        ocr_mode="mock",  # pack:ocr
        scholar_mode="mock",  # pack:scholar
    )
    container = build_container(
        settings,
        billing_provider=InMemoryBillingProvider(),  # pack:stripe
    )
    try:
        return {f"/api/v1/jobs/{job.name}": job.schedule for job in container.kernel.jobs.all()}
    finally:
        container.close()


def _first_service(routes: list[dict[str, Any]], path: str) -> str | None:
    """The service the first matching top-level route sends ``path`` to (the table is evaluated in order)."""
    for route in routes:
        destination = route.get("destination")
        if "src" in route and isinstance(destination, dict) and re.match(route["src"], path):
            return str(destination.get("service"))
    return None


def build_runs_scan(root: Path, service: dict[str, Any]) -> bool:
    """Whether a service's build command runs the bundle secret scan last, on what the steps before it built.

    The build machine runs the command with ``sh -c``. Every step is joined by ``&&``, so a failed build fails without
    being scanned and a hit fails the build; one of the steps before the scan is the web app's own build
    (``_WEB_BUILD_STEPS``); the scan is the last step, so nothing changes the output after it; and it is the
    repository's own script, resolved from the service's root.
    """
    command = service.get("buildCommand")
    if not isinstance(command, str):
        return False
    steps = [step.strip() for step in command.split("&&")]
    if not all(steps) or any(_UNCHAINED.search(step) for step in steps):
        return False
    # A step before the last builds the web app, so there are at least two.
    if not any(tuple(step.split()) in _WEB_BUILD_STEPS for step in steps[:-1]):
        return False
    words = steps[-1].split()
    if len(words) < 2 or words[0] != "node" or not set(words[2:]) <= _SCAN_OPTIONS:
        return False
    script = (root / str(service.get("root", ".")) / words[1]).resolve()
    return script == (root / BUNDLE_SCAN).resolve() and script.is_file()


def check(
    root: Path,
    output: Path,
    registered: dict[str, str],
    bundle_limit_mb: float = BUNDLE_LIMIT_MB,
    *,
    build_log: str,
) -> Checks:
    checks = Checks()
    committed = json.loads((root / "vercel.json").read_text())
    config = json.loads((output / "config.json").read_text())

    services = {s.get("name"): s for s in config.get("services", [])}
    checks.add("both_services_declared", set(services) == {"web", "api"}, services=sorted(map(str, services)))
    api = services.get("api", {})
    checks.add("api_service_is_python", api.get("runtime") == "python" and api.get("entrypoint") == "index.py")

    # ROUTING_CASES names one cron path; a rewrite ahead of the API's could send any other to the web service,
    # where its job would never run.
    cases = {**ROUTING_CASES, **{cron["path"]: "api" for cron in committed.get("crons", [])}}
    routing = {path: _first_service(config.get("routes", []), path) for path in cases}
    checks.add("routing_order", routing == cases, got=routing, expected=cases)

    scheduled = {c.get("path"): c.get("schedule") for c in config.get("crons", [])}
    committed_crons = {c["path"]: c["schedule"] for c in committed.get("crons", [])}
    checks.add(
        "crons_declared_as_committed",
        bool(scheduled) and len(scheduled) == len(config.get("crons", [])) and scheduled == committed_crons,
        built=sorted(map(str, scheduled)),
        committed=sorted(committed_crons),
    )
    checks.add(
        "crons_match_job_registry",
        bool(registered) and scheduled == registered,
        missing=sorted(registered.keys() - scheduled.keys()),
        unknown=sorted(map(str, scheduled.keys() - registered.keys())),
        schedule_differs=sorted(k for k in scheduled.keys() & registered.keys() if scheduled[k] != registered[k]),
    )

    funcs = [p for p in (output / "services" / "api" / "functions").glob("*.func") if p.is_dir()]
    checks.add("one_api_function", len(funcs) == 1, found=sorted(p.name for p in funcs))
    checks.add("web_service_built", (output / "services" / "web" / "config.json").is_file())
    web = committed.get("services", {}).get("web", {})
    checks.add("web_build_runs_bundle_scan", build_runs_scan(root, web), buildCommand=web.get("buildCommand"))
    # A scan that compared nothing checked only the secret-shaped patterns: the build had no values to look for.
    compared = [int(n) for n in _SCAN_PASSED.findall(build_log)]
    checks.add("bundle_scan_passed_in_build", bool(compared) and min(compared) > 0, values_compared=compared)
    if len(funcs) != 1:
        return checks
    vc = json.loads((funcs[0] / ".vc-config.json").read_text())
    mapping: dict[str, str] = vc.get("filePathMap", {})

    wanted = committed.get("services", {}).get("api", {}).get("functions", {}).get("index.py", {}).get("regions")
    got = vc.get("regions")
    checks.add(
        "api_function_region",
        isinstance(wanted, list) and len(wanted) == 1 and wanted == got and set(wanted) <= VERCEL_REGIONS,
        committed=wanted,
        built=got,
    )
    checks.add("api_runtime", vc.get("runtime") == API_RUNTIME, runtime=vc.get("runtime"), expected=API_RUNTIME)
    checks.add("api_architecture", vc.get("architecture") == "x86_64", architecture=vc.get("architecture"))

    unwanted = ("tests/", ".venv/", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/")
    included = sorted(k for k in mapping if k.startswith(unwanted))
    checks.add("no_test_files_or_caches", not included, files=len(included), examples=included[:5])

    total = 0
    platforms: dict[str, str] = {}
    for dest, src in mapping.items():
        source = root / src
        total += source.stat().st_size
        if dest.endswith(".so") or ".so." in dest:
            platforms[dest] = binary_platform(source)
    for extra in funcs[0].iterdir():
        if extra.is_file() and extra.name != ".vc-config.json":
            total += extra.stat().st_size
    offending = sorted(k for k, v in platforms.items() if v != "linux-x86_64")
    checks.add(
        "native_libraries_linux_x86_64",
        not offending and not [k for k in mapping if "darwin" in k or "macosx" in k],
        libraries=len(platforms),
        offending=offending[:20],
    )
    checks.add(
        "within_bundle_limit",
        total < bundle_limit_mb * 1_000_000,
        uncompressed_mib=round(total / 1_048_576, 1),
        limit_mb=bundle_limit_mb,
    )
    return checks


# -- self-test ----------------------------------------------------------------

_ELF_X86_64 = b"\x7fELF\x02\x01\x01" + bytes(11) + (62).to_bytes(2, "little") + bytes(4)
_MACHO_ARM64 = b"\xcf\xfa\xed\xfe" + bytes(16)
_CRONS = {"/api/v1/jobs/a": "0 1 * * *", "/api/v1/jobs/b": "0 2 * * *"}


def _write(path: Path, content: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


# The web service's build commands the self-test plants: the committed one, then ways of getting it wrong. The plants
# after the first six break one rule of build_runs_scan each and no other, so that each rule is shown to be needed
# (with ``scan_missing``, which plants the committed command in a tree without the scan).
_WEB_BUILDS = {
    None: "pnpm run build && node ../../scripts/check-bundle-secrets.mjs",
    "scan_before_build": "node ../../scripts/check-bundle-secrets.mjs && pnpm run build",
    "scan_without_build": "node ../../scripts/check-bundle-secrets.mjs",
    "scan_not_chained": "pnpm run build; node ../../scripts/check-bundle-secrets.mjs",
    "build_failure_ignored": "pnpm run build || true && node ../../scripts/check-bundle-secrets.mjs",
    "scan_failure_ignored": "pnpm run build && node ../../scripts/check-bundle-secrets.mjs || true",
    "scan_elsewhere": "pnpm run build && node ../scripts/check-bundle-secrets.mjs",
    # A step between the build and the scan that lets the scan run, and the build pass, after a step failed, or while
    # a step still runs: one per mark of _UNCHAINED.
    "step_failure_ignored": "pnpm run build && pnpm run lint || true && node ../../scripts/check-bundle-secrets.mjs",
    "step_after_semicolon": "pnpm run build && pnpm run lint; true && node ../../scripts/check-bundle-secrets.mjs",
    "step_after_newline": "pnpm run build && pnpm run lint\ntrue && node ../../scripts/check-bundle-secrets.mjs",
    "step_in_background": "pnpm run build && pnpm run lint & wait && node ../../scripts/check-bundle-secrets.mjs",
    "step_substituted": "pnpm run build && echo $(pnpm run lint) && node ../../scripts/check-bundle-secrets.mjs",
    "step_backquoted": "pnpm run build && echo `pnpm run lint` && node ../../scripts/check-bundle-secrets.mjs",
    "step_empty": "pnpm run build && && node ../../scripts/check-bundle-secrets.mjs",
    "scan_after_another_step": "pnpm run lint && node ../../scripts/check-bundle-secrets.mjs",
    "scan_not_run": "pnpm run build && cat ../../scripts/check-bundle-secrets.mjs",
    "scan_without_script": "pnpm run build && node",
    "scan_self_test_only": "pnpm run build && node ../../scripts/check-bundle-secrets.mjs --self-test",
    "another_script": "pnpm run build && node ../../scripts/other-check.mjs",
}
_SCAN_PASSED_LINE = (
    "No server-only values (12 checked) or secret-shaped strings found in the browser bundle or prerendered pages."
)


def _plant(tmp: Path, mutation: str | None) -> tuple[Path, Path, str]:
    """A minimal export, its build output and the build's log; ``mutation`` plants one defect."""
    root, output = tmp / "root", tmp / "root" / ".vercel" / "output"
    crons = dict(_CRONS)
    if mutation == "missing_cron":
        crons.pop("/api/v1/jobs/b")
    if mutation == "extra_cron":
        crons["/api/v1/jobs/c"] = "0 3 * * *"
    region = "fra1" if mutation == "wrong_region" else "iad1"
    web: dict[str, Any] = {"root": "apps/web"}
    if mutation != "no_bundle_scan":
        web["buildCommand"] = _WEB_BUILDS.get(mutation, _WEB_BUILDS[None])
    _write(
        root / "vercel.json",
        json.dumps(
            {
                "services": {"web": web, "api": {"functions": {"index.py": {"regions": ["iad1"]}}}},
                "crons": [{"path": p, "schedule": s} for p, s in _CRONS.items()],
            }
        ),
    )
    _write(root / "apps" / "web" / "package.json", json.dumps({"scripts": {"build": "next build"}}))
    if mutation != "scan_missing":
        _write(root / "scripts" / "check-bundle-secrets.mjs", "")
    _write(root / "scripts" / "other-check.mjs", "")
    log = f'Running "{web.get("buildCommand")}"\n'
    if mutation in ("scan_compared_nothing", "scan_compared_nothing_once"):
        log += _SCAN_PASSED_LINE.replace("(12 checked)", "(0 checked)") + "\n"
    if mutation not in ("scan_not_in_log", "scan_compared_nothing"):
        log += _SCAN_PASSED_LINE + "\n"
    api_route = {"src": "^/api/v1(?:/(.*))$", "destination": {"service": "api", "type": "service"}}
    web_route = {"src": "^(?:/(.*))$", "destination": {"service": "web", "type": "service"}}
    routes = (
        [{"handle": "filesystem"}, web_route, api_route] if mutation == "swapped_routes" else [api_route, web_route]
    )
    if mutation == "cron_to_web":  # one cron path sent to the web service by a rewrite ahead of the API's
        routes.insert(0, {"src": "^/api/v1/jobs/b$", "destination": {"service": "web", "type": "service"}})
    names = ["web"] if mutation == "one_service" else ["web", "api"]
    api_service = {"name": "api", "runtime": "python", "entrypoint": "index.py"}
    if mutation == "api_not_python":
        api_service["runtime"] = "node"
    if mutation == "api_entrypoint_moved":
        api_service["entrypoint"] = "main.py"
    _write(
        output / "config.json",
        json.dumps(
            {
                "routes": routes,
                "crons": [{"path": p, "schedule": s} for p, s in crons.items()],
                "services": [api_service if n == "api" else {"name": n} for n in names],
            }
        ),
    )
    if mutation != "web_not_built":
        _write(output / "services" / "web" / "config.json", "{}")
    files = {"index.py": b"app = None\n", "app/__init__.py": b"", "_vendor/fastapi/__init__.py": b""}
    files["_vendor/pydantic_core/_core.cpython-312-x86_64-linux-gnu.so"] = (
        _MACHO_ARM64 if mutation == "macho" else _ELF_X86_64
    )
    if mutation == "tests_file":
        files["tests/test_x.py"] = b"def test_x(): ...\n"
    if mutation == "cache_file":
        files[".pytest_cache/README.md"] = b"cache\n"
    mapping = {}
    for dest, content in files.items():
        _write(root / "src" / dest, content)
        mapping[dest] = f"src/{dest}"
    functions = output / "services" / "api" / "functions"
    vc: dict[str, Any] = {
        "runtime": "python3.11" if mutation == "python311" else "python3.12",
        "architecture": "arm64" if mutation == "arm64" else "x86_64",
        "regions": [region],
        "filePathMap": mapping,
    }
    if mutation != "no_function":
        _write(functions / "python.func" / ".vc-config.json", json.dumps(vc))
    if mutation == "two_functions":
        _write(functions / "other.func" / ".vc-config.json", json.dumps(vc))
    return root, output, log


def self_test() -> None:
    expected = {
        "tests_file": "no_test_files_or_caches",
        "cache_file": "no_test_files_or_caches",
        "macho": "native_libraries_linux_x86_64",
        "missing_cron": "crons_declared_as_committed",
        "extra_cron": "crons_declared_as_committed",
        "wrong_region": "api_function_region",
        "swapped_routes": "routing_order",
        "one_service": "both_services_declared",
        "python311": "api_runtime",
        "arm64": "api_architecture",
        "cron_to_web": "routing_order",
        "api_not_python": "api_service_is_python",
        "api_entrypoint_moved": "api_service_is_python",
        "no_function": "one_api_function",
        "two_functions": "one_api_function",
        "web_not_built": "web_service_built",
        "no_bundle_scan": "web_build_runs_bundle_scan",
        **{mutation: "web_build_runs_bundle_scan" for mutation in _WEB_BUILDS if mutation is not None},
        "scan_missing": "web_build_runs_bundle_scan",
        "scan_not_in_log": "bundle_scan_passed_in_build",
        "scan_compared_nothing": "bundle_scan_passed_in_build",
        "scan_compared_nothing_once": "bundle_scan_passed_in_build",
    }
    problems: list[str] = []
    planted = 0

    def expect_failure(label: str, name: str, found: Checks) -> None:
        nonlocal planted
        planted += 1
        failed = {c["name"] for c in found.failed}
        if name not in failed:
            problems.append(f"missed {label}: expected {name} to fail, failed: {sorted(failed)}")

    tmp = Path(tempfile.mkdtemp(prefix="vercel-build-selftest-"))
    try:
        root, output, log = _plant(tmp / "clean", None)
        clean = check(root, output, dict(_CRONS), build_log=log)
        if clean.failed:
            problems.append(f"a clean tree failed: {[c['name'] for c in clean.failed]}")
        for mutation, name in expected.items():
            root, output, log = _plant(tmp / mutation, mutation)
            expect_failure(mutation, name, check(root, output, dict(_CRONS), build_log=log))
        # Two defects that the planted tree cannot show by itself: a job that is registered but not scheduled, and a
        # bundle over its limit (a limit that nothing fits in, instead of a file of 500 MB).
        root, output, log = _plant(tmp / "registry", None)
        expect_failure(
            "a registered job that is not scheduled",
            "crons_match_job_registry",
            check(root, output, {**_CRONS, "/x": "0 4 * * *"}, build_log=log),
        )
        root, output, log = _plant(tmp / "over_limit", None)
        expect_failure(
            "a bundle over the limit",
            "within_bundle_limit",
            check(root, output, dict(_CRONS), bundle_limit_mb=0, build_log=log),
        )
        if header_platform(_ELF_X86_64) != "linux-x86_64" or header_platform(_MACHO_ARM64) != "macos":
            problems.append("header_platform misclassified a control")
        # The line the log check looks for is the one the scan prints when it passes.
        scan_source = (HERE / "check-bundle-secrets.mjs").read_text(encoding="utf-8")
        if not _SCAN_PASSED.search(scan_source.replace("${secrets.length}", "1")):
            problems.append("check-bundle-secrets.mjs no longer prints the line _SCAN_PASSED matches when it passes")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if problems:
        sys.exit("check_vercel_build self-test FAILED:\n  - " + "\n  - ".join(problems))
    print(f"check_vercel_build self-test passed: a clean tree passes and {planted} planted defects are caught.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("check", help="check a build output")
    run.add_argument("--root", required=True, type=Path, help="the exported repository that was built")
    run.add_argument("--output", required=True, type=Path, help="its .vercel/output")
    run.add_argument("--build-log", required=True, type=Path, help="the output of that vercel build")
    run.add_argument(
        "--api-dir", type=Path, help="the API package providing the job registry (default: <root>/apps/api)"
    )
    sub.add_parser("self-test", help="prove that planted defects are caught")
    args = parser.parse_args()
    if args.command == "self-test":
        self_test()
        return
    root = args.root.resolve()
    checks = check(
        root,
        args.output.resolve(),
        registered_jobs((args.api_dir or root / "apps" / "api").resolve()),
        build_log=args.build_log.read_text(encoding="utf-8", errors="replace"),
    )
    for item in checks.items:
        detail = {k: v for k, v in item.items() if k not in ("name", "ok")}
        print(f"{'ok  ' if item['ok'] else 'FAIL'} {item['name']}" + (f"  {json.dumps(detail)}" if detail else ""))
    if checks.failed:
        sys.exit(f"vercel build output: {len(checks.failed)} of {len(checks.items)} checks failed")
    print(f"vercel build output: {len(checks.items)} checks passed")


if __name__ == "__main__":
    main()
