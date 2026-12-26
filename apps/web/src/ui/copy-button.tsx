"use client";

import { useState } from "react";

import { useAction } from "@/ui/use-action";

/** A button that puts `text` on the clipboard, and beside it what came of it, which a screen reader is told. */
export function CopyButton({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState("");
  const copy = useAction((value: string) => navigator.clipboard.writeText(value));

  async function onCopy() {
    setCopied("");
    const result = await copy.run(text);
    if (result) setCopied(result.ok ? "Copied." : "Copying did not work. Select the text and copy it.");
  }

  return (
    <>
      <button
        type="button"
        className="button button-small"
        onClick={() => void onCopy()}
        disabled={copy.pending}
      >
        {label}
      </button>
      <span className="muted" role="status">
        {" "}
        {copied}
      </span>
    </>
  );
}
