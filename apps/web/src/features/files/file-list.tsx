"use client";

import { useId } from "react";

import type { Schemas } from "@/lib/api/client";
import { useApi } from "@/lib/api/use-api";
import { isWebAddress } from "@/ui/outside-link";
import { useAction } from "@/ui/use-action";

import { downloadable, formatBytes, statusLabel } from "./describe";

/**
 * Follows a link that downloads: the file is never opened in this page's origin. Only a web address is followed,
 * and the store is told nothing about where the person came from.
 */
function download(url: string, name: string) {
  if (!isWebAddress(url)) throw new Error("The download address is not a web address.");
  const link = document.createElement("a");
  link.href = url;
  // Ignored for another origin, where the store's Content-Disposition names the file.
  link.download = name;
  link.rel = "noopener noreferrer nofollow";
  document.body.append(link);
  link.click();
  link.remove();
}

export type FileRowActions = {
  /** Called just before the link is followed, so that the page does not ask about leaving. */
  beforeDownload: () => void;
  onFailure: (error: unknown) => void;
  onDownloadStarted: () => void;
  onShowText: (file: Schemas["FileOut"], opener: HTMLElement) => void;
  onDelete: (file: Schemas["FileOut"]) => void;
  isDeleting: (id: string) => boolean;
  deleteButton: (id: string) => (button: HTMLButtonElement | null) => void | (() => void);
  /** The row itself, where the keyboard goes when a further page brings a file that has no Delete. */
  rowRef: (id: string) => (row: HTMLLIElement | null) => void | (() => void);
};

/** One file of the list: its name, size and state, and what can be done with it. */
export function FileRow({
  orgId,
  file,
  stored,
  actions,
}: {
  orgId: string | null;
  file: Schemas["FileOut"];
  /** Whether there is a store to download from. */
  stored: boolean;
  actions: FileRowActions;
}) {
  const api = useApi();
  const id = useId();
  const name = `${id}-name`;
  // Two files can have one name: each button is described by the size of its own.
  const size = `${id}-size`;
  const save = useAction(async () => (await api.downloadFile(orgId, file.id)).url);

  async function onDownload() {
    actions.onDownloadStarted();
    const result = await save.run();
    // No result once this row is gone (the page was left, another workspace chosen, the user signed out): an address
    // that arrives then starts no download.
    if (!result) return;
    if (!result.ok) return actions.onFailure(result.error);
    try {
      actions.beforeDownload();
      download(result.value, file.name);
    } catch (error) {
      actions.onFailure(error);
    }
  }

  const deleting = actions.isDeleting(file.id);
  return (
    <li ref={actions.rowRef(file.id)} className="list-item" tabIndex={-1}>
      <span id={name} dir="auto">
        {file.name}
      </span>
      <span id={size} className="muted">
        {formatBytes(file.size_bytes)}
      </span>
      <span className="muted">{statusLabel(file, stored)}</span>
      {/* Buttons are named through aria-labelledby: error reports copy aria-label, never text. */}
      <span className="button-row">
        {file.status === "ready" && (
          <button
            id={`${id}-show`}
            type="button"
            className="button button-small"
            aria-labelledby={`${id}-show ${name}`}
            aria-describedby={size}
            onClick={(event) => actions.onShowText(file, event.currentTarget)}
          >
            Show text
          </button>
        )}
        {stored && downloadable(file) && (
          <button
            id={`${id}-download`}
            type="button"
            className="button button-small"
            aria-labelledby={`${id}-download ${name}`}
            aria-describedby={size}
            disabled={save.pending}
            onClick={() => void onDownload()}
          >
            Download
          </button>
        )}
        {file.can_delete && (
          <button
            ref={actions.deleteButton(file.id)}
            id={`${id}-delete`}
            type="button"
            className="button button-small"
            aria-labelledby={`${id}-delete ${name}`}
            aria-describedby={size}
            disabled={deleting}
            onClick={() => actions.onDelete(file)}
          >
            {deleting ? "Deleting…" : "Delete"}
          </button>
        )}
      </span>
    </li>
  );
}
