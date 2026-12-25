"""Identity configuration bounds."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from app.kernel.infrastructure.config import ConfigError
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.settings import CLERK_JWT_KEY_PROBLEM
from tests.conftest import make_settings

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_membership_staleness_is_capped_at_the_approved_bound() -> None:
    """TEN-07 fixes the bound at 300 s (DEC-009, ADR-0002); a shorter bound is allowed, a longer one is not."""
    assert make_settings().membership_max_staleness_seconds == 300
    assert make_settings(membership_max_staleness_seconds=60).membership_max_staleness_seconds == 60
    with pytest.raises(ConfigError, match="MEMBERSHIP_MAX_STALENESS_SECONDS"):
        make_settings(membership_max_staleness_seconds=301)


def test_clerk_reads_in_flight_stay_well_below_the_request_threads() -> None:
    """At least a read and the two requests that may always wait for it, so a page's parallel requests share it."""
    assert make_settings().clerk_max_concurrent_reads == 8
    for value in (3, 16):
        assert make_settings(clerk_max_concurrent_reads=value).clerk_max_concurrent_reads == value
    for value in (2, 17):
        with pytest.raises(ConfigError, match="CLERK_MAX_CONCURRENT_READS"):
            make_settings(clerk_max_concurrent_reads=value)


@pytest.mark.parametrize(
    "value",
    [
        "whsec_CANARY123",  # a truncated key: no whole number of bytes
        "whsec_",
        "whsec_CANARY!!!",  # not base64
        "whsec_CANARY#comment",  # svix would silently drop the "#" and verify with another key
        "whsec_CANARY12 CANARY12",  # only surrounding whitespace is a paste artifact
        "CANARY12",  # no prefix
    ],
)
def test_a_malformed_webhook_signing_secret_is_named_at_startup(value: str) -> None:
    """ENV-03: the variable is named, its value never shown, instead of a decoding error at container build."""
    with pytest.raises(ConfigError, match="CLERK_WEBHOOK_SIGNING_SECRET") as excinfo:
        make_settings(clerk_webhook_signing_secret=value)
    assert "CANARY" not in str(excinfo.value)


@pytest.mark.parametrize(
    "value",
    [
        "whsec_" + base64.b64encode(b"k" * 24).decode(),  # as Clerk shows it: no padding
        "whsec_" + base64.b64encode(b"test-only-clerk-signing-secret!!").decode(),  # padded
        "whsec_" + base64.b64encode(b"k" * 24).decode() + "\n",  # pasted with its line break
        "  whsec_" + base64.b64encode(b"k" * 24).decode() + " ",
    ],
)
def test_a_well_formed_webhook_signing_secret_is_accepted(value: str) -> None:
    settings = make_settings(clerk_webhook_signing_secret=value)
    assert settings.clerk_webhook_signing_secret is not None
    # svix accepts it too, trimmed as the module passes it.
    ClerkWebhookVerifier(settings.clerk_webhook_signing_secret.get_secret_value().strip())


def test_the_token_audience_is_optional_and_trimmed() -> None:
    """AUTH-01: unset (or empty) means `aud` is not checked; a value pasted with spaces around it is trimmed."""
    assert make_settings().clerk_audience is None
    assert make_settings(clerk_audience="").clerk_audience is None
    assert make_settings(clerk_audience="   ").clerk_audience is None
    assert make_settings(clerk_audience="  https://api.example.com \n").clerk_audience == "https://api.example.com"


# -- CLERK_JWT_KEY is a key both apps verify with (ENV-04) --------------------------------------


def public_pem(key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey | ed25519.Ed25519PrivateKey) -> str:
    return (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


RSA_2048 = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def test_the_instances_2048_bit_rsa_key_is_accepted_as_pasted() -> None:
    pem = public_pem(RSA_2048)
    for pasted in (pem, pem.strip(), pem.strip().replace("\n", "\\n")):  # a one-line variable carries \n escapes
        assert make_settings(clerk_jwt_key=pasted).clerk_jwt_key is not None


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(public_pem(ec.generate_private_key(ec.SECP256R1())), id="an EC key"),
        pytest.param(public_pem(ed25519.Ed25519PrivateKey.generate()), id="an Ed25519 key"),
        pytest.param(
            public_pem(rsa.generate_private_key(public_exponent=65537, key_size=1024)),  # noqa: S505 -- must be refused
            id="RSA 1024",
        ),
        pytest.param(public_pem(rsa.generate_private_key(public_exponent=65537, key_size=3072)), id="RSA 3072"),
        pytest.param(public_pem(rsa.generate_private_key(public_exponent=3, key_size=2048)), id="exponent 3"),
        pytest.param(
            RSA_2048.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.PKCS1).decode(),
            id="the right key framed as PKCS#1",
        ),
    ],
)
def test_a_key_the_web_proxy_cannot_verify_with_is_refused_with_the_fix(key: str) -> None:
    """The API would verify tokens with any of these; the proxy's SDK reads only a 2048-bit RSA key with the
    exponent 65537 in a PUBLIC KEY PEM, and with another refuses every session, so every page sends its visitor to
    sign in (T1 is the EC key)."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(clerk_jwt_key=key)
    assert CLERK_JWT_KEY_PROBLEM in str(excinfo.value)
    assert "Clerk Dashboard > API keys > Show JWT public key" in CLERK_JWT_KEY_PROBLEM
    assert "leave CLERK_JWT_KEY empty" in CLERK_JWT_KEY_PROBLEM


# -- The placeholder pair .env.example ships is refused on a preview (ENV-04) -----------------------

PLACEHOLDER_PUBLISHABLE = "pk_test_" + base64.b64encode(b"clerk.not-configured-yet.invalid$").decode()
PLACEHOLDER_SECRET = "sk_test_clerk_not_configured_yet"
PREVIEW = {"app_env": "preview", "app_base_url": "https://preview.example.com"}
REAL_PUBLISHABLE = "pk_test_" + base64.b64encode(b"example-app.clerk.accounts.dev$").decode()
REAL_SECRET = "sk_test_not_a_real_secret"


def problems_of(**overrides: str) -> str:
    try:
        make_settings(**overrides)
    except ConfigError as error:
        return str(error)
    return ""


@pytest.mark.parametrize(
    ("publishable", "secret", "named"),
    [
        pytest.param(
            PLACEHOLDER_PUBLISHABLE, PLACEHOLDER_SECRET, {"NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", "CLERK_SECRET_KEY"}
        ),
        pytest.param(PLACEHOLDER_PUBLISHABLE, REAL_SECRET, {"NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY"}),
        pytest.param(REAL_PUBLISHABLE, PLACEHOLDER_SECRET, {"CLERK_SECRET_KEY"}),
        pytest.param(REAL_PUBLISHABLE, REAL_SECRET, set()),
    ],
)
def test_the_placeholder_pair_is_refused_on_a_preview_with_what_to_set(
    publishable: str, secret: str, named: set[str]
) -> None:
    found = problems_of(**PREVIEW, clerk_publishable_key=publishable, clerk_secret_key=secret)
    for name in ("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", "CLERK_SECRET_KEY"):
        refused = f"{name} is the .env.example placeholder"
        assert (refused in found) == (name in named)
    if named:
        assert "set the" in found
        assert "of your Clerk development instance (Clerk Dashboard > API keys)" in found


def test_the_placeholder_pair_is_the_one_env_example_ships() -> None:
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    shipped = dict(
        line.split("=", 1)
        for line in example.splitlines()
        if line.startswith(("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=", "CLERK_SECRET_KEY="))
    )
    assert shipped == {
        "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY": PLACEHOLDER_PUBLISHABLE,
        "CLERK_SECRET_KEY": PLACEHOLDER_SECRET,
    }


def test_the_placeholder_pair_still_runs_the_template_locally() -> None:
    """Before a Clerk instance exists, ``pnpm dev`` starts with the pair, and the diagnostics say Clerk is not
    configured."""
    for env in ("local", "test"):
        assert (
            problems_of(app_env=env, clerk_publishable_key=PLACEHOLDER_PUBLISHABLE, clerk_secret_key=PLACEHOLDER_SECRET)
            == ""
        )


def test_only_the_placeholder_host_is_refused_on_a_preview() -> None:
    """The DEC-001 proof runs the API as a preview with its own issuer under .invalid and a key it signs with: that
    is no placeholder, and it is accepted."""
    proof = "pk_test_" + base64.b64encode(b"proof-dec-001.clerk.invalid$").decode()
    assert problems_of(**PREVIEW, clerk_publishable_key=proof, clerk_secret_key=REAL_SECRET) == ""


# -- CLERK_API_URL: where the secret key is sent ------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://api.clerk.com",  # the secret key in the clear
        "http://10.0.0.5:8080",
        "http://clerk-proxy.internal",
        "egress.example.com",  # no scheme
        "https://api.clerk.com/v1",  # every path then has /v1 twice: each read answers 404
        "https://api.clerk.com?x=1",
        "https://CANARY:secret@api.clerk.com",
        "http://[::ffff:127.0.0.1]:9",  # an IPv4 address written as an IPv6 one: some releases call it loopback
        "https://10.0.0.256",  # no address, though it has the shape of one
    ],
)
@pytest.mark.parametrize("app_env", ["local", "test", "preview", "production"])
def test_the_secret_key_is_sent_to_an_https_origin_only(url: str, app_env: str) -> None:
    """CLERK_SECRET_KEY goes to CLERK_API_URL on every membership read: never in the clear over a network, and never
    under a path, which would answer 404 for every user."""
    found = problems_of(app_env=app_env, clerk_api_url=url)
    assert "CLERK_API_URL must be an https origin" in found
    assert "CANARY" not in found
    assert url not in found


@pytest.mark.parametrize("url", ["https://api.clerk.com", "https://api.clerk.com/", "https://egress.example.com:8443"])
@pytest.mark.parametrize("app_env", ["local", "test", "preview", "production"])
def test_an_https_origin_is_accepted(url: str, app_env: str) -> None:
    assert "CLERK_API_URL" not in problems_of(app_env=app_env, clerk_api_url=url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9", "http://[::1]:9", "http://localhost:4010"])
def test_a_stub_on_this_machine_may_be_plain_http_outside_production(url: str) -> None:
    """Tests and the DEC-001 proof (which runs as a preview) point the API at a loopback port."""
    for app_env in ("local", "test", "preview"):
        assert "CLERK_API_URL" not in problems_of(app_env=app_env, clerk_api_url=url)
    assert "CLERK_API_URL must be an https origin" in problems_of(app_env="production", clerk_api_url=url)
