"use client";

import { useAuth } from "@clerk/nextjs";
import { useRef, type ReactNode } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { Instant } from "@/ui/instant";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";

import styles from "./backoffice.module.css";
import { DeadEvents } from "./dead-events";
import { formatAge, JOB_STATE_NAMES, MIGRATION_STATE_NAMES, STATE_NAMES } from "./format";

/**
 * What an operator looks at when something is stuck: the outbox, the jobs and the migrations. It shows the system
 * and no one's data, and it changes nothing. The API decides on every request who may read it (FE-05).
 *
 * Mounts anew per signed-in user, inside a region boundary (FE-08).
 */
export function BackofficePanel() {
  const { userId } = useAuth();
  return (
    <PanelBoundary key={userId ?? "signed-out"}>
      <Backoffice />
    </PanelBoundary>
  );
}

function Backoffice() {
  const api = useApi();
  const outbox = useResource((signal) => api.backofficeOutbox({ signal }), "backoffice-outbox");
  const heading = useRef<HTMLHeadingElement>(null);

  // The API answers 404 to anyone who may not use the console, as for the diagnostics. Nothing else is asked then.
  if (outbox.error instanceof ApiError && outbox.error.code === "NOT_FOUND") {
    return (
      <div className="stack">
        <div className="page-heading">
          <h1>Operations</h1>
        </div>
        <p className="notice">The console is not available for your account in this environment.</p>
      </div>
    );
  }

  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Operations
        </h1>
      </div>
      <p className="muted">
        What the system is doing: no one’s data, and nothing here changes anything. Reload the page for the
        latest.
      </p>
      {!outbox.data && !outbox.error ? (
        <LoadingState label="Loading operations…" />
      ) : (
        <>
          <section aria-labelledby="outbox-title">
            <h2 id="outbox-title">Outbox</h2>
            {outbox.data ? (
              <Outbox summary={outbox.data} />
            ) : (
              <ErrorState error={outbox.error} onRetry={outbox.reload} retryFocus={heading} />
            )}
          </section>
          <PanelBoundary>
            <DeadEvents />
          </PanelBoundary>
          <PanelBoundary>
            <Jobs />
          </PanelBoundary>
          <PanelBoundary>
            <Migrations />
          </PanelBoundary>
        </>
      )}
    </div>
  );
}

/**
 * What holds a table that a narrow window or large text cannot: it scrolls sideways, by keyboard too, and no word of it
 * is broken to make it fit (WCAG 1.4.10 lets a data table scroll). `label` is the table's caption.
 */
function Scrolls({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={styles.scroll} role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  );
}

/** A count in English, as the words around it are, whatever the browser's language. */
const number = (events: number) => events.toLocaleString("en-US");
const count = (events: number, more: boolean) => `${number(events)}${more ? " or more" : ""}`;

function Outbox({ summary }: { summary: Schemas["BackofficeOutbox"] }) {
  const oldest = summary.oldest_pending_at;
  // Counting stops somewhere: past it, a type's share is at least what is shown.
  const capped = summary.states.some((state) => state.more);
  return (
    <>
      <dl className={styles.facts}>
        {summary.states.map((state) => (
          <div key={state.state} className={styles.fact}>
            <dt>{STATE_NAMES[state.state]}</dt>
            <dd>{count(state.events, state.more)}</dd>
          </div>
        ))}
        <div className={styles.fact}>
          <dt>Oldest pending event</dt>
          <dd>
            {oldest ? (
              <>
                {formatAge(summary.oldest_pending_age_seconds ?? 0)} old, from <Instant value={oldest} />
              </>
            ) : (
              "None"
            )}
          </dd>
        </div>
      </dl>
      {summary.types.length > 0 && (
        <Scrolls label="Events by type">
          <table className={styles.table}>
            <caption className="visually-hidden">Events by type</caption>
            <thead>
              <tr>
                <th scope="col">Event type</th>
                <th scope="col">Pending</th>
                <th scope="col">Leased</th>
                <th scope="col">Processed</th>
                <th scope="col">Dead</th>
              </tr>
            </thead>
            <tbody>
              {summary.types.map((type) => (
                <tr key={type.event_type}>
                  <th scope="row">{type.event_type}</th>
                  <td>{number(type.pending)}</td>
                  <td>{number(type.leased)}</td>
                  <td>{number(type.processed)}</td>
                  <td>{number(type.dead)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scrolls>
      )}
      {capped && (
        <p className="muted">
          Counting stops at a limit. For a state that reads “or more”, each type’s count is a lower bound, and
          a type whose events all lie beyond the limit is not listed.
        </p>
      )}
    </>
  );
}

function Jobs() {
  const api = useApi();
  const { data, error, reload } = useResource((signal) => api.backofficeJobs({ signal }), "backoffice-jobs");
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <section aria-labelledby="jobs-title">
      <h2 id="jobs-title" ref={heading} tabIndex={-1}>
        Jobs
      </h2>
      {error ? (
        <ErrorState error={error} onRetry={reload} retryFocus={heading} />
      ) : !data ? (
        <LoadingState label="Loading jobs…" />
      ) : (
        <Scrolls label="Each job, its schedule, and how its last run ended">
          <table className={styles.table}>
            <caption className="visually-hidden">Each job, its schedule, and how its last run ended</caption>
            <thead>
              <tr>
                <th scope="col">Job</th>
                <th scope="col">Schedule (UTC)</th>
                <th scope="col">Last run</th>
                <th scope="col">Result</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((job) => (
                <tr key={job.name}>
                  <th scope="row">
                    {job.name}
                    <div className="muted">{job.description}</div>
                  </th>
                  <td>
                    <code>{job.schedule}</code>
                  </td>
                  <td>
                    {job.started_at ? (
                      <>
                        Started <Instant value={job.started_at} />
                        {job.ended_at && (
                          <div>
                            Ended <Instant value={job.ended_at} />
                          </div>
                        )}
                      </>
                    ) : (
                      "None"
                    )}
                  </td>
                  <td>
                    {JOB_STATE_NAMES[job.state]}
                    {job.error_type && (
                      <div className="muted">
                        {job.error_type}
                        {job.error_code && ` (${job.error_code})`}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scrolls>
      )}
    </section>
  );
}

function Migrations() {
  const api = useApi();
  const { data, error, reload } = useResource(
    (signal) => api.backofficeMigrations({ signal }),
    "backoffice-migrations",
  );
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <section aria-labelledby="migrations-title">
      <h2 id="migrations-title" ref={heading} tabIndex={-1}>
        Migrations
      </h2>
      {error ? (
        <ErrorState error={error} onRetry={reload} retryFocus={heading} />
      ) : !data ? (
        <LoadingState label="Loading migrations…" />
      ) : (
        <MigrationList report={data} />
      )}
    </section>
  );
}

function MigrationList({ report }: { report: Schemas["BackofficeMigrations"] }) {
  const applied = report.items.filter((item) => item.applied_at !== null).length;
  const unusual = report.items.filter((item) => item.state !== "applied");
  return (
    <>
      <p>
        {applied} applied
        {report.pending !== null && `, ${report.pending} pending`}.
      </p>
      {!report.files_present && (
        <p className="notice">
          This deployment holds no migration files, so it cannot tell what is pending. Run{" "}
          <code>pnpm db:migrate --plan</code> in a checkout of the release.
        </p>
      )}
      {unusual.length > 0 && <MigrationTable caption="Migrations that need a look" items={unusual} />}
      <details>
        <summary>All migrations</summary>
        <MigrationTable caption="All migrations, the newest first" items={report.items} />
      </details>
    </>
  );
}

function MigrationTable({ caption, items }: { caption: string; items: Schemas["BackofficeMigration"][] }) {
  return (
    <Scrolls label={caption}>
      <table className={styles.table}>
        <caption className="visually-hidden">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Version</th>
            <th scope="col">State</th>
            <th scope="col">Applied</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.version}>
              <th scope="row">{item.version}</th>
              <td>{MIGRATION_STATE_NAMES[item.state]}</td>
              <td>{item.applied_at ? <Instant value={item.applied_at} /> : "Not yet"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Scrolls>
  );
}
