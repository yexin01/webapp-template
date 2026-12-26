"use client";

import { useAuth } from "@clerk/nextjs";
import { useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useFlag } from "@/lib/flags";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";

import { FlagCard } from "./flag-card";
import styles from "./flags.module.css";
import type { OperatedFlag } from "./words";

type Report = Schemas["FlagReport"];

/**
 * Where operators see the flags the code declares and override them (FLAG-04). The API answers 404 to everyone else,
 * and this page then says that it is not for them. Mounts anew per signed-in user.
 */
export function FlagsPanel() {
  const { userId } = useAuth();
  return (
    <PanelBoundary key={userId ?? "signed-out"}>
      <Flags />
    </PanelBoundary>
  );
}

function Flags() {
  const api = useApi();
  const report = useResource((signal) => api.listFlagOverrides({ signal }), "flag-overrides");
  // What changed here since the report was read; a report read again starts without it.
  const [edited, setEdited] = useState<{ from: Report; flags: OperatedFlag[] } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  // The pack's own flag (FLAG-07), as the reader has it in the workspace they are in: seen to work in any app.
  const preview = useFlag("flags.preview");

  const data = report.data;
  const flags = data && edited?.from === data ? edited.flags : (data?.flags ?? []);
  const change = (apply: (flags: OperatedFlag[]) => OperatedFlag[]) => {
    if (!data) return;
    setEdited((previous) => ({
      from: data,
      flags: apply(previous?.from === data ? previous.flags : data.flags),
    }));
  };

  async function refresh(): Promise<OperatedFlag[]> {
    const fresh = await api.listFlagOverrides();
    change(() => fresh.flags);
    return fresh.flags;
  }

  return (
    <div className="stack">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Feature flags
        </h1>
      </div>
      {report.error instanceof ApiError && report.error.code === "NOT_FOUND" ? (
        <p className="notice">Feature flags are not available for your account in this environment.</p>
      ) : (
        <>
          {report.loading && <LoadingState label="Loading flags…" />}
          {report.error !== undefined && (
            <ErrorState error={report.error} onRetry={report.reload} retryFocus={heading} />
          )}
          {data && (
            <section className="card">
              <p className="muted">
                Flags are declared in the code. A rule here overrides a flag&apos;s default, and the first
                part of it that says anything decides: on or off for everyone, then the users and
                organizations it names, then the percentage. The server follows a change at once; a page
                already open, when it is loaded again.
              </p>
              {preview ? (
                <p className="notice notice-success">
                  You see this note because <code>flags.preview</code> is on for you in this workspace.
                </p>
              ) : (
                <p className="muted">
                  <code>flags.preview</code> is off for you in this workspace. Turn it on below, and a note
                  appears here.
                </p>
              )}
              {/* Stays mounted, so each result is read. */}
              <p className="visually-hidden" role="status" aria-live="polite">
                {announcement}
              </p>
              <ul className={styles.flags}>
                {flags.map((flag) => (
                  <FlagCard
                    key={flag.key}
                    flag={flag}
                    announce={setAnnouncement}
                    onChange={(changed) =>
                      change((before) => before.map((item) => (item.key === changed.key ? changed : item)))
                    }
                    onRemove={(key) => change((before) => before.filter((item) => item.key !== key))}
                    refresh={refresh}
                    heading={heading}
                  />
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}
