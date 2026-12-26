"""The files of the container stack (spec §10.24): docker/compose.yaml, the two Dockerfiles and docker/.env.example.

What they must hold is checked here without Docker; `pnpm test:docker` (and its CI job) builds and runs them.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCKER = REPO_ROOT / "docker"
COMPOSE_PATH = DOCKER / "compose.yaml"
DOCKERFILES = {"api": DOCKER / "api" / "Dockerfile", "web": DOCKER / "web" / "Dockerfile"}
PINNED = re.compile(r"^[a-z0-9./-]+:[\w][\w.-]*@sha256:[0-9a-f]{64}$")
# A variable the compose file cannot start without.
REQUIRED = re.compile(r"^\$\{(\w+):\?[^}]+\}$")
# Names of values that are secret: none of them may have a value written in the compose file.
SECRET_NAME = re.compile(r"PASSWORD|SECRET|PGPASS|_TOKEN$|_KEY$")


def compose() -> dict[str, Any]:
    parsed: dict[str, Any] = yaml.safe_load(COMPOSE_PATH.read_text())
    return parsed


def services() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = compose()["services"]
    return found


def dockerfile(name: str) -> str:
    return DOCKERFILES[name].read_text()


def stages(text: str) -> list[tuple[str, str]]:
    """The stages of a Dockerfile: the FROM line and the lines after it."""
    parts = re.split(r"(?m)^(FROM .+)$", text)
    return list(zip(parts[1::2], parts[2::2], strict=True))


def final_stages(name: str) -> dict[str, str]:
    """The stages that are images of the stack, by stage name: the API's two and the web app's one."""
    wanted = {"api": {"api", "migrate"}, "web": {"web"}}[name]
    found = {}
    for header, body in stages(dockerfile(name)):
        stage = header.split()[-1]
        if stage in wanted:
            found[stage] = body
    assert set(found) == wanted
    return found


# -- The compose file -----------------------------------------------------------------------------------------------


def test_the_stack_runs_the_whole_app() -> None:
    assert set(services()) == {"postgres", "migrate", "app", "api", "web", "jobs"}
    assert services()["migrate"]["restart"] == "no"
    assert services()["api"]["depends_on"]["migrate"] == {"condition": "service_completed_successfully"}
    for name in ("web", "jobs"):
        assert services()[name]["depends_on"]["api"] == {"condition": "service_healthy"}


def test_every_container_is_read_only_and_without_privileges() -> None:
    for name, service in services().items():
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert "cap_add" not in service, name
        assert "privileged" not in service, name
    assert services()["postgres"]["user"] == "postgres"
    assert services()["app"]["user"] == "10001:10001"


def test_only_the_web_port_is_published_on_the_loopback_address_by_default() -> None:
    published = {name: service["ports"] for name, service in services().items() if "ports" in service}
    assert published == {"app": ["${WEB_BIND:-127.0.0.1}:${WEB_PORT:-3000}:3000"]}
    assert compose()["networks"]["database"] == {"internal": True}
    assert services()["postgres"]["networks"] == ["database"]


def test_the_api_the_web_app_and_the_jobs_share_one_network_namespace() -> None:
    """So the web app reaches the API at http://127.0.0.1:8000, as in development, and nothing else can."""
    for name in ("api", "web", "jobs"):
        assert services()[name]["network_mode"] == "service:app", name
    assert services()["api"]["environment"]["UVICORN_HOST"] == "127.0.0.1"
    assert services()["migrate"]["network_mode"] == "service:postgres"


def test_a_restart_of_the_stack_restarts_each_service_after_the_one_it_joins() -> None:
    """`docker compose restart` restarts the migration step too. Without the order, it restarts while the database
    whose network it joins is down, and the command fails (seen on this machine, 2026-12-26)."""
    for name, service in services().items():
        mode = service.get("network_mode", "")
        if not mode.startswith("service:"):
            continue
        holder = mode.removeprefix("service:")
        assert service["depends_on"][holder].get("restart") is True, f"{name} restarts with {holder}, not after it"


def test_a_container_cut_off_from_the_network_ends_itself() -> None:
    """Should the service that holds the namespace restart alone, the others are left with no route and would answer
    nobody while looking healthy: their checks end their process, and the restart policy brings them back."""
    for name in ("api", "web", "jobs"):
        check = "\n".join(services()[name]["healthcheck"]["test"])
        assert "/proc/net/route" in check, name
        assert "SIGTERM" in check, name
        assert services()[name]["restart"] == "unless-stopped", name
        assert services()[name]["init"] is True, name


def env_values() -> list[tuple[str, str, str]]:
    """Every environment value and build argument the compose file writes: (service, name, value)."""
    found = []
    for name, service in services().items():
        for source in (service.get("environment", {}), service.get("build", {}).get("args", {})):
            found += [(name, key, "" if value is None else str(value)) for key, value in source.items()]
    return found


def test_no_secret_is_written_in_the_compose_file() -> None:
    """A secret comes from the environment or docker/.env, and the stack does not start without it."""
    secrets = [(service, name, value) for service, name, value in env_values() if SECRET_NAME.search(name)]
    assert secrets, "no secret found: the pattern no longer matches what the file holds"
    for service, name, value in secrets:
        if name.startswith("NEXT_PUBLIC_") or name == "CLERK_JWT_KEY":  # public by definition
            continue
        assert value == "" or REQUIRED.match(value), f"{service}: {name} is written as {value!r}"
    # A connection URL holds no password either: the password is PGPASSWORD's.
    for service, name, value in env_values():
        if name.endswith("DATABASE_URL") and value:
            assert re.match(r"^postgresql://[a-z_]+@", value), f"{service}: {name}"


def test_the_stack_refuses_to_start_without_its_secrets() -> None:
    required = {match[1] for _, _, value in env_values() if (match := REQUIRED.match(value))}
    required |= set(re.findall(r"\$\{(\w+):\?", COMPOSE_PATH.read_text()))
    assert required >= {
        "APP_ENV",
        "APP_BASE_URL",
        "POSTGRES_PASSWORD",
        "API_DB_PASSWORD",
        "CRON_SECRET",
        "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY",
        "CLERK_SECRET_KEY",
    }


def test_the_api_never_gets_the_database_owners_password() -> None:
    """The API takes docker/.env whole, so the owner's password and the login's are emptied for it (DB-02)."""
    environment = services()["api"]["environment"]
    for name in ("POSTGRES_PASSWORD", "API_DB_PASSWORD", "MIGRATION_DATABASE_URL"):
        assert environment[name] == "", name
    assert environment["DATABASE_URL"].startswith("postgresql://app_login@")


def test_a_stop_lets_a_running_job_end() -> None:
    """A restart and an update send SIGTERM, and kill after the grace period (10 s unless said): a job cut off then
    keeps its lease for 15 minutes, and a file it was reading waits for the next run."""
    from app.kernel.jobs import TIME_BUDGET_SECONDS

    grace = str(services()["api"].get("stop_grace_period", "10s"))
    assert re.fullmatch(r"\d+s", grace), grace
    assert int(grace.removesuffix("s")) > TIME_BUDGET_SECONDS


def test_every_image_compose_pulls_is_pinned_by_digest() -> None:
    pulled = [service["image"] for service in services().values() if "image" in service]
    assert pulled
    for image in pulled:
        assert PINNED.match(image), image


def test_a_build_reads_no_file_outside_the_project_unless_told_to() -> None:
    """Buildx 0.38 asks before a build reads a secret's file outside the project, and Compose (5.5 too) does not answer
    for it: with /dev/null standing for "no certificates" every build ended with `additional privileges requested`. What
    stands for it is an empty file of the project. A build takes any other content for a certificate bundle."""
    declared = compose()["secrets"]
    assert set(declared) == {"extra-ca"}
    source = re.fullmatch(r"\$\{DOCKER_BUILD_CA_FILE:-([^}]+)\}", declared["extra-ca"]["file"])
    assert source is not None
    stand_in = (DOCKER / source[1]).resolve()
    assert stand_in.is_relative_to(DOCKER), stand_in
    assert stand_in.is_file(), stand_in
    assert stand_in.read_bytes() == b""


def test_the_jobs_run_the_crons_of_vercel_json() -> None:
    """One schedule: the image holds vercel.json beside the scheduler, which reads it unless told otherwise."""
    assert services()["jobs"]["command"] == ["python", "/srv/scheduler.py"]
    api_stage = final_stages("api")["api"]
    assert re.search(r"(?m)^COPY docker/api/scheduler\.py /srv/scheduler\.py$", api_stage)
    assert re.search(r"(?m)^COPY vercel\.json /srv/vercel\.json$", api_stage)
    allowed = (DOCKER / "api" / "Dockerfile.dockerignore").read_text().splitlines()
    assert {"!vercel.json", "!docker/api/scheduler.py"} <= set(allowed)


# -- The images -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", DOCKERFILES)
def test_every_base_image_is_pinned_by_digest(name: str) -> None:
    names = [header.split()[-1] for header, _ in stages(dockerfile(name))]
    bases = [header.split()[1] for header, _ in stages(dockerfile(name)) if header.split()[1] not in names]
    assert bases
    for image in bases:
        assert PINNED.match(image), image
    assert "# syntax=" not in dockerfile(name), "a syntax line pulls a frontend that no digest pins"


@pytest.mark.parametrize("name", DOCKERFILES)
def test_every_image_runs_as_a_numbered_user_that_is_not_root(name: str) -> None:
    for stage, body in final_stages(name).items():
        users = re.findall(r"(?m)^USER (.+)$", body)
        assert users, stage
        assert re.fullmatch(r"[1-9]\d*:[1-9]\d*", users[-1]), f"{stage}: USER {users[-1]}"


@pytest.mark.parametrize(("name", "stage"), [("api", "api"), ("web", "web")])
def test_each_server_has_a_health_check(name: str, stage: str) -> None:
    assert re.search(r"(?m)^HEALTHCHECK ", final_stages(name)[stage])


def test_neither_image_takes_a_development_environment() -> None:
    """Without Vercel's variables nothing else says a container is a deployment. The API refuses `local` by itself in
    a bundle like its image; `test` is refused by the image's command. The web app is built for a deployment only."""
    command = re.findall(r"(?m)^CMD (\[.+\])$", final_stages("api")["api"])[-1]
    assert 'case \\"${APP_ENV:-}\\" in preview|production) exec uvicorn ' in command
    assert re.search(r'case "\$\{APP_ENV:-\}" in\n\s+preview \| production\) ;;\n\s+\*\).*exit 1', dockerfile("web"))


@pytest.mark.parametrize("name", DOCKERFILES)
def test_the_build_context_lets_in_only_what_is_listed(name: str) -> None:
    lines = [
        line
        for line in (DOCKERFILES[name].parent / "Dockerfile.dockerignore").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert lines[0] == "**", "everything is left out first"
    assert "**/.env*" in lines
    last_let_in = max(index for index, line in enumerate(lines) if line.startswith("!"))
    assert lines.index("**/.env*") > last_let_in, "a later line could let an environment file back in"


# What .gitignore keeps out of the repository as a secret, and, last, the raw outputs it keeps out because they can
# hold tokens: the web image serves public/ as it is.
SECRET_FILES = (".env*", "*.pem", "*.key", "*.p12", "*.pfx", "*.crt", "*.jks", "*.keystore", ".secrets", "secrets")
SECRET_FILES += ("*.har", "*.trace.zip", "*.log")


@pytest.mark.parametrize("name", DOCKERFILES)
def test_a_build_context_leaves_out_what_git_keeps_out_as_a_secret(name: str) -> None:
    """A build takes the folder, not the repository: a key or a keystore that git never sees would be in the image."""
    kept_out = {line.rstrip("/") for line in (REPO_ROOT / ".gitignore").read_text().splitlines()}
    lines = (DOCKERFILES[name].parent / "Dockerfile.dockerignore").read_text().splitlines()
    last_let_in = max(index for index, line in enumerate(lines) if line.startswith("!"))
    for pattern in SECRET_FILES:
        assert pattern in kept_out, f"{pattern} is no longer a secret of .gitignore"
        assert f"**/{pattern}" in lines[last_let_in:], f"{pattern} is let into the build"


# -- Versions that must not drift ------------------------------------------------------------------------------------


def ci_workflow() -> str:
    return (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()


def image_tags(name: str) -> set[str]:
    """The tags of the registry images a Dockerfile starts from."""
    return set(re.findall(r"(?m)^FROM [a-z]+:([\w.-]+)@sha256:", dockerfile(name)))


def test_the_api_image_runs_the_python_that_ci_runs() -> None:
    versions = set(re.findall(r'python-version: "([\d.]+)"', ci_workflow()))
    assert len(versions) == 1
    assert image_tags("api") == {f"{versions.pop()}-slim-trixie"}
    assert services()["app"]["image"].split("@")[0] == f"python:{next(iter(image_tags('api')))}"
    base = re.findall(r"(?m)^FROM (python:\S+)", dockerfile("api"))
    assert base == [services()["app"]["image"]]


def test_the_api_image_installs_the_uv_that_ci_installs() -> None:
    versions = set(re.findall(r'(?s)astral-sh/setup-uv@[0-9a-f]{40}.*?\n\s+version: "([\d.]+)"', ci_workflow()))
    assert len(versions) == 1
    assert re.findall(r"uv==([\d.]+) ", dockerfile("api")) == [versions.pop()]


def test_the_web_image_runs_the_node_of_nvmrc_and_the_pnpm_of_package_json() -> None:
    major = (REPO_ROOT / ".nvmrc").read_text().strip().split(".")[0]
    (tag,) = image_tags("web")
    assert tag.startswith(f"{major}.")
    manager = re.search(r'"packageManager": "pnpm@([\d.]+)"', (REPO_ROOT / "package.json").read_text())
    assert manager
    assert re.findall(r"npm pack --silent pnpm@([\d.]+)", dockerfile("web")) == [manager[1]]
    assert f"pnpm-{manager[1]}.tgz" in dockerfile("web")


def test_the_database_is_the_development_image_pinned_by_digest() -> None:
    development = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text())["services"]["postgres"]["image"]
    assert services()["postgres"]["image"].split("@")[0] == development


# -- The settings the web build takes ------------------------------------------------------------------------------


def tagged_variables(text: str) -> dict[str, str]:
    """Each variable of an environment example and the `# >` tag line above it, or ""."""
    found: dict[str, str] = {}
    tag = ""
    for line in text.splitlines():
        if line.startswith("# >"):
            tag = line
        elif match := re.match(r"^#? ?([A-Z][A-Z0-9_]*)=", line):
            found.setdefault(match[1], tag)
            tag = ""
    return found


def web_build_args() -> set[str]:
    return {name for line in re.findall(r"(?m)^ARG (.+)$", final_stages("web")["web"]) for name in line.split()}


def test_the_web_build_takes_every_setting_it_bakes_in_and_no_secret() -> None:
    """A variable the root .env.example tags as read by the web app and baked into its build is a build argument of
    the image; a build argument is never a secret, since arguments are recorded in the image."""
    example = tagged_variables((REPO_ROOT / ".env.example").read_text())
    web = {name: tag for name, tag in example.items() if re.search(r"apps=(web|both)\b", tag)}
    baked = {name for name, tag in web.items() if " baked " in f"{tag} "}
    args = web_build_args()
    assert args >= baked, f"missing: {sorted(baked - args)}"
    assert args <= set(web), f"not the web app's: {sorted(args - set(web))}"
    secrets = {name for name, tag in web.items() if "kind=secret" in tag}
    assert not args & secrets, sorted(args & secrets)
    given = set(services()["web"]["build"]["args"]) - {
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "FTP_PROXY",
        "http_proxy", "https_proxy", "no_proxy", "all_proxy", "ftp_proxy",
    }  # fmt: skip
    assert given == args, "compose gives the build exactly what the image takes"


def test_every_setting_of_a_deployment_of_the_web_app_reaches_its_container() -> None:
    """The web container is given only what is named (the API alone reads docker/.env whole). A setting that the web
    server reads when it runs, and that is not baked, would be set in docker/.env and never arrive."""
    example = tagged_variables((REPO_ROOT / ".env.example").read_text())
    deployed = {
        name
        for name, tag in example.items()
        if re.search(r"apps=(web|both)\b", tag) and re.search(r"scopes=(all|production|preview\+production)\b", tag)
    }
    assert "CLERK_SECRET_KEY" in deployed
    missing = deployed - web_build_args() - set(services()["web"]["environment"])
    assert not missing, sorted(missing)


def test_only_the_api_is_given_the_whole_settings_file() -> None:
    """docker/.env holds every secret of the stack: each other service is given the variables it names, no more."""
    assert {name for name, service in services().items() if "env_file" in service} == {"api"}
    assert set(services()["jobs"]["environment"]) == {"CRON_SECRET"}


def test_the_web_app_gets_clerks_secret_key_only_when_it_runs() -> None:
    assert services()["web"]["environment"] == {
        "CLERK_SECRET_KEY": "${CLERK_SECRET_KEY:?set it in docker/.env (Clerk Dashboard, API keys)}"
    }


# -- docker/.env.example -------------------------------------------------------------------------------------------


def region_packs(text: str) -> dict[str, str]:
    """Each variable of an environment file and the pack whose marked region it is in, or ""."""
    found: dict[str, str] = {}
    pack = ""
    for line in text.splitlines():
        if marker := re.match(r"^# pack:([\w-]+):(start|end)$", line):
            pack = marker[1] if marker[2] == "start" else ""
        elif match := re.match(r"^([A-Z][A-Z0-9_]*)=", line):
            found[match[1]] = pack
    return found


def test_the_stacks_settings_file_names_every_integration_mode() -> None:
    """A deployment names each *_MODE (ENV-03), so a mode the root example gains must be in this one too, in a
    region of the same pack, so that removing the pack removes it here and `pack:show` lists the lines."""
    text = (REPO_ROOT / ".env.example").read_text()
    root = tagged_variables(text)
    stack = region_packs((DOCKER / ".env.example").read_text())
    modes = {name for name in root if name.endswith("_MODE")}
    # An app that kept no integration has none: what is held is that no line of the root example is overlooked.
    assert modes == set(re.findall(r"(?m)^(?:# ?)?([A-Z][A-Z0-9_]*_MODE)=", text))
    assert modes <= set(stack), f"missing from docker/.env.example: {sorted(modes - set(stack))}"
    for name in modes:
        wanted = re.search(r"pack=(\S+)", root[name])
        assert stack[name] == (wanted[1] if wanted else ""), name


def test_the_stacks_settings_file_holds_no_secret() -> None:
    values = dict(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=(.*)$", (DOCKER / ".env.example").read_text()))
    for name, value in values.items():
        if SECRET_NAME.search(name):
            assert value == "", name
    assert values["APP_ENV"] == "preview"
    assert values["WEB_BIND"] == "127.0.0.1"


def test_every_variable_the_compose_file_requires_is_in_the_settings_file() -> None:
    stack = set(tagged_variables((DOCKER / ".env.example").read_text()))
    required = set(re.findall(r"\$\{(\w+):\?", COMPOSE_PATH.read_text()))
    assert required <= stack, sorted(required - stack)


# -- A deployment's start ------------------------------------------------------------------------------------------

# What an operator makes or copies in: docker/.env.example holds no value for these.
FILLED_IN = {
    "POSTGRES_PASSWORD": "o" * 64,
    "API_DB_PASSWORD": "l" * 64,
    "CRON_SECRET": "c" * 64,
    "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY": "pk_test_Y2xlcmsuc3RhY2stdGVzdC5pbnZhbGlkJA",
    "CLERK_SECRET_KEY": "sk_test_" + "k" * 32,
}
# A value compose.yaml takes from the settings file: ${NAME}, ${NAME:?message} or ${NAME:-default}.
FROM_THE_FILE = re.compile(r"\$\{([A-Za-z_]\w*)(?::\?[^}]*|:-([^}]*))?\}")


def settings_file_values() -> dict[str, str]:
    return dict(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=(.*)$", (DOCKER / ".env.example").read_text()))


def api_environment(filled: dict[str, str]) -> dict[str, str]:
    """What the API's process gets: the settings file (env_file), and over it what compose.yaml writes."""
    values = settings_file_values() | filled
    for name, written in services()["api"]["environment"].items():
        values[name] = FROM_THE_FILE.sub(lambda found: values.get(found[1]) or found[2] or "", str(written))
    return values


def load_as_the_api(monkeypatch: pytest.MonkeyPatch, filled: dict[str, str]) -> None:
    """Loads the settings as the API's process of the stack does, which refuses what it cannot start with."""
    from app.settings import load_settings

    for name, value in api_environment(filled).items():
        monkeypatch.setenv(name, value)
    load_settings(_env_file=None)


def test_the_api_starts_with_the_stacks_settings_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """The documented first start: the example file, with its secrets and Clerk keys filled in. A module that a
    deployment must now tell something (a mode it must name, a value it needs) fails here until the file says it."""
    load_as_the_api(monkeypatch, FILLED_IN)


def test_the_api_starts_in_production_with_every_integration_off(monkeypatch: pytest.MonkeyPatch) -> None:
    filled = FILLED_IN | {
        "APP_ENV": "production",
        "APP_BASE_URL": "https://app.example.com",
        "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY": "pk_live_Y2xlcmsuZXhhbXBsZS5jb20k",
        "CLERK_SECRET_KEY": "sk_live_" + "k" * 32,
    }
    filled |= {name: "disabled" for name in settings_file_values() if name.endswith("_MODE")}
    # pack:stripe:start
    # Billing has no "disabled": an app in production bills with live keys and prices of its own.
    filled |= {
        "BILLING_MODE": "live",
        "STRIPE_SECRET_KEY": "sk_live_" + "k" * 32,
        "STRIPE_WEBHOOK_SECRET": "whsec_" + "w" * 32,
        "STRIPE_PRICE_PRO_MONTHLY": "price_monthly",
        "STRIPE_PRICE_PRO_YEARLY": "price_yearly",
        "STRIPE_PRODUCT_PRO": "prod_pro",
    }
    # pack:stripe:end
    load_as_the_api(monkeypatch, filled)


def test_every_setting_a_deployment_needs_reaches_the_container_that_reads_it() -> None:
    """``.env.example`` tags what an app needs when it is deployed (need=always or deployed). Each must reach the
    containers that read it: the API takes docker/.env whole and compose.yaml's own values; the web app is given only
    what compose.yaml names, as a build argument or at run time."""
    reaching = {
        "api": set(settings_file_values()) | set(services()["api"]["environment"]),
        "web": web_build_args() | set(services()["web"]["environment"]),
    }
    needed = {
        name: tag
        for name, tag in tagged_variables((REPO_ROOT / ".env.example").read_text()).items()
        if re.search(r"need=(always|deployed)\b", tag)
    }
    assert needed, "no setting is tagged need=always or need=deployed: the tags no longer read"
    for name, tag in needed.items():
        for app, reached in reaching.items():
            if re.search(rf"apps=({app}|both)\b", tag):
                assert name in reached, f"{name} does not reach the {app} container"
