"""OBS-02 (decided by the owner on 2026-12-12): no Sentry event names a home folder through a stack frame's file path.

The SDK gives each frame the file's absolute path (``abs_path``), which on a developer's machine is in the home
folder and often names the account. The scrubbing hook sends it relative to the repository when the file is in it,
from the file's ``site-packages``, ``dist-packages`` or ``node_modules`` folder on when it is in one, and not at all
otherwise. ``filename`` stays as the SDK sets it (relative to the module's package), except where it is absolute or
names a home folder: then it gets the same rewrite, or keeps the file's name (decided by the owner on 2026-12-16).
A deployed bundle has no repository around it: its paths start with the API's folder in the repository, as a
checkout's do, so one Sentry code mapping serves both (decided by the owner on 2026-12-16). Mocked: a capturing
transport and the production hooks, no integration, so no library stays patched for the rest of the run. The files
of the frames below exist nowhere: the code is compiled under their names.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from app.kernel.infrastructure import observability
from app.kernel.infrastructure.config import REPO_ROOT
from app.kernel.infrastructure.observability import sentry_options
from tests.conftest import make_settings

DSN = "https://public@o0.ingest.example/0"
# An obviously made-up home folder, and a checkout of the repository in it.
HOME = "/home/example"
CHECKOUT = f"{HOME}/webapp-template"


class _Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]


@pytest.fixture
def sentry() -> Iterator[_Capture]:
    """The production options (``before_send`` included) with a capturing transport."""
    transport = _Capture()
    options = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))
    sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[])
    try:
        yield transport
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)


def compiled_at(path: str, module: str | None) -> Callable[[Callable[[], object]], object]:
    """A function whose code says it lives in ``path`` (and in ``module``, if given): it calls what it is given."""
    namespace: dict[str, Any] = {} if module is None else {"__name__": module}
    exec(compile("def call(then):\n    return then()\n", path, "exec"), namespace)  # noqa: S102 - a fixed literal
    call: Callable[[Callable[[], object]], object] = namespace["call"]
    return call


def fail() -> None:
    json.loads("{")  # raises in the standard library


def frames_of(event: dict[str, Any]) -> list[dict[str, Any]]:
    return [frame for value in event["exception"]["values"] for frame in value["stacktrace"]["frames"]]


def capture_through(*calls: Callable[[Callable[[], object]], object]) -> None:
    """Raises through ``calls``, outermost first, then the standard library, and reports it to Sentry."""

    def through(index: int) -> object:
        return calls[index](lambda: through(index + 1)) if index < len(calls) else fail()

    try:
        through(0)
    except ValueError as error:
        sentry_sdk.capture_exception(error)
    sentry_sdk.flush(timeout=2)


def test_the_frame_root_is_the_repository_in_a_checkout() -> None:
    """Tests run in a checkout, so the root is the repository's; a deployed bundle has none and uses its own root."""
    assert REPO_ROOT is not None
    root = observability._FRAME_ROOT
    assert root == f"{REPO_ROOT}{os.sep}"
    assert observability._FRAME_PREFIX == "", "a path relative to the repository starts with the API's folder already"


@pytest.mark.parametrize(
    ("path", "kept"),
    [
        pytest.param(f"{CHECKOUT}/apps/api/app/kernel/jobs.py", "apps/api/app/kernel/jobs.py", id="in the repository"),
        pytest.param(
            f"{CHECKOUT}/apps/api/.venv/lib/python3.12/site-packages/starlette/routing.py",
            "apps/api/.venv/lib/python3.12/site-packages/starlette/routing.py",
            id="a dependency installed in the repository",
        ),
        pytest.param(
            f"{HOME}/.local/share/uv/python/cpython-3.12/lib/python3.12/site-packages/starlette/routing.py",
            "site-packages/starlette/routing.py",
            id="a dependency installed in the home folder",
        ),
        pytest.param(
            "/usr/lib/python3/dist-packages/yaml/__init__.py", "dist-packages/yaml/__init__.py", id="a system package"
        ),
        pytest.param(
            f"{HOME}/.cache/node_modules/.pnpm/a@1/node_modules/a/x.py",
            "node_modules/.pnpm/a@1/node_modules/a/x.py",
            id="from the first package folder on",
        ),
        pytest.param(f"{HOME}/.local/share/uv/python/lib/python3.12/json/decoder.py", None, id="the standard library"),
        pytest.param(f"{CHECKOUT}-other/app/x.py", None, id="a folder whose name starts like the repository's"),
        pytest.param(f"{HOME}/site-packages", None, id="a file named like a package folder"),
    ],
)
def test_a_frame_path_keeps_no_home_folder(monkeypatch: pytest.MonkeyPatch, path: str, kept: str | None) -> None:
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    assert observability._frame_path(path) == kept


def test_the_frames_of_an_error_carry_no_home_folder(sentry: _Capture, monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the SDK and the production hook: a checkout in a home folder, a dependency there, a script there with
    no module, and the standard library (wherever this interpreter keeps it)."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    capture_through(
        # The package of its module (app) is elsewhere: the SDK's filename falls back to the path without its "/".
        compiled_at(f"{CHECKOUT}/apps/api/app/kernel/fake_jobs.py", "app.kernel.fake_jobs"),
        # A package that is not loaded: the SDK's filename falls back to the absolute path.
        compiled_at(f"{HOME}/.venv/lib/python3.12/site-packages/fakepkg/client.py", "fakepkg.client"),
        # No module at all: the same.
        compiled_at(f"{HOME}/scripts/helper.py", None),
    )
    [event] = sentry.events
    sent = json.dumps(event)
    assert HOME not in sent
    assert HOME.lstrip("/") not in sent
    assert str(Path.home()) not in sent or len(str(Path.home())) < 8
    paths = [(frame.get("abs_path"), frame["filename"]) for frame in frames_of(event) if frame["function"] == "call"]
    assert paths == [
        ("apps/api/app/kernel/fake_jobs.py", "apps/api/app/kernel/fake_jobs.py"),
        ("site-packages/fakepkg/client.py", "site-packages/fakepkg/client.py"),
        (None, "helper.py"),
    ]
    # The standard library's frames keep the name the SDK gives them and no absolute path.
    decoder = [frame for frame in frames_of(event) if frame.get("module") == "json.decoder"]
    assert decoder, "the standard library's frames were sent"
    assert [(frame["filename"], "abs_path" in frame) for frame in decoder] == [("json/decoder.py", False)] * len(
        decoder
    )


@pytest.mark.parametrize(
    ("path", "module", "sent"),
    [
        pytest.param(f"{HOME}/x/../proj/app/foo.py", "app.kernel.fake", (None, "foo.py"), id="a .. segment"),
        pytest.param(f"{HOME}//proj/app/foo.py", "app.kernel.fake", (None, "foo.py"), id="a doubled separator"),
        pytest.param(f"{HOME}/./proj/app/foo.py", "app.kernel.fake", (None, "foo.py"), id="a . segment"),
        pytest.param(f"/{HOME}/proj/app/foo.py", "app.kernel.fake", (None, "foo.py"), id="a leading //"),
        pytest.param(
            f"{HOME}/x/../webapp-template/apps/api/app/foo.py",
            "app.kernel.fake",
            ("apps/api/app/foo.py", "apps/api/app/foo.py"),
            id="a .. segment into the repository",
        ),
        pytest.param(
            f"{HOME}/.venv/lib/python3.12/site-packages/x/../fakepkg/client.py",
            "fakepkg.client",
            ("site-packages/fakepkg/client.py", "site-packages/fakepkg/client.py"),
            id="a .. segment inside a package folder",
        ),
        pytest.param(f"/opt/site-packages/../..{HOME}/x.py", None, (None, "x.py"), id="a .. out of a package folder"),
    ],
)
def test_a_code_path_that_is_not_normalized_keeps_no_home_folder(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch, path: str, module: str | None, sent: tuple[str | None, str]
) -> None:
    """The SDK normalizes ``abs_path`` (``os.path.abspath``), but where ``filename`` falls back to the code's own path
    it takes that path as compiled: ``..``, ``.`` and doubled separators stay. Both are compared and rewritten
    normalized, so neither keeps the home folder, and ``..`` cannot climb back out of the repository or a package
    folder."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    capture_through(compiled_at(path, module))
    [event] = sentry.events
    assert HOME.lstrip("/") not in json.dumps(event)
    [frame] = [frame for frame in frames_of(event) if frame["function"] == "call"]
    assert (frame.get("abs_path"), frame["filename"]) == sent


def test_a_frame_in_the_repository_is_sent_relative_to_it(sentry: _Capture) -> None:
    """With the root this process finds: this test's own frame, under the real repository."""
    capture_through()
    [event] = sentry.events
    [own] = [frame for frame in frames_of(event) if frame["function"] == "capture_through"]
    assert own["abs_path"] == "apps/api/tests/unit/test_sentry_frame_paths.py"
    assert own["filename"] == "tests/unit/test_sentry_frame_paths.py", "the SDK's own filename is kept"
    assert own["context_line"].strip() == "through(0)", "the source context the SDK read is kept"
    assert REPO_ROOT is not None
    assert str(REPO_ROOT) not in json.dumps(event)
    assert all(not frame.get("abs_path", "").startswith("/") for frame in frames_of(event))


def test_every_stack_trace_of_an_event_is_rewritten_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The logging integration puts a stack in ``threads``, and the event protocol has a top-level ``stacktrace``:
    each frame there loses its local variables and its home folder, as an exception's does. Scrubbing twice changes
    nothing more."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    hook = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))["before_send"]

    def frames() -> dict[str, Any]:
        local = {"vars": {"count": "3"}}
        return {
            "frames": [
                {"filename": "app/kernel/jobs.py", "abs_path": f"{CHECKOUT}/apps/api/app/kernel/jobs.py"} | local,
                {"filename": "asyncio/events.py", "abs_path": f"{HOME}/python/lib/python3.12/asyncio/events.py"},
                {"filename": f"{HOME}/bin/tool.py", "abs_path": f"{HOME}/bin/tool.py", "module": None} | local,
                {"filename": f"{CHECKOUT}/x.py".lstrip("/"), "abs_path": f"{CHECKOUT}/x.py", "module": "y.x"},
                {"filename": "<frozen importlib._bootstrap>", "abs_path": f"{HOME}/<frozen importlib._bootstrap>"},
            ]
        }

    event = {
        "level": "error",
        "threads": {"values": [{"stacktrace": frames(), "current": True}]},
        "stacktrace": frames(),
        "exception": {"values": [{"type": "ValueError", "value": "x", "stacktrace": frames()}]},
    }
    scrubbed = hook(copy.deepcopy(event), {})
    assert HOME.lstrip("/") not in json.dumps(scrubbed)
    expected = [
        {"filename": "app/kernel/jobs.py", "abs_path": "apps/api/app/kernel/jobs.py"},
        {"filename": "asyncio/events.py"},
        {"filename": "tool.py", "module": None},
        {"filename": "x.py", "abs_path": "x.py", "module": "y.x"},
        {"filename": "<frozen importlib._bootstrap>"},
    ]
    assert scrubbed["threads"]["values"][0]["stacktrace"]["frames"] == expected
    assert scrubbed["stacktrace"]["frames"] == expected
    assert scrubbed["exception"]["values"][0]["stacktrace"]["frames"] == expected
    assert hook(copy.deepcopy(scrubbed), {}) == scrubbed


def test_a_deployed_bundle_sends_paths_relative_to_its_own_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a repository (a deployed bundle holds index.py and app/ at its root), the root is the bundle's."""
    monkeypatch.setattr(observability, "REPO_ROOT", None)
    assert observability._frame_root() == f"{Path(observability.__file__).absolute().parents[3]}{os.sep}"
    assert observability._frame_prefix() == "apps/api/", "a deployed path starts where a checkout's does"
    monkeypatch.setattr(observability, "REPO_ROOT", Path("/"))
    assert observability._frame_root() is None, "the filesystem root holds every home folder"
    # Normalized, as the frame paths compared with it are.
    monkeypatch.setattr(observability, "REPO_ROOT", Path(f"{CHECKOUT}/apps/.."))
    assert observability._frame_root() == f"{CHECKOUT}/"
    monkeypatch.setattr(observability, "REPO_ROOT", Path("/srv/.."))
    assert observability._frame_root() is None


@pytest.mark.parametrize(
    ("frame", "sent"),
    [
        pytest.param(
            {
                "filename": "home/example/.cache/json/fake_cache.py",
                "abs_path": f"{HOME}/.cache/json/fake_cache.pyc",
                "module": "json.fake_cache",
            },
            (None, "fake_cache.py"),
            id="compiled to a .pyc in a home folder",
        ),
        pytest.param(
            {
                "filename": f"{CHECKOUT}/apps/api/app/fake.py".lstrip("/"),
                "abs_path": f"{CHECKOUT}/apps/api/app/fake.pyc",
                "module": "app.fake",
            },
            ("apps/api/app/fake.pyc", "apps/api/app/fake.py"),
            id="the repository in a home folder",
        ),
        pytest.param(
            {
                "filename": "home/example/.venv/lib/python3.12/site-packages/fakepkg/client.py",
                "abs_path": f"{HOME}/.venv/lib/python3.12/site-packages/fakepkg/client.pyc",
                "module": "fakepkg.client",
            },
            ("site-packages/fakepkg/client.pyc", "site-packages/fakepkg/client.py"),
            id="a dependency in a home folder",
        ),
        pytest.param(
            {"filename": "Users/example/scripts/tool.py", "abs_path": "/opt/tools/tool.py", "module": "tools.tool"},
            (None, "tool.py"),
            id="a home folder on macOS",
        ),
        pytest.param({"filename": "root/scripts/tool.py", "module": "scripts.tool"}, (None, "tool.py"), id="root's"),
        pytest.param(
            {"filename": "srv/../home/example/tool.py", "module": "scripts.tool"},
            (None, "tool.py"),
            id="a .. that climbs into a home folder",
        ),
        pytest.param(
            {"filename": "var/lib/example/tool.py", "module": "scripts.tool"},
            (None, "tool.py"),
            id="the account's own home folder, wherever it is",
        ),
        pytest.param(
            {
                "filename": "home/templatetags/tags.py",
                "abs_path": "/srv/site/home/templatetags/tags.py",
                "module": "home.templatetags.tags",
            },
            (None, "home/templatetags/tags.py"),
            id="kept: the path in a package named home",
        ),
        pytest.param(
            {
                "filename": "app/kernel/jobs.py",
                "abs_path": f"{CHECKOUT}/apps/api/app/kernel/jobs.py",
                "module": "app.kernel.jobs",
            },
            ("apps/api/app/kernel/jobs.py", "app/kernel/jobs.py"),
            id="kept: the path in its module's package",
        ),
    ],
)
def test_a_filename_that_names_a_home_folder_gets_the_rewrite_of_abs_path(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch, frame: dict[str, Any], sent: tuple[str | None, str]
) -> None:
    """A relative ``filename`` that names a home folder (``/home/<account>/``, ``/Users/<account>/``, ``/root/``, or
    the home folder of the account the process runs as) once read from the filesystem's root gets the rewrite
    ``abs_path`` gets, or keeps the file's name. The SDK makes one when the code's own path is in a home folder and
    differs from ``abs_path`` (compiled to ``.pyc``, compiled under a relative path). The path relative to a module's
    package stays, even for a package named like a home folder's parent."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    monkeypatch.setattr(observability, "_HOME_FOLDER", "/var/lib/example/")
    sentry_sdk.capture_event({"level": "error", "threads": {"values": [{"stacktrace": {"frames": [dict(frame)]}}]}})
    sentry_sdk.flush(timeout=2)
    [event] = sentry.events
    assert HOME.lstrip("/") not in json.dumps(event)
    [scrubbed] = event["threads"]["values"][0]["stacktrace"]["frames"]
    assert (scrubbed.get("abs_path"), scrubbed["filename"]) == sent
    again = copy.deepcopy(scrubbed)
    observability._scrub_frame_paths(again)
    assert again == scrubbed, "a frame rewritten once stays as it is"


# A repository outside every home folder, as on a build machine or a server.
SERVER_CHECKOUT = "/srv/webapp-template"


@pytest.mark.parametrize(
    ("frame", "sent"),
    [
        pytest.param(
            {
                "filename": "/opt/tools/fakeabsolute/fake_tool.py",
                "abs_path": "/opt/tools/fakeabsolute/fake_tool.pyc",
                "module": "fakeabsolute.fake_tool",
            },
            (None, "fake_tool.py"),
            id="outside the repository and every package folder",
        ),
        pytest.param(
            {
                "filename": f"{SERVER_CHECKOUT}/apps/api/tools/fake_tool.py",
                "abs_path": f"{SERVER_CHECKOUT}/apps/api/tools/fake_tool.pyc",
                "module": "fakeabsolute.fake_tool",
            },
            ("apps/api/tools/fake_tool.pyc", "apps/api/tools/fake_tool.py"),
            id="in the repository",
        ),
        pytest.param(
            {
                "filename": "/usr/lib/python3/dist-packages/fakeabsolute/client.py",
                "abs_path": "/usr/lib/python3/dist-packages/fakeabsolute/client.pyc",
                "module": "fakeabsolute.client",
            },
            ("dist-packages/fakeabsolute/client.pyc", "dist-packages/fakeabsolute/client.py"),
            id="in a package folder",
        ),
        pytest.param(
            {"filename": "/opt/tools/fakeabsolute/fake_tool.py", "module": "fakeabsolute.fake_tool"},
            (None, "fake_tool.py"),
            id="without an abs_path",
        ),
    ],
)
def test_an_absolute_filename_gets_the_rewrite_of_abs_path(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch, frame: dict[str, Any], sent: tuple[str | None, str]
) -> None:
    """An absolute ``filename`` gets the rewrite ``abs_path`` gets, or keeps the file's name, even outside every home
    folder and when it is not ``abs_path`` (decided by the owner on 2026-12-16): it says where the machine keeps the
    file. The SDK makes one of the code's own path when the module's package is not imported, minus the ``c`` of a
    ``.pyc``."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{SERVER_CHECKOUT}/")
    monkeypatch.setattr(observability, "_HOME_FOLDER", "/var/lib/example/")
    sentry_sdk.capture_event({"level": "error", "threads": {"values": [{"stacktrace": {"frames": [dict(frame)]}}]}})
    sentry_sdk.flush(timeout=2)
    [event] = sentry.events
    [scrubbed] = event["threads"]["values"][0]["stacktrace"]["frames"]
    assert (scrubbed.get("abs_path"), scrubbed["filename"]) == sent
    assert not any(os.path.isabs(path) for path in (scrubbed.get("abs_path", ""), scrubbed["filename"]))
    again = copy.deepcopy(scrubbed)
    observability._scrub_frame_paths(again)
    assert again == scrubbed, "a frame rewritten once stays as it is"


def test_an_absolute_filename_the_sdk_makes_keeps_the_files_name_only(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the SDK: code compiled to a ``.pyc`` outside every home folder, in a package that is not imported. The
    SDK's ``filename`` is then the code's absolute path without the ``c``, which is not ``abs_path``."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    monkeypatch.setattr(observability, "_HOME_FOLDER", "/var/lib/example/")
    assert "fakeabsolute" not in sys.modules
    capture_through(compiled_at("/opt/tools/fakeabsolute/fake_tool.pyc", "fakeabsolute.fake_tool"))
    [event] = sentry.events
    [frame] = [frame for frame in frames_of(event) if frame["function"] == "call"]
    assert frame["filename"] == "fake_tool.py"
    assert "abs_path" not in frame
    assert "/opt/tools" not in json.dumps(event)


@pytest.mark.parametrize(
    ("path", "sent"),
    [
        pytest.param("/srv/runner/work/fake_runner.py", (None, "fake_runner.py"), id="outside the repository"),
        pytest.param(
            f"{SERVER_CHECKOUT}/apps/api/tools/fake_runner.py",
            ("apps/api/tools/fake_runner.py", "apps/api/tools/fake_runner.py"),
            id="in the repository",
        ),
    ],
)
def test_a_filename_that_is_abs_path_without_its_separator_gets_the_rewrite_of_abs_path(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch, path: str, sent: tuple[str | None, str]
) -> None:
    """Through the SDK, outside every home folder: the module's package (``app``) is imported from elsewhere, so the
    SDK's ``filename`` falls back to the code's path without its leading separator. That is ``abs_path`` (compared
    normalized), which says where the machine keeps the file as an absolute ``filename`` does: it gets the same
    rewrite, or keeps the file's name."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{SERVER_CHECKOUT}/")
    monkeypatch.setattr(observability, "_HOME_FOLDER", "/var/lib/example/")
    capture_through(compiled_at(path, "app.kernel.fake_runner"))
    [event] = sentry.events
    [frame] = [frame for frame in frames_of(event) if frame["function"] == "call"]
    assert (frame.get("abs_path"), frame["filename"]) == sent
    assert path.lstrip("/") not in json.dumps(event)


@pytest.mark.parametrize(
    ("path", "module", "filename"),
    [
        pytest.param(f"{HOME}/.cache/json/fake_cache.pyc", "json.fake_cache", "fake_cache.py", id="a .pyc"),
        pytest.param("home/example/templates/fake_view.py", "json.fake_view", "fake_view.py", id="a relative path"),
    ],
)
def test_code_compiled_in_a_home_folder_keeps_it_out_of_its_filename(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch, path: str, module: str, filename: str
) -> None:
    """Through the SDK: the code's own path differs from the ``abs_path`` the SDK makes of it (which loses its ``c``,
    or becomes absolute in the working directory), so ``filename``, the code's path without its leading separator,
    is not ``abs_path``'s: it names the home folder all the same, and is rewritten."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", f"{CHECKOUT}/")
    capture_through(compiled_at(path, module))
    [event] = sentry.events
    assert HOME.lstrip("/") not in json.dumps(event)
    [frame] = [frame for frame in frames_of(event) if frame["function"] == "call"]
    assert frame["filename"] == filename
    assert "abs_path" not in frame


def test_the_home_folder_is_the_accounts_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """Normalized, with a separator at its end; none where there is none to find, or where it is the filesystem's root,
    which holds everything."""
    assert observability._home_folder() == observability._HOME_FOLDER
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: Path("/var/lib/example/../example")))
    assert observability._home_folder() == "/var/lib/example/"
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: Path("/")))
    assert observability._home_folder() is None

    def no_home(_cls: type[Path]) -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", classmethod(no_home))
    assert observability._home_folder() is None


def test_the_api_folder_is_the_api_services_root() -> None:
    """A deployed bundle's root is the API service's root (vercel.json), which is this folder of the repository."""
    assert REPO_ROOT is not None
    config = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["services"]["api"]["root"] == observability.API_FOLDER
    api = Path(observability.__file__).absolute().parents[3]
    assert api.relative_to(REPO_ROOT).as_posix() == observability.API_FOLDER


@pytest.mark.parametrize(
    ("path", "kept"),
    [
        pytest.param("/var/task/app/kernel/jobs.py", "apps/api/app/kernel/jobs.py", id="the API's code"),
        pytest.param("/var/task/index.py", "apps/api/index.py", id="the entrypoint"),
        pytest.param(
            "/var/task/_vendor/starlette/routing.py",
            "apps/api/_vendor/starlette/routing.py",
            id="a dependency the bundle carries",
        ),
        pytest.param(
            "/var/lang/lib/python3.12/site-packages/fakepkg/x.py", "site-packages/fakepkg/x.py", id="the runtime's"
        ),
        pytest.param("/var/lang/lib/python3.12/json/decoder.py", None, id="the standard library"),
        pytest.param("/var/task-other/app/x.py", None, id="a folder whose name starts like the root's"),
    ],
)
def test_a_deployed_frame_path_starts_with_the_api_folder(
    monkeypatch: pytest.MonkeyPatch, path: str, kept: str | None
) -> None:
    """In a deployed bundle (root ``/var/task``), a file under the root is sent as the API's folder in the repository
    followed by its path from the root: the path a checkout sends for the same file."""
    monkeypatch.setattr(observability, "_FRAME_ROOT", "/var/task/")
    monkeypatch.setattr(observability, "_FRAME_PREFIX", "apps/api/")
    assert observability._frame_path(path) == kept


# Raises in the API's code, called from a dependency the bundle carries, and prints what Sentry was sent.
DEPLOYED = """
import json, sys
sys.path.insert(0, VENDOR)  # as the runtime's entry point does for the bundled dependencies
import fakevendor
import sentry_sdk
from sentry_sdk.transport import Transport
from app.kernel.infrastructure import config, observability
from app.settings import load_settings

class Capture(Transport):
    def __init__(self):
        super().__init__()
        self.events = []
    def capture_envelope(self, envelope):
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]

transport = Capture()
options = observability.sentry_options(load_settings())
sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[])
try:
    fakevendor.call(lambda: observability.sentry_options(None))
except AttributeError as error:
    sentry_sdk.capture_exception(error)
sentry_sdk.flush(timeout=2)
print(json.dumps({"repo_root": str(config.REPO_ROOT), "events": transport.events}))
"""


def test_a_deployed_bundle_sends_the_paths_a_checkout_sends(tmp_path: Path) -> None:
    """The API copied as ``vercel build`` lays it out (``index.py``, ``app/`` and the bundled dependencies at the
    function's root, no repository around it), with the production options: a frame of the API's code is sent as a
    checkout sends it, and nothing of the bundle's own location is sent."""
    api = Path(observability.__file__).absolute().parents[3]
    task = tmp_path / "var" / "task"
    shutil.copytree(api / "app", task / "app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(api / "index.py", task / "index.py")
    vendor = task / "_vendor"
    (vendor / "fakevendor").mkdir(parents=True)
    (vendor / "fakevendor" / "__init__.py").write_text("def call(then):\n    return then()\n", encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "APP_ENV": "test",
        "DATABASE_URL": "postgresql://app:unused@127.0.0.1:1/unused",  # never connected
        "ERROR_REPORTING_MODE": "sandbox",
        "SENTRY_DSN": DSN,
    }
    result = subprocess.run(  # noqa: S603 (fixed interpreter and script)
        [sys.executable, "-c", f"VENDOR = {str(vendor)!r}\n{DEPLOYED}"],
        cwd=task,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    sent = json.loads(result.stdout.strip().splitlines()[-1])
    assert sent["repo_root"] == "None", "the bundle has no repository around it"
    [event] = sent["events"]
    assert str(tmp_path) not in json.dumps(event)
    paths = {frame.get("module"): frame.get("abs_path") for frame in frames_of(event)}
    assert REPO_ROOT is not None
    checkout = Path(observability.__file__).absolute().relative_to(REPO_ROOT).as_posix()
    assert checkout == "apps/api/app/kernel/infrastructure/observability.py"
    assert paths["app.kernel.infrastructure.observability"] == checkout
    assert paths["fakevendor"] == "apps/api/_vendor/fakevendor/__init__.py"
