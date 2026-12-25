"use client";

import { useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState } from "@/ui/state-views";
import { useAction } from "@/ui/use-action";

/**
 * The check's error code while the API runs with LLM_MODE=disabled (apps/api llm domain). The contract types it as a
 * string, so apps/api/tests/unit/test_llm_settings.py reads this line and fails if the two differ.
 */
const NOT_CONFIGURED = "not_configured";

/** Wraps itself in a region boundary (FE-08): a mount anywhere gets one, and a render failure stays in this card. */
export function LlmCheck() {
  return (
    <PanelBoundary>
      <LlmCheckCard />
    </PanelBoundary>
  );
}

function LlmCheckCard() {
  const api = useApi();
  const runButton = useRef<HTMLButtonElement>(null);
  const [result, setResult] = useState<Schemas["LLMCheck"] | null>(null);
  const [error, setError] = useState<unknown>(null);
  // Starting a check clears the last outcome.
  const check = useAction(async () => {
    setError(null);
    setResult(null);
    return api.llmCheck();
  });

  async function run() {
    const outcome = await check.run();
    if (!outcome) return;
    if (outcome.ok) setResult(outcome.value);
    else setError(outcome.error);
  }

  return (
    <section className="card" aria-labelledby="llm-title">
      <h2 id="llm-title">LLM connectivity</h2>
      <p className="muted">Verifies the configured provider and model without generating tokens.</p>
      <button
        ref={runButton}
        type="button"
        className="button"
        onClick={() => void run()}
        disabled={check.pending}
      >
        {check.pending ? "Checking…" : "Run check"}
      </button>
      <div aria-live="polite">
        {result && result.error_code === NOT_CONFIGURED && (
          <p className="notice">
            LLM checks are turned off in this deployment (LLM_MODE=disabled), so no provider was called. Set
            LLM_MODE to sandbox or live, with a provider key and model, to run one.
          </p>
        )}
        {result && result.error_code !== NOT_CONFIGURED && (
          <p className={result.ok ? "notice notice-success" : "notice notice-warning"}>
            {result.ok
              ? `Connected to ${result.provider} (${result.model}) in ${result.latency_ms} ms.`
              : `Check failed for ${result.provider}: ${result.error_code ?? "unknown error"}.`}
          </p>
        )}
      </div>
      {error !== null && (
        <ErrorState
          error={error}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus moves to Run check, and comes back to it when
            // the check ends.
            runButton.current?.focus();
            void run();
          }}
        />
      )}
    </section>
  );
}
