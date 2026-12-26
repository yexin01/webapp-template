"""What a cold start loads. A serverless function imports everything its entry point reaches before it answers its
first request, so a dependency that only one route, or one mode, needs is imported where it is needed.

Each check starts a fresh interpreter, because this test session has imported everything already, and builds the
application as ``index.py`` does, with no ``.env`` file.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[2]
WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"test-only-clerk-signing-secret!!").decode()

# Builds the app, then verifies one signed Clerk delivery, and prints the top-level packages loaded before and after.
PROBE = """
import base64, hashlib, hmac, json, sys, time

from app.bootstrap import build_container, create_app
from app.settings import load_settings

def loaded():
    return sorted({name.split(".")[0] for name in sys.modules})

settings = load_settings(_env_file=None)
create_app(build_container(settings))
at_start = loaded()

from app.modules.identity.adapters.clerk import ClerkWebhookVerifier

body = b'{"type": "user.updated", "data": {}}'
stamp = str(int(time.time()))
secret = settings.clerk_webhook_signing_secret.get_secret_value()
key = base64.b64decode(secret.removeprefix("whsec_"))
digest = hmac.new(key, f"msg_1.{stamp}.".encode() + body, hashlib.sha256).digest()
headers = {"svix-id": "msg_1", "svix-timestamp": stamp, "svix-signature": "v1," + base64.b64encode(digest).decode()}
event = ClerkWebhookVerifier(secret).verify(body, headers)
print(json.dumps({"at_start": at_start, "after_delivery": loaded(), "event_type": event.event_type}))
"""


def start(**variables: str) -> dict[str, object]:
    """What a fresh interpreter loads to build the application with ``variables`` and nothing else configured."""
    env = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ}
    env.update(
        APP_ENV="test",
        DATABASE_URL="postgresql://unused:unused@127.0.0.1:1/unused",
        CLERK_WEBHOOK_SIGNING_SECRET=WEBHOOK_SECRET,
        **variables,
    )
    done = subprocess.run(  # noqa: S603 - our own interpreter and script
        [sys.executable, "-c", PROBE], cwd=API_DIR, env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_svix_is_loaded_by_the_first_delivery_and_not_by_the_start() -> None:
    run = start()

    assert "svix" not in run["at_start"]
    assert "svix" in run["after_delivery"]
    assert run["event_type"] == "user.updated"


# pack:files:start
def test_the_pdf_library_is_left_to_the_process_that_reads_files() -> None:
    """A file is read in a child process (FILE-06), so the API's own start loads no reader and no library of one."""
    run = start()

    assert "pypdf" not in run["at_start"]


# pack:files:end
# pack:posthog:start
def test_the_analytics_sdk_is_loaded_at_the_start_only_when_analytics_is_on() -> None:
    off = start()
    on = start(ANALYTICS_MODE="sandbox", NEXT_PUBLIC_POSTHOG_KEY="phc_test_only_not_a_real_key")

    assert "posthog" not in off["at_start"]
    assert "posthog" in on["at_start"], "an app that sends analytics builds its client, and pays for it, at the start"


# pack:posthog:end
