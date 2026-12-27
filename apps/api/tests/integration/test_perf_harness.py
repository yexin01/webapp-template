"""Measurement harnesses outside the app: perf/ and the DEC-001 proof.

For perf/: its dataset and the identifiers k6 sends for it, its per-stage k6
results, its exit report, and the settings of its telemetry variant. The k6 parts
run under Node: perf/k6 keeps them in modules that import no k6 modules. For
proofs/dec-001: the database sampler of ``proof.py probe`` and the session tokens
it mints, and the key files ``proof.py env`` writes for probing a preview. They
drive the harness's own ``seed`` and ``build_app`` in this suite's throwaway
database (never ``app_perf``).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.kernel.errors import AuthenticationError
from app.kernel.infrastructure.config import REPO_ROOT, Mode
from app.kernel.infrastructure.posthog import PostHogAnalytics  # pack:posthog
from app.modules.identity.module import _verifier
from app.modules.identity.settings import is_clerk_jwt_key_pem, normalize_pem
from app.settings import Settings  # pack:sentry
from tests.conftest import make_settings, superuser_query

USERS = 8  # in two organizations
ORGS = 2
SINK_PORT = 54321  # where --telemetry would point the SDKs; nothing listens, and no test sends an event


@pytest.fixture(name="perf_server", scope="module")
def perf_server_fixture() -> ModuleType:
    assert REPO_ROOT is not None  # a repository checkout, not a bundle
    spec = importlib.util.spec_from_file_location("perf_server", REPO_ROOT / "perf" / "server.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def harness(perf_server: ModuleType, db: str) -> Iterator[TestClient]:
    perf_server.seed(db, USERS, ORGS, 1)
    app = perf_server.build_app(db, USERS, ORGS, 4)
    yield TestClient(app, raise_server_exceptions=False)
    app.state.container.close()


def _node(module: str, expression: str, *args: Any) -> Any:
    """``expression`` evaluated under Node, with ``m`` the exports of perf/k6/``module`` and ``args`` these arguments.

    The k6 scripts keep their logic in modules that import no k6 modules, so it runs here as it runs in k6.
    """
    node = shutil.which("node")
    assert node is not None, "Node.js is required (pnpm needs it as well)"
    assert REPO_ROOT is not None
    url = json.dumps((REPO_ROOT / "perf" / "k6" / module).as_uri())
    script = (
        f"const m = await import({url});"
        "const args = JSON.parse(process.argv[1]);"
        f"console.log(JSON.stringify({expression}));"
    )
    result = subprocess.run(  # noqa: S603 (fixed interpreter and script)
        [node, "--input-type=module", "-e", script, json.dumps(args)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# pack:llm:start
@pytest.mark.db
def test_the_llm_check_class_of_the_load_test_gets_its_200(perf_server: ModuleType, harness: TestClient) -> None:
    """INCLUDE_LLM=1 expects 200 from POST /llm/check, an operator tool: the synthetic users are operators."""
    client = harness
    token = f"perf-token-{perf_server.user_id(1)}"
    assert client.post("/api/v1/llm/check", headers={"Authorization": f"Bearer {token}"}).status_code == 200


# pack:llm:end
def test_the_telemetry_variants_settings_load_with_every_sdk_in_sandbox_mode_on_the_sinks_port(
    perf_server: ModuleType,
) -> None:
    """The settings of --telemetry load, each SDK's aimed at the sink, and without it every mode is disabled.

    Only the settings are loaded here. build_app goes on to start the error monitoring client for the whole process,
    which no test may do in its own: tests/telemetry_child.py runs the real SDKs in a process of its own.
    """
    variant = perf_server.telemetry_settings(SINK_PORT)
    settings = make_settings(**variant)
    assert all(getattr(settings, key) is Mode.SANDBOX for key in variant if key.endswith("_mode"))
    # Without --telemetry no SDK runs.
    plain_variant = perf_server.telemetry_settings(None)
    plain = make_settings(**plain_variant)
    assert all(getattr(plain, key) is Mode.DISABLED for key in plain_variant)
    # pack:posthog:start
    # Its placeholder key was once no PostHog project token (phc_...), so the settings refused it and the mode could
    # not start.
    assert settings.analytics_mode is Mode.SANDBOX
    posthog = urlparse(settings.posthog_host)
    assert (posthog.hostname, posthog.port) == ("127.0.0.1", SINK_PORT)
    assert plain.analytics_mode is Mode.DISABLED
    # pack:posthog:end
    # pack:sentry:start
    assert settings.error_reporting_mode is Mode.SANDBOX
    assert settings.sentry_dsn is not None
    dsn = urlparse(settings.sentry_dsn.get_secret_value())
    assert (dsn.hostname, dsn.port) == ("127.0.0.1", SINK_PORT)
    assert make_settings(**perf_server.telemetry_settings(SINK_PORT, 0.25)).sentry_traces_sample_rate == 0.25
    assert plain.error_reporting_mode is Mode.DISABLED
    # pack:sentry:end


@pytest.mark.db
def test_the_telemetry_variant_hands_its_settings_to_the_telemetry_adapters(
    perf_server: ModuleType, db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """build_app loads the telemetry variant's settings and builds the app's telemetry clients from them.

    The error monitoring client's start is replaced by a recorder: the real one would start it for this whole process.
    """
    # pack:sentry:start
    started: list[Settings] = []
    monkeypatch.setattr(perf_server, "init_error_reporting", started.append)
    # pack:sentry:end
    app = perf_server.build_app(
        db,
        USERS,
        ORGS,
        4,
        telemetry_port=SINK_PORT,
        traces_sample_rate=0.25,  # pack:sentry
    )
    try:
        assert app.state.container.settings.writes_per_user_per_minute == 600
        assert isinstance(app.state.container.kernel.analytics, PostHogAnalytics)  # pack:posthog
        # pack:sentry:start
        assert [(s.error_reporting_mode, s.sentry_traces_sample_rate) for s in started] == [(Mode.SANDBOX, 0.25)]
        # pack:sentry:end
    finally:
        app.state.container.close()


@pytest.mark.db
def test_seeded_ids_keep_every_digit_beyond_the_padding_width(perf_server: ModuleType, db: str) -> None:
    """Indexes wider than the zero padding (10000 users, 1000 orgs) match user_id() and k6's padStart."""
    users, orgs = 10_002, 1_001
    counts = perf_server.seed(db, users, orgs, 0)
    assert (counts["users"], counts["organizations"], counts["organization_memberships"]) == (users, orgs, users)

    def present(table: str, column: str, value: str) -> bool:
        return bool(superuser_query(db, f"SELECT 1 FROM app.{table} WHERE {column} = %s", (value,)))

    assert present("users", "clerk_user_id", perf_server.user_id(10_000))
    assert present("users", "clerk_user_id", perf_server.user_id(1_000))
    assert present("organizations", "clerk_org_id", perf_server.org_id(1_000))
    assert present("billing_customers", "stripe_customer_id", perf_server.customer_id(10_000))  # pack:stripe
    assert present("subscriptions", "stripe_subscription_id", "sub_perf10000")  # pack:stripe
    # User 10000 belongs to organization 10000 % orgs, as the harness's directory says.
    member = superuser_query(
        db,
        "SELECT o.clerk_org_id FROM app.organization_memberships m "
        "JOIN app.users u ON u.id = m.user_id JOIN app.organizations o ON o.id = m.org_id "
        "WHERE u.clerk_user_id = %s",
        (perf_server.user_id(10_000),),
    )
    assert member == [(perf_server.org_id(10_000 % orgs),)]


@pytest.mark.db
def test_seeded_users_carry_the_membership_flag_the_application_keeps(perf_server: ModuleType, db: str) -> None:
    """The seed inserts memberships directly, so it sets ``has_memberships`` itself: exactly the members have it."""
    counts = perf_server.seed(db, USERS, ORGS, 0)
    assert counts["organization_memberships"] == USERS
    mismatched = superuser_query(
        db,
        "SELECT count(*) FROM app.users u WHERE u.has_memberships IS DISTINCT FROM "
        "EXISTS (SELECT 1 FROM app.organization_memberships m WHERE m.user_id = u.id)",
    )
    assert mismatched == [(0,)]


def test_k6_addresses_the_users_the_server_seeds(perf_server: ModuleType) -> None:
    """perf/k6/dataset.mjs names perf/server.py's users and organizations, past the padding width too."""
    users, orgs = 10_002, 1_001
    indexes = [0, 1, 2, 999, 1_000, 1_001, 9_999, 10_000, 10_001]
    k6_users = _node("dataset.mjs", "args[0].map((i) => m.syntheticUser(i, args[1]))", indexes, orgs)
    tokens = perf_server.TokenTable(users)
    for i, user in zip(indexes, k6_users, strict=True):
        assert tokens.verify(user["token"]).external_user_id == perf_server.user_id(i)
        assert user["org"] == perf_server.org_id(i % orgs)


def _stage_results(profile: list[dict[str, Any]], metrics: dict[str, Any], elapsed: float) -> dict[str, Any]:
    """perf/k6/summary.mjs's stageResults."""
    return dict(_node("summary.mjs", "m.stageResults(...args)", profile, metrics, elapsed))


def _stage_metrics(stage: int, started: int, *, errors: float = 0.0, p95: float = 20.0) -> dict[str, Any]:
    """k6's summary values for one stage's selectors: 8 requests per iteration.

    A stage without requests (idle, or never reached) is reported as k6 does:
    zero counts, and a trend of zeros.
    """
    requests = 8 * started
    failed = round(errors * requests)
    latency = (2.0, 10.0, 12.0, p95 / 2, p95, 2 * p95, 3 * p95) if requests else (0.0,) * 7
    trend = dict(zip(("min", "med", "avg", "p(90)", "p(95)", "p(99)", "max"), latency, strict=True))
    return {
        f"iteration_starts{{stage:{stage}}}": {"values": {"count": started}},
        f"http_reqs{{stage:{stage}}}": {"values": {"count": requests}},
        f"http_req_failed{{stage:{stage}}}": {
            "values": {"rate": failed / requests if requests else 0.0, "passes": failed, "fails": requests - failed}
        },
        f"http_req_duration{{stage:{stage}}}": {"values": trend},
    }


# PERF-03 with MAX_RATE=100 and STEP=60s: six held levels (k6 stages 1, 3, ..., 11).
STRESS_PROFILE = [
    {"stage": stage, "from": rate, "to": rate, "seconds": 60}
    for stage, rate in zip((1, 3, 5, 7, 9, 11), (10, 20, 40, 60, 80, 100), strict=True)
]


def test_k6_stage_results_cover_only_the_seconds_an_aborted_run_lasted() -> None:
    """At 80 it/s the target fails 40% of requests; k6 aborts 15 s into that step, at 255 s of 360."""
    metrics: dict[str, Any] = {}
    for stage, rate in ((1, 10), (3, 20), (5, 40), (7, 60)):
        metrics |= _stage_metrics(stage, rate * 60)
    metrics |= _stage_metrics(9, 80 * 15, errors=0.4, p95=900.0)
    metrics |= _stage_metrics(11, 0)
    result = _stage_results(STRESS_PROFILE, metrics, 255.0)

    assert (result["planned_duration_s"], result["aborted"]) == (360, True)
    stages = {s["stage"]: s for s in result["stages"]}
    assert (stages[7]["status"], stages[7]["achieved_iterations_per_s"], stages[7]["delivered"]) == ("complete", 60, 1)
    # The step the run stopped in: every offered iteration started, while it lasted.
    cut = stages[9]
    assert (cut["status"], cut["covered_seconds"], cut["offered_iterations"]) == ("cut_short", 15, 1200)
    assert (cut["achieved_iterations_per_s"], cut["requests_per_s"], cut["delivered"]) == (80, 640, 1)
    assert (cut["error_rate"], cut["latency_ms"]) == (0.4, {"p50": 10, "p95": 900, "p99": 1800})
    # A step the run never reached is not a result.
    never = stages[11]
    assert (never["status"], never["covered_seconds"], never["offered_iterations"]) == ("not_reached", 0, 0)
    assert never["achieved_iterations_per_s"] is None
    assert never["delivered"] is None
    # k6 reports its selectors with zero counts: no error rate or latency to report.
    assert (never["error_rate"], never["latency_ms"]) == (None, None)


def test_k6_stage_results_of_a_run_cut_short_in_a_ramp() -> None:
    """PERF-04 shape: idle 10 s, then a 5 s ramp to 60 it/s; the run stops 2.5 s into the ramp."""
    profile = [
        {"stage": 0, "from": 0, "to": 0, "seconds": 10},
        {"stage": 1, "from": 0, "to": 60, "seconds": 5},
        {"stage": 2, "from": 60, "to": 60, "seconds": 30},
    ]
    metrics = _stage_metrics(0, 0) | _stage_metrics(1, 37) | _stage_metrics(2, 0)
    result = _stage_results(profile, metrics, 12.5)
    idle, ramp, held = result["stages"]
    # The idle stage offered and sent nothing.
    assert (idle["status"], idle["achieved_iterations_per_s"], idle["delivered"]) == ("complete", 0, None)
    assert (idle["error_rate"], idle["latency_ms"]) == (None, None)
    # 0 to 30 it/s over 2.5 s offered 37.5 iterations.
    assert (ramp["status"], ramp["offered_iterations"], ramp["delivered"]) == ("cut_short", 38, 0.987)
    assert (held["status"], held["error_rate"], held["latency_ms"]) == ("not_reached", None, None)


# PERF-04 at SPIKE_RATE=5: idle 10 s, a 5 s ramp to 5 it/s, 30 s held, and a 10 s
# ramp down, 55 s in all. The offered total is 187.5 iterations.
SPIKE_5_PROFILE = [
    {"stage": 0, "from": 0, "to": 0, "seconds": 10},
    {"stage": 1, "from": 0, "to": 5, "seconds": 5},
    {"stage": 2, "from": 5, "to": 5, "seconds": 30},
    {"stage": 3, "from": 5, "to": 0, "seconds": 10},
]


def test_k6_stage_results_of_a_run_that_ends_before_its_planned_end_with_its_last_iteration() -> None:
    """k6 starts iteration k once the offered load reaches k, and ends the run after the last whole one.

    At SPIKE_RATE=5 the 187th is due 1.4 s before the planned end: k6 1.3.0
    ended such a run, with every iteration started, at 53.6 s.
    """
    metrics = _stage_metrics(0, 0) | _stage_metrics(1, 12) | _stage_metrics(2, 150) | _stage_metrics(3, 25)
    result = _stage_results(SPIKE_5_PROFILE, metrics, 53.6)
    assert (result["planned_duration_s"], result["aborted"]) == (55, False)
    assert [(s["status"], s["covered_seconds"], s["delivered"]) for s in result["stages"][2:]] == [
        ("complete", 30, 1),
        ("complete", 10, 1),
    ]
    assert [s["status"] for s in result["stages"][:2]] == ["complete", "complete"]

    # Stopped before the last iteration was due: the ramp down was cut short.
    metrics |= _stage_metrics(3, 23)
    stopped = _stage_results(SPIKE_5_PROFILE, metrics, 52.0)
    assert stopped["aborted"] is True
    assert [s["status"] for s in stopped["stages"]] == ["complete", "complete", "complete", "cut_short"]


def test_k6_stage_results_of_a_complete_run_use_whole_stages() -> None:
    metrics: dict[str, Any] = {}
    for stage, rate in zip((1, 3, 5, 7, 9, 11), (10, 20, 40, 60, 80, 100), strict=True):
        metrics |= _stage_metrics(stage, rate * 60)
    # k6 waits for the last iterations after the planned 360 s.
    result = _stage_results(STRESS_PROFILE, metrics, 362.4)
    assert result["aborted"] is False
    assert [(s["status"], s["achieved_iterations_per_s"], s["delivered"]) for s in result["stages"]] == [
        ("complete", rate, 1) for rate in (10, 20, 40, 60, 80, 100)
    ]


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM], ids=["ctrl_c", "sigterm"])
def test_stopping_the_server_by_signal_still_prints_the_exit_report(stop: signal.Signals) -> None:
    """SIGTERM that reaches the server (kill, timeout) prints the report and the run's verdict, as Ctrl+C does."""
    assert REPO_ROOT is not None
    # The harness's own serve(), followed by what main() does after it: the report, then the verdict. The server says itself
    # when it runs, on a port the system gives it. To ask a port that was free a moment ago is no proof: another test's
    # server can answer there.
    driver = textwrap.dedent(f"""
        import importlib.util, sys
        import uvicorn
        from starlette.applications import Starlette
        start = uvicorn.Server.startup
        async def start_and_say_so(self, sockets=None):
            await start(self, sockets)
            print("running", flush=True)
        uvicorn.Server.startup = start_and_say_so
        spec = importlib.util.spec_from_file_location("perf_server", {str(REPO_ROOT / "perf" / "server.py")!r})
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        try:
            server.serve(Starlette(), 0)
        finally:
            print("exit report", flush=True)
        sys.exit("the run's verdict")
    """)
    proc = subprocess.Popen(  # noqa: S603 (fixed interpreter and script)
        [sys.executable, "-c", driver], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    assert proc.stdout is not None
    too_long = threading.Timer(60, proc.kill)
    too_long.start()
    try:
        said = proc.stdout.readline()
        too_long.cancel()
        if said:
            proc.send_signal(stop)
        out, err = proc.communicate(timeout=60)
    finally:
        too_long.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    assert said == "running\n", (said, proc.returncode, err)
    # Exited with the verdict (status 1), not killed by the signal (a negative status).
    assert proc.returncode == 1, (proc.returncode, out, err)
    assert "exit report" in out
    assert "the run's verdict" in err


@pytest.fixture(scope="module")
def dec001_proof() -> ModuleType:
    assert REPO_ROOT is not None
    path = REPO_ROOT / "proofs" / "dec-001" / "proof.py"
    if not path.is_file():
        pytest.skip("proofs/dec-001 was deleted; its README says to, once DEC-001 is resolved.")
    spec = importlib.util.spec_from_file_location("dec001_proof", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.db
def test_dec001_probe_counts_database_clients_but_not_its_own_sampler(dec001_proof: ModuleType, db: str) -> None:
    """A hosted server's admin URL often names the probed database itself (Supabase's ``postgres``).

    The sampler's own connection is then a client of that database too. Counted,
    it would satisfy connection_bound's ``0 < observed`` without any API connection.
    """
    name = f"proof_sampler_{uuid.uuid4().hex[:10]}"
    url = urlunparse(urlparse(db)._replace(path=f"/{name}"))
    superuser_query(db, f'CREATE DATABASE "{name}"')
    try:
        # Two clients, as the API's pools would hold, then the sampler on the same database.
        with (
            psycopg.connect(url),
            psycopg.connect(url),
            dec001_proof.connection_sampler(url, None, name) as peaks,
        ):
            deadline = time.monotonic() + 10
            while peaks["postgres_backends"] < 2:
                assert time.monotonic() < deadline, "the sampler took no sample"
                time.sleep(0.02)
        assert peaks["postgres_backends"] == 2
    finally:
        superuser_query(db, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_dec001_a_job_refused_as_too_soon_is_started_again_after_the_wait_it_is_told(
    dec001_proof: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two steps of the proof start one job on one database, within the minute that the job guard asks for between two
    starts (SEC-09): its runs of 2026-12-21 ended there."""
    answers = iter([httpx.Response(429, headers={"Retry-After": "41"}), httpx.Response(200)])
    asked: list[tuple[str, str, dict[str, str]]] = []
    waited: list[float] = []

    def request(method: str, path: str, *, headers: dict[str, str]) -> httpx.Response:
        asked.append((method, path, headers))
        return next(answers)

    monkeypatch.setattr(dec001_proof.time, "sleep", waited.append)

    assert dec001_proof.start_job(request, "/api/v1/jobs/prune-expired", "a-secret").status_code == 200
    assert asked == [("GET", "/api/v1/jobs/prune-expired", {"Authorization": "Bearer a-secret"})] * 2
    assert waited == [41]


def test_dec001_a_body_over_the_limit_is_declared_and_only_begun(dec001_proof: ModuleType) -> None:
    """``vercel dev``'s router loses most answers that come while it still writes a body, so the probe has it write
    none: the length is declared, the first byte is sent, and the answer is read."""
    received = b""

    def answer() -> None:
        nonlocal received
        connection, _ = server.accept()
        with connection:
            connection.settimeout(10)  # only ends a broken test
            while not received.endswith(b"\r\n\r\n{") and (piece := connection.recv(4096)):
                received += piece
            connection.sendall(b"HTTP/1.1 413 Content Too Large\r\nContent-Length: 2\r\n\r\n{}")

    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=answer)
        thread.start()
        base = f"http://127.0.0.1:{server.getsockname()[1]}"
        answered = dec001_proof.begun(base, "/api/v1/projects", {"Authorization": "Bearer a-token"}, 1_500_012)
        thread.join()

    assert answered == (413, "{}")
    head, body = received.split(b"\r\n\r\n")
    assert b"Content-Length: 1500012" in head.split(b"\r\n")
    assert body == b"{"


def test_dec001_env_writes_the_public_key_a_preview_can_use(dec001_proof: ModuleType, tmp_path: Path) -> None:
    """A preview's CLERK_JWT_KEY comes from jwt-public.pem: proof.env's one-line copy ends in a ``\\n`` escape.

    The web app's configuration check (which `next build` runs) refuses that
    one-line form, quoted or not; both apps accept the multi-line PEM.
    """
    keys = tmp_path / "keys"
    dec001_proof.cmd_env(
        argparse.Namespace(
            out=str(tmp_path / "proof.env"),
            keys=str(keys),
            port=3910,
            database_url="postgresql://unused@127.0.0.1:1/unused",
        )
    )
    public = (keys / "jwt-public.pem").read_text(encoding="utf-8")
    private = serialization.load_pem_private_key((keys / "jwt-private.pem").read_bytes(), password=None)
    assert public == (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    assert is_clerk_jwt_key_pem(normalize_pem(public))
    # The same key the local run configures, so one proof.json's tokens verify against either.
    assert dec001_proof.read_env(tmp_path / "proof.env")["CLERK_JWT_KEY"] == public


def test_dec001_tokens_are_session_tokens_the_api_accepts(dec001_proof: ModuleType, tmp_path: Path) -> None:
    """``proof.py probe`` signs in with the tokens it mints (``auth_rejections``), so each is a session token as Clerk
    issues one, the session category in its header included (AUTH-01). The API's verifier, built from ``proof.env``
    as the packaged runtime builds it, accepts the probe's valid token and refuses each of its negative cases."""
    keys = tmp_path / "keys"
    dec001_proof.cmd_env(
        argparse.Namespace(
            out=str(tmp_path / "proof.env"),
            keys=str(keys),
            port=3910,
            database_url="postgresql://unused@127.0.0.1:1/unused",
        )
    )
    env = dec001_proof.read_env(tmp_path / "proof.env")
    verifier = _verifier(
        make_settings(
            clerk_publishable_key=env["NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY"],
            clerk_authorized_parties=env["CLERK_AUTHORIZED_PARTIES"],
            clerk_jwt_key=env["CLERK_JWT_KEY"],
        )
    )
    proof = json.loads((keys / "proof.json").read_text(encoding="utf-8"))
    tokens = dec001_proof.Tokens(proof)
    sub = "user_proofauth0"
    valid = tokens.mint(sub)
    assert jwt.get_unverified_header(valid).get("cat") == "cl_B7d4PD111AAA"  # Clerk's session category, written out
    assert verifier.verify(valid).external_user_id == sub
    negatives = {
        "foreign_key": tokens.mint(sub, key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
        "expired": tokens.mint(sub, exp_offset=-600),
        "wrong_authorized_party": tokens.mint(sub, azp="https://attacker.invalid"),
        "alg_none": dec001_proof.unsigned_token({"sub": sub, "iss": proof["issuer"], "azp": proof["azp"]}),
    }
    for name, negative in negatives.items():
        with pytest.raises(AuthenticationError):
            verifier.verify(negative)
        # Refused for what the case names: every token the proof mints carries the category.
        assert jwt.get_unverified_header(negative).get("cat") == "cl_B7d4PD111AAA", name
