"use client";

import { useRef, useState, type RefObject } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { refreshFlags } from "@/lib/flags";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./flags.module.css";
import { RuleForm } from "./rule-form";
import { describeRule, type OperatedFlag } from "./words";

/** One flag: what it is, what its rule does, and what an operator does about it. */
export function FlagCard({
  flag,
  announce,
  onChange,
  onRemove,
  refresh,
  heading,
}: {
  flag: OperatedFlag;
  announce: (text: string) => void;
  onChange: (flag: OperatedFlag) => void;
  onRemove: (key: string) => void;
  /** Reads the flags again, without taking them off the screen. */
  refresh: () => Promise<OperatedFlag[]>;
  /** Where focus goes when this card goes. */
  heading: RefObject<HTMLHeadingElement | null>;
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  // Counts the times the open form was filled anew.
  const [filled, setFilled] = useState(0);
  const [failure, setFailure] = useState<unknown>(undefined);
  // Why a deletion did nothing.
  const [notice, setNotice] = useState("");
  const act = useAction((run: () => Promise<void>) => run());
  const focusAfterRender = useFocusAfterRender();
  const editButton = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);

  /** The form goes: the focus it had moves to the button that opens it. */
  function close(origin: Element | null) {
    setOpen(false);
    if (origin) focusAfterRender(() => editButton.current, origin);
  }

  async function save(rule: Schemas["FlagRule"]) {
    const origin = focusIn(panel.current);
    announce("");
    setNotice("");
    const saved = await api.setFlagOverride(flag.key, rule);
    onChange(saved);
    announce(saved.override ? `Saved the rule of ${flag.key}.` : `${flag.key} now has no rule.`);
    // What this page shows of the reader's own flags may have changed.
    refreshFlags();
    close(origin);
  }

  const remove = () => {
    const replaces = flag.override?.revision;
    if (!replaces || !window.confirm(`Delete the rule of ${flag.key}? It then answers its default.`)) return;
    const origin = document.activeElement;
    announce("");
    setFailure(undefined);
    setNotice("");
    let deleted = false;
    void act
      .run(async () => {
        try {
          await api.deleteFlagOverride(flag.key, replaces);
        } catch (error) {
          const code = error instanceof ApiError ? error.code : null;
          if (code === "CONFLICT") {
            await refresh();
            const why = `Somebody else changed the rule of ${flag.key}, so nothing was deleted. It is shown as it is now.`;
            setNotice(why);
            announce(why);
            return;
          }
          // Already gone, from another tab or operator: what was asked for is done.
          if (code !== "NOT_FOUND") throw error;
        }
        deleted = true;
        announce(`Deleted the rule of ${flag.key}.`);
        refreshFlags();
        if (flag.declared) {
          onChange({ ...flag, override: null });
        } else {
          onRemove(flag.key);
          // The card goes, and takes the focus with it.
          heading.current?.focus();
        }
      })
      .then((result) => {
        if (!result) return;
        if (!result.ok) return setFailure(result.error);
        // After the action, when the button that gets the focus is enabled again.
        if (deleted && flag.declared && origin) close(origin);
      });
  };

  /** After a refused save: the flag as it is now, and a form filled with it in place of what was typed. */
  const loadAgain = () => {
    const origin = document.activeElement;
    setFailure(undefined);
    setNotice("");
    void act
      .run(async () => {
        const current = (await refresh()).find((item) => item.key === flag.key);
        if (!current) return;
        setFilled((times) => times + 1);
        announce(`Loaded ${flag.key} again.`);
        if (origin) focusAfterRender(() => panel.current?.querySelector("input"), origin);
      })
      .then((result) => result && !result.ok && setFailure(result.error));
  };

  return (
    <li className={styles.flag}>
      <h2 className={styles.key}>
        <code>{flag.key}</code>
      </h2>
      {flag.declared ? (
        <>
          <p>{flag.description}</p>
          <p className="muted">
            Default: {flag.default ? "on" : "off"}.{" "}
            {flag.browser_visible ? "Browsers may see its value." : "Only the server sees its value."}
          </p>
        </>
      ) : (
        <p className="notice notice-warning">
          No module declares this flag any more: its rule affects nothing, and can be deleted.
        </p>
      )}
      <p>{describeRule(flag.override)}</p>
      <div className="button-row">
        {flag.declared && (
          <button
            ref={editButton}
            type="button"
            className="button button-small"
            aria-expanded={open}
            disabled={act.pending}
            onClick={() => setOpen((shown) => !shown)}
          >
            Change the rule <span className="visually-hidden">of {flag.key}</span>
          </button>
        )}
        {flag.override && (
          <button type="button" className="button button-small" disabled={act.pending} onClick={remove}>
            Delete the rule <span className="visually-hidden">of {flag.key}</span>
          </button>
        )}
      </div>
      {failure !== undefined && <ErrorState error={failure} />}
      {notice && <p className="notice notice-warning">{notice}</p>}
      {open && (
        <div ref={panel} className={styles.form}>
          <RuleForm
            key={filled}
            initial={flag.override}
            submit={save}
            onCancel={() => close(focusIn(panel.current))}
            onReload={loadAgain}
            disabled={act.pending}
          />
        </div>
      )}
    </li>
  );
}
