"use client";

import { useRef, useState } from "react";

import type { Schemas } from "@/lib/api/client";
import { ScanNote } from "@/features/ocr"; // pack:ocr
import { useApi } from "@/lib/api/use-api";
import { severalFinished, useProcessingRefresh } from "@/lib/api/use-processing-refresh";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { useFocusAfterRender } from "@/ui/use-focus-after-render";
import { useListPanel } from "@/ui/use-list-panel";

import { formatBytes, statusLabel } from "./describe";
import { FileRow, type FileRowActions } from "./file-list";
import { FileText } from "./file-text";
import { UploadArea } from "./upload-area";
import { useLeaveWarning } from "./use-leave-warning";
import { useUploads } from "./use-uploads";

/** What the page says where no store is configured: what cannot be done, then who sets what (FE-10). */
function NoStore() {
  return (
    <p className="notice notice-warning" role="alert">
      Files are turned off, so nothing can be uploaded or downloaded. Whoever runs this app sets{" "}
      <code>FILES_MODE</code> to <code>mock</code>, or to <code>sandbox</code> or <code>live</code> with{" "}
      <code>FILES_S3_ENDPOINT</code>, <code>FILES_S3_BUCKET</code>, <code>FILES_S3_ACCESS_KEY_ID</code> and{" "}
      <code>FILES_S3_SECRET_ACCESS_KEY</code>.
    </p>
  );
}

/** The longest wait between two looks at files being read: reading takes from a second to a minute. */
const SLOWEST_LOOK_MS = 10_000;

/** A file only moves forward: from being uploaded, to being read, to read or not. */
const STAGE: Record<Schemas["FileStatus"], number> = {
  pending: 0,
  processing: 1,
  ready: 2,
  unsupported: 2,
  failed: 2,
};

/** Of what the list said and what a later look said, the one that is further on. */
const newest = (listed: Schemas["FileOut"], looked: Schemas["FileOut"] | undefined) =>
  looked && STAGE[looked.status] >= STAGE[listed.status] ? looked : listed;

/**
 * The files of the active tenant (FILE-01 to FILE-07). What may be done comes from the API's `can` and each file's
 * `can_delete`; no role is read here (ARCH-03). Mounts anew per signed-in user and tenant, so nothing the previous
 * one loaded or was uploading stays on screen, and its uploads are stopped.
 */
export function FilesPanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Files</h1>
      </div>
      <TenantScope loading="Loading files…">
        {(orgId) => (
          <PanelBoundary>
            <Files orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Files({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const list = usePagedList(`files:${orgId ?? "personal"}`, {
    fetchFirst: (signal) => api.listFiles(orgId, null, { signal }),
    fetchNext: (cursor, signal) => api.listFiles(orgId, cursor, { signal }),
  });
  const rows = useRef(new Map<string, HTMLLIElement>());
  const panel = useListPanel(
    list,
    (file) => api.deleteFile(orgId, file.id),
    (id) => rows.current.get(id),
  );
  const { headingRef, loadMoreRef, failureRef } = panel;
  /** How often a file of each name was uploaded since the list was opened. */
  const uploaded = useRef(new Map<string, number>());
  const { queue, uploads } = useUploads(orgId, {
    done: (file) => {
      list.add(file);
      const times = (uploaded.current.get(file.name) ?? 0) + 1;
      uploaded.current.set(file.name, times);
      // The same words set twice in a row are read once, so a further upload of a name says which it is (FE-09).
      panel.announce(`Uploaded “${file.name}”${times === 1 ? "" : ` (${times} times now)`}.`);
    },
    kept: (file) => {
      list.add(file);
      panel.announce(`“${file.name}” is in the list: the server may already have it.`);
    },
  });
  const allowNextLeave = useLeaveWarning(uploads.some((upload) => upload.status !== "failed"));
  // What a later look at a file being read found, newer than the list has it.
  const [looked, setLooked] = useState<ReadonlyMap<string, Schemas["FileOut"]>>(new Map());
  const [reading, setReading] = useState<{ id: string; opener: HTMLElement; asked: number } | null>(null);
  const focusAfterRender = useFocusAfterRender();
  const [finished, setFinished] = useState(0); // files read since the page was opened  // pack:ocr

  // A file still in the upload list is not a row of this one too.
  const uploading = new Set(uploads.map((upload) => upload.fileId));
  const files = list.items
    .filter((file) => !uploading.has(file.id))
    .map((file) => newest(file, looked.get(file.id)));
  // False where the deployment has no store: what is stored stays listed, no byte moves and nothing is read.
  const stored = list.first.data?.available !== false;
  useProcessingRefresh(
    orgId,
    stored ? files.filter((file) => file.status === "processing").map((file) => file.id) : [],
    {
      slowestMs: SLOWEST_LOOK_MS,
      read: (id, signal) => api.getFile(orgId, id, { signal }),
      show: (file) => {
        setLooked((previous) => new Map(previous).set(file.id, file));
        if (file.status === "processing") return "same";
        const sentence = `“${file.name}”: ${statusLabel(file)}.`;
        // A stored file that no text could be read from is not a failed one: it can be downloaded.
        return { news: { outcome: file.status, sentence } };
      },
      gone: (id) => {
        list.remove(id);
        return undefined;
      },
      report: (news) => {
        setFinished((before) => before + news.length); // pack:ocr
        const count = (outcome: Schemas["FileStatus"]) =>
          news.filter((each) => each.outcome === outcome).length;
        const ready = count("ready");
        const withoutText = count("unsupported");
        const failed = news.length - ready - withoutText;
        const [only] = news;
        panel.announce(
          news.length === 1 && only ? only.sentence : severalFinished("file", ready, failed, withoutText),
        );
      },
    },
  );

  const actions: FileRowActions = {
    beforeDownload: allowNextLeave,
    onFailure: panel.fail,
    onDownloadStarted: panel.clear,
    onShowText: (file, opener) =>
      setReading((before) => ({ id: file.id, opener, asked: (before?.asked ?? 0) + 1 })),
    // The size and the date tell two files of one name apart.
    onDelete: (file) =>
      void panel.deleteItem(
        file,
        `Delete “${file.name}” (${formatBytes(file.size_bytes)}, added ${new Date(file.created_at).toLocaleString()})? This cannot be undone.`,
      ),
    isDeleting: panel.isDeleting,
    deleteButton: panel.deleteButton,
    rowRef: (id) => (row) => {
      if (!row) return;
      rows.current.set(id, row);
      return () => {
        rows.current.delete(id);
      };
    },
  };

  const { first } = list;
  const can = first.data?.can;
  const canUpload = stored && (can?.create ?? false);
  // Closes by itself once its file is gone.
  const open = files.find((file) => file.id === reading?.id);

  function closeText() {
    const origin = document.activeElement;
    const opener = reading?.opener;
    setReading(null);
    if (origin) {
      focusAfterRender(() => (opener?.isConnected ? opener : headingRef.current), origin);
    }
  }

  return (
    <div className="stack">
      {!stored && <NoStore />}
      {/* pack:ocr:start */}
      {stored && <ScanNote orgId={orgId} finished={finished} retryFocus={headingRef} />}
      {/* pack:ocr:end */}
      {(canUpload || uploads.length > 0) && (
        <UploadArea queue={queue} uploads={uploads} canCreate={canUpload} />
      )}
      <section className="card" aria-labelledby="files-title">
        <h2 id="files-title" ref={headingRef} tabIndex={-1}>
          {orgId ? "Organization files" : "Your files"}
        </h2>
        {/* Stays mounted, so each result is read. */}
        <p className="visually-hidden" role="status" aria-live="polite">
          {panel.announcement}
        </p>
        {panel.failure && (
          <div ref={failureRef}>
            <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
          </div>
        )}
        {first.loading && <LoadingState label="Loading files…" />}
        {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
        {first.data && files.length === 0 && !list.cursor && (
          <EmptyState title="No files yet">{canUpload && <p>Add your first file above.</p>}</EmptyState>
        )}
        {files.length > 0 && (
          <ul className="list">
            {files.map((file) => (
              <FileRow key={file.id} orgId={orgId} file={file} stored={stored} actions={actions} />
            ))}
          </ul>
        )}
        {first.data && list.cursor && (
          <button
            ref={loadMoreRef}
            type="button"
            className="button"
            onClick={() => void panel.loadMore()}
            disabled={list.loadingMore}
          >
            {list.loadingMore ? "Loading…" : "Load more"}
          </button>
        )}
      </section>
      {open && (
        <FileText key={open.id} orgId={orgId} file={open} asked={reading?.asked ?? 0} onClose={closeText} />
      )}
    </div>
  );
}
