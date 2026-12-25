"use client";

import Link from "next/link";
import { useId, useRef, useState } from "react";

import { PanelBoundary } from "@/ui/panel-boundary";
import { TenantScope } from "@/ui/tenant-scope";

import styles from "./app-search.module.css";
import { Feedback } from "./feedback";
import { MAX_TYPED, PAGE_HITS, type Group } from "./query";
import { useAppSearch } from "./use-app-search";

/**
 * The search over the app's rows as a page: the same search as the box of the header, with more hits of each
 * kind. Mounts anew per signed-in user and tenant, so nothing the previous one looked for stays on screen after a
 * switch. What is typed is kept nowhere: the page reads nothing from its address and writes nothing to it
 * (FIND-03). A failure while rendering shows a message in its place, and the rest of the page stays (FE-08).
 */
export function AppSearchPanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Search</h1>
      </div>
      <TenantScope loading="Loading search…">
        {(orgId) => (
          <PanelBoundary>
            <Search orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Search({ orgId }: { orgId: string | null }) {
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [composing, setComposing] = useState(false);
  const { state, retry } = useAppSearch({ tenant: orgId, limit: PAGE_HITS, text, paused: composing });
  const inputId = useId();
  const hintId = useId();
  const errorId = useId();
  const groups = state.status === "answered" ? state.groups.filter((group) => group.hits.length > 0) : [];

  return (
    <div className="stack">
      <section className="card" aria-label="Search this app">
        {/* No form: the search asks as the text changes, and Enter has nothing to submit. */}
        <div className="inline-form" role="search">
          <label htmlFor={inputId}>Search for</label>
          <div className="inline-form-row">
            <input
              ref={input}
              id={inputId}
              type="search"
              aria-invalid={state.status === "refused" ? true : undefined}
              aria-describedby={state.status === "refused" ? `${errorId} ${hintId}` : hintId}
              value={text}
              maxLength={MAX_TYPED}
              dir="auto"
              autoComplete="off"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              onChange={(event) => setText(event.target.value)}
              onCompositionStart={() => setComposing(true)}
              onCompositionEnd={() => setComposing(false)}
            />
          </div>
          <p id={hintId} className={`muted ${styles.hint}`}>
            Type at least two characters. Titles and names are searched as you type.
          </p>
        </div>
        <Feedback
          state={state}
          errorId={errorId}
          onRetry={() => {
            // The button that was pressed goes away with its message: the keyboard goes to the field (FE-09).
            input.current?.focus();
            retry();
          }}
        />
      </section>
      {groups.map((group) => (
        <Found key={group.kind} group={group} />
      ))}
    </div>
  );
}

/** The hits of one kind. Everything a hit says was written by somebody: it is shown as text. */
function Found({ group }: { group: Group }) {
  const headingId = useId();
  return (
    <section className="card" aria-labelledby={headingId}>
      <h2 id={headingId}>{group.label}</h2>
      <ul className="list">
        {group.hits.map((hit) => (
          <li key={hit.id} className="list-item">
            <div className={styles.found}>
              <Link href={hit.path} dir="auto">
                {hit.title}
              </Link>
              {hit.snippet && (
                <p className="muted" dir="auto">
                  {hit.snippet}
                </p>
              )}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
