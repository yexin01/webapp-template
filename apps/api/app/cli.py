"""Maintenance commands: ``python -m app.cli <command>``.

Destructive and development-only commands refuse non-local databases, need
``APP_ENV`` set to local or test, and need ``--yes`` (ENV-05).
``migrate``, ``seed``, ``reset``, and ``api-login`` connect as the schema owner:
``MIGRATION_DATABASE_URL``, or ``DATABASE_URL`` when it is not set.
``migrate --plan`` only reads, and exits 1 when ``migrate`` would refuse.
``check-config`` only loads the settings; ``diagnose`` runs the integration probes without signing in (see app.doctor).
``job <name>`` runs any registered job (the same ones Vercel Cron calls).
"""

from __future__ import annotations

import argparse
import dataclasses  # pack:stripe
import getpass
import json
import logging  # pack:backoffice
import os
import re  # pack:stripe
import sys
import uuid  # pack:backoffice
from pathlib import Path
from uuid import UUID  # pack:stripe

import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import (
    ConfigError,
    load_database_url,
    load_migration_database_url,
    require_development_environment,
    secret,  # pack:stripe
)
from app.kernel.infrastructure.db import DATABASE_UNAVAILABLE
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE  # pack:backoffice
from app.modules.backoffice.domain import MAX_RETRIED_AT_ONCE, DeadEvent  # pack:backoffice
from app.settings import load_settings


def _database_url(args: argparse.Namespace) -> str:
    url = load_migration_database_url()
    if not migrations.is_local_database(url) and not getattr(args, "allow_remote", False):
        raise migrations.UnsafeTargetError(
            "The database is not local. Re-run with --allow-remote only with explicit owner authorization."
        )
    return url


def cmd_migrate(args: argparse.Namespace) -> int:
    url = _database_url(args)  # a plan reads the database too, so it needs the same --allow-remote
    if getattr(args, "plan", False):
        plan = migrations.plan(url)
        print(plan.report())
        return 1 if plan.problems else 0
    applied = migrations.migrate(url)
    print(json.dumps({"applied": applied}))
    return 0


def _login_password() -> str:
    """The runtime login's password: ``API_DB_PASSWORD``, else typed twice. Never echoed or written anywhere."""
    password = os.environ.get("API_DB_PASSWORD", "")
    if password:
        return password
    if not sys.stdin.isatty():
        raise ConfigError("Set API_DB_PASSWORD, or run this command in a terminal to type the password.")
    password = getpass.getpass(f"New password for {migrations.APP_LOGIN_ROLE}: ")
    if getpass.getpass("Repeat it: ") != password:
        raise ConfigError("The two passwords differ.")
    return password


def cmd_api_login(args: argparse.Namespace) -> int:
    url = _database_url(args)
    migrations.enable_api_login(url, _login_password(), migrations.APP_LOGIN_ROLE)
    print(json.dumps({"login_role": migrations.APP_LOGIN_ROLE, "login": True}))
    template = migrations.runtime_url_template(url, migrations.APP_LOGIN_ROLE)
    where = f"postgresql://{migrations.APP_LOGIN_ROLE}:<password>@<same host, port, and database>"
    pooler = (
        f" Port {migrations.TRANSACTION_POOLER_PORT} is Supabase's Transaction pooler, which the API needs; "
        "the Session pooler (port 5432) is for migrations."
        if template and migrations.is_supabase_pooler(url)
        else ""
    )
    print(
        f"{migrations.APP_LOGIN_ROLE} can log in. In the environment where the API runs, set DATABASE_URL to "
        f"{template or where} (percent-encode special characters in the password).{pooler} "
        "Keep MIGRATION_DATABASE_URL out of that environment.",
        file=sys.stderr,
    )
    return 0


def _confirmed(args: argparse.Namespace, refusal: str) -> bool:
    """ENV-05: destructive commands run only with an explicit ``--yes``, checked after the target guards."""
    if not args.yes:
        print(refusal, file=sys.stderr)
    return bool(args.yes)


def cmd_seed(args: argparse.Namespace) -> int:
    require_development_environment("seed synthetic data")
    url = _database_url(args)
    if not _confirmed(args, "Refusing to seed without --yes. This writes synthetic rows into the local database."):
        return 2
    migrations.seed(url)
    print(json.dumps({"seeded": True}))
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    require_development_environment("reset the database")
    url = _database_url(args)
    if not _confirmed(args, "Refusing to reset without --yes. This drops all local application data."):
        return 2
    migrations.reset(url)
    migrations.migrate(url)
    if args.seed:
        migrations.seed(url)
    print(json.dumps({"reset": True, "seeded": bool(args.seed)}))
    return 0


# pack:stripe:start
def cmd_reconcile(args: argparse.Namespace) -> int:
    """Compare billing records with Stripe: a dry run unless ``--apply`` is given (BILL-19)."""
    from app.bootstrap import bootstrap

    container = bootstrap()
    try:
        report = container.billing.service.reconcile(user_id=UUID(args.user) if args.user else None, apply=args.apply)
    finally:
        container.close()
    print(
        json.dumps(
            {
                "applied": report.applied,
                "customers_checked": report.customers_checked,
                "divergences": [dataclasses.asdict(d) | {"user_id": str(d.user_id)} for d in report.divergences],
                "unlinked_customers": report.unlinked_customers,
                "rejected_customers": report.rejected_customers,
                "unavailable_customers": report.unavailable_customers,
            },
            indent=2,
        )
    )
    return 1 if report.unavailable_customers else 0


def cmd_setup_stripe(args: argparse.Namespace) -> int:
    """Create the Pro product and prices in a Stripe sandbox, then print the .env lines (it never writes .env)."""
    from app.modules.billing.adapters import stripe_setup

    require_development_environment("set up Stripe")
    key = secret(stripe_setup.StripeSetupSettings().stripe_secret_key)
    try:
        stripe_setup.run(key, stripe_setup.Amounts(args.currency, args.monthly, args.yearly))
    except stripe_setup.SetupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


# pack:stripe:end
def cmd_check_config(args: argparse.Namespace) -> int:
    from app import doctor

    return doctor.check_config(args.env_file)


def cmd_diagnose(args: argparse.Namespace) -> int:
    from app import doctor

    return doctor.diagnose(args.env_file, args.send_test_events)


def cmd_job(args: argparse.Namespace) -> int:
    from app.bootstrap import bootstrap

    container = bootstrap()
    try:
        if args.name is None:
            jobs = [
                {"name": j.name, "schedule": j.schedule, "description": j.description}
                for j in container.kernel.jobs.all()
            ]
            print(json.dumps(jobs, indent=2))
            return 0
        job = container.kernel.jobs.get(args.name)
        if job is None:
            print(f"Unknown job: {args.name}", file=sys.stderr)
            return 2
        summary = dict(job.run())
    finally:
        container.close()
    print(json.dumps({"job": args.name, "summary": summary}))
    return 0


# pack:feature-flags:start
def cmd_flags(args: argparse.Namespace) -> int:
    """List, set or clear the feature flags' rules (FLAG-03). It connects as the API does, changes a rule as the
    worker, and writes each change to the audit log with the value before and after (ADM-01)."""
    from app.bootstrap import bootstrap
    from app.kernel.errors import InvalidRequestError
    from app.modules.feature_flags.domain import change_line, listing_lines

    if not migrations.is_local_database(load_database_url()) and not args.allow_remote:
        raise migrations.UnsafeTargetError(
            "The database is not local. Re-run with --allow-remote only with explicit owner authorization."
        )
    container = bootstrap()
    try:
        service = container.feature_flags.service
        if args.flags_command == "list":
            lines = [line for listing in service.listing() for line in listing_lines(listing)]
        elif args.flags_command == "set":
            on, organization, user = args.state == "on", args.org, args.user
            change = service.set_rule(args.key, on=on, percent=args.percent, organization=organization, user=user)
            lines = [change_line(change)]
        else:
            change = service.clear_rule(args.key, organization=args.org, user=args.user, undeclared=args.undeclared)
            lines = [change_line(change)]
    except InvalidRequestError as exc:
        print(exc.public_message, file=sys.stderr)
        return 2
    finally:
        container.close()
    for line in lines:
        print(line)
    return 0


# pack:feature-flags:end
# pack:api-keys:start
def cmd_api_keys(args: argparse.Namespace) -> int:
    """End every API key of one user, in every context (KEY-06): for an account that is suspect. Each end is written to
    the audit log (ADM-01). It works whether keys are on or off, and connects as the API does."""
    from app.bootstrap import bootstrap

    if not migrations.is_local_database(load_database_url()) and not args.allow_remote:
        raise migrations.UnsafeTargetError(
            "The database is not local. Re-run with --allow-remote only with explicit owner authorization."
        )
    container = bootstrap()
    try:
        ended = container.api_keys.service.revoke_all(args.user)
    finally:
        container.close()
    if ended is None:
        print(f"No user {args.user!r}: give their ID here (GET /api/v1/me) or their Clerk user ID.", file=sys.stderr)
        return 2
    user_id, keys = ended
    print(json.dumps({"user": str(user_id), "revoked": [str(key) for key in keys]}))
    return 0


# pack:api-keys:end
# pack:backoffice:start
logger = logging.getLogger("app.cli")  # by name: run with ``-m``, this module is ``__main__``


def _outbox_limit(value: str) -> int:
    if not value.isdigit() or not 1 <= int(value) <= MAX_PAGE_SIZE:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_PAGE_SIZE}")
    return int(value)


def cmd_outbox(args: argparse.Namespace) -> int:
    """List the outbox's dead events, or put dead ones back (docs/operations.md, "Outbox"), as the worker role of the
    API's own database (DATABASE_URL). Neither reads or prints a payload, or the text of a failure."""
    from app.bootstrap import bootstrap

    if not migrations.is_local_database(load_database_url()) and not args.allow_remote:
        raise migrations.UnsafeTargetError(
            "The database is not local. Re-run with --allow-remote only with explicit owner authorization."
        )
    if args.action == "retry" and len(args.ids) > MAX_RETRIED_AT_ONCE:
        print(f"At most {MAX_RETRIED_AT_ONCE} events at once.", file=sys.stderr)
        return 2
    container = bootstrap()
    try:
        service = container.backoffice.service
        if args.action == "dead":
            events = service.dead_events(args.limit + 1, None)  # one more, to say whether there are more
            listed = [_dead_event(e) for e in events[: args.limit]]
            logger.info("outbox_dead_events_listed", extra={"events": len(listed)})
            print(json.dumps({"events": listed, "more": len(events) > args.limit}))
            return 0
        result = service.retry(args.ids)
    finally:
        container.close()
    retried = [str(event.id) for event in result.retried]
    not_dead = [str(event_id) for event_id in result.not_dead]
    print(json.dumps({"retried": retried, "not_dead": not_dead}))
    return 1 if not_dead else 0


def _dead_event(event: DeadEvent) -> dict[str, object]:
    return {
        "id": str(event.id),
        "event_type": event.event_type,
        "attempts": event.attempts,
        "occurred_at": event.occurred_at.isoformat(),
        "due_at": event.due_at.isoformat(),
        "failure": event.failure.kind if event.failure else None,
        "handlers": list(event.failure.handlers) if event.failure else [],
    }


# pack:backoffice:end
def cmd_openapi(args: argparse.Namespace) -> int:
    """Export the OpenAPI document without connecting to any service."""
    from app.bootstrap import build_container, create_app
    from app.modules.billing.adapters.fakes import InMemoryBillingProvider  # pack:stripe

    settings = load_settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql://unused:unused@127.0.0.1:1/unused",
        stripe_price_pro_monthly="price_placeholder_monthly",  # pack:stripe
        stripe_price_pro_yearly="price_placeholder_yearly",  # pack:stripe
    )
    app = create_app(
        build_container(
            settings,
            billing_provider=InMemoryBillingProvider(),  # pack:stripe
        )
    )
    document = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    Path(args.output).write_text(document, encoding="utf-8")
    print(json.dumps({"written": args.output}))
    return 0


# The commands that connect as the API does; the others connect as the schema owner. One per line: a pack's command
# goes with the pack.
_RUNTIME_COMMANDS = ["job"]
_RUNTIME_COMMANDS.append("reconcile")  # pack:stripe
_RUNTIME_COMMANDS.append("flags")  # pack:feature-flags
_RUNTIME_COMMANDS.append("api-keys")  # pack:api-keys
_RUNTIME_COMMANDS.append("outbox")  # pack:backoffice


def _database_down(command: str) -> str:
    """One line for a database that cannot be reached: where, and what to do. Never the credentials."""
    runtime = command in _RUNTIME_COMMANDS
    try:
        params = conninfo_to_dict(load_database_url() if runtime else load_migration_database_url())
        port = params.get("port")
        where = f" at {params.get('host') or 'localhost'}{f':{port}' if port else ''}"
    except (ConfigError, psycopg.Error):
        where = ""
    variables = "DATABASE_URL" if runtime else "MIGRATION_DATABASE_URL or DATABASE_URL"
    return (
        f"Cannot connect to the database{where}. Start the local one with `pnpm db:up`; "
        f"otherwise check {variables} in .env."
    )


# pack:stripe:start
def _currency(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z]{3}", value):
        raise argparse.ArgumentTypeError("must be a three-letter ISO 4217 code such as usd")
    return value.lower()


def _amount(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError("must be a whole number of minor units (cents) of at least 1")
    return int(value)


# pack:stripe:end
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("migrate", help="Apply pending migrations")
    p.add_argument(
        "--allow-remote", action="store_true", help="Permit a non-local DATABASE_URL (requires authorization)"
    )
    p.add_argument(
        "--plan",
        action="store_true",
        help="Only show what would be applied, and what would make migrate refuse (exit 1 if it would refuse)",
    )
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser(
        "api-login",
        help="Let the app_login role log in with a password (typed, or API_DB_PASSWORD); the server gets only a hash",
    )
    p.add_argument("--allow-remote", action="store_true", help="Permit a non-local database (requires authorization)")
    p.set_defaults(func=cmd_api_login)

    p = sub.add_parser("seed", help="Load deterministic synthetic data (local only)")
    p.add_argument("--yes", action="store_true", help="Confirm writing into the local database")
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("reset", help="Drop and recreate the local schema (local only)")
    p.add_argument("--yes", action="store_true", help="Confirm dropping all local application data")
    p.add_argument("--seed", action="store_true")
    p.set_defaults(func=cmd_reset)

    # pack:stripe:start
    p = sub.add_parser("reconcile", help="Compare billing records with Stripe (dry run by default)")
    p.add_argument("--user", help="Internal user UUID to reconcile")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser(
        "setup-stripe",
        help="Create the Pro product and its two prices in a Stripe sandbox (local only; never writes .env)",
    )
    p.add_argument("--currency", required=True, type=_currency, help="ISO 4217 code, for example usd")
    p.add_argument("--monthly", required=True, type=_amount, help="Monthly price in minor units (cents)")
    p.add_argument("--yearly", required=True, type=_amount, help="Yearly price in minor units (cents)")
    p.set_defaults(func=cmd_setup_stripe)

    # pack:stripe:end
    p = sub.add_parser("check-config", help="Validate the settings and print each integration's mode (no network)")
    p.add_argument("--env-file", help="Read this file instead of the repository .env")
    p.set_defaults(func=cmd_check_config)

    p = sub.add_parser(
        "diagnose",
        help="Run the /integrations checks without signing in (not in production); prints an evidence block",
    )
    p.add_argument("--env-file", help="Read this file instead of the repository .env")
    p.add_argument(
        "--send-test-events",
        action="store_true",
        help="Also send one test event to each integration in sandbox mode (sandbox projects only)",
    )
    p.set_defaults(func=cmd_diagnose)

    p = sub.add_parser("job", help="Run a registered job, or list jobs when no name is given")
    p.add_argument("name", nargs="?")
    p.set_defaults(func=cmd_job)

    # pack:feature-flags:start
    p = sub.add_parser("flags", help="List, set and clear the rules of the feature flags")
    p.set_defaults(func=cmd_flags)
    flags = p.add_subparsers(dest="flags_command", required=True)
    listed = flags.add_parser("list", help="Each declared flag with its default, and every rule")
    setting = flags.add_parser("set", help="Turn a flag on or off for everyone, for an organization or for a user")
    setting.add_argument("key")
    setting.add_argument("state", choices=["on", "off"])
    setting.add_argument(
        "--percent", type=int, help="With everyone's rule on: the percent of users it admits, 0 to 100"
    )
    clearing = flags.add_parser("clear", help="Delete a rule")
    clearing.add_argument("key")
    clearing.add_argument("--undeclared", action="store_true", help="Delete a rule of a flag no module declares now")
    for one in (setting, clearing):
        subject = one.add_mutually_exclusive_group()
        subject.add_argument("--org", help="An organization: its Clerk ID (org_...) or its ID in app.organizations")
        subject.add_argument("--user", help="A user: their ID in this application (the user_id of GET /api/v1/me)")
    for one in (listed, setting, clearing):
        one.add_argument(
            "--allow-remote", action="store_true", help="Permit a non-local database (needs authorization)"
        )
    # pack:feature-flags:end

    # pack:api-keys:start
    p = sub.add_parser("api-keys", help="End every API key of one user")
    p.set_defaults(func=cmd_api_keys)
    keys = p.add_subparsers(dest="api_keys_command", required=True)
    revoke = keys.add_parser("revoke", help="Revoke every key of a user, in every context")
    revoke.add_argument(
        "--user", required=True, help="Their ID here (the user_id of GET /api/v1/me) or their Clerk user ID"
    )
    revoke.add_argument("--allow-remote", action="store_true", help="Permit a non-local database (needs authorization)")
    # pack:api-keys:end
    # pack:backoffice:start
    p = sub.add_parser("outbox", help="List the outbox's dead events, or put dead events back")
    actions = p.add_subparsers(dest="action", required=True)
    dead = actions.add_parser("dead", help="List dead events, the most recent first, without their payloads")
    dead.add_argument("--limit", type=_outbox_limit, default=DEFAULT_PAGE_SIZE, help="At most this many (default 20)")
    retry = actions.add_parser("retry", help="Make dead events pending again, with all their attempts")
    retry.add_argument("ids", nargs="+", type=uuid.UUID, metavar="ID", help="The IDs of dead events (at most 100)")
    for action in (dead, retry):
        action.add_argument(
            "--allow-remote", action="store_true", help="Permit a non-local DATABASE_URL (requires authorization)"
        )
        action.set_defaults(func=cmd_outbox)

    # pack:backoffice:end
    p = sub.add_parser("openapi", help="Write the OpenAPI document")
    p.add_argument("--output", required=True)
    p.set_defaults(func=cmd_openapi)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ConfigError, migrations.UnsafeTargetError, migrations.MigrationError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except psycopg.OperationalError as exc:
        if exc.sqlstate is not None:  # the server answered (a lock timeout, a deadlock): not a missing connection
            raise
        print(_database_down(args.command), file=sys.stderr)
        return 1
    except DependencyUnavailableError as exc:
        if exc.public_message != DATABASE_UNAVAILABLE:  # a provider outage keeps its traceback
            raise
        print(_database_down(args.command), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
