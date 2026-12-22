"use client";

import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";

import { putFile } from "./upload";
import { UploadQueue, type UploadPort } from "./upload-queue";

/**
 * The uploads of this screen. The queue lives as long as the component that calls this, which TenantScope mounts
 * anew for each user and tenant: an upload of the previous one is aborted and asks the API for nothing more.
 */
export function useUploads(
  orgId: string | null,
  on: {
    /** A file was uploaded. */
    done: (file: Schemas["FileOut"]) => void;
    /** An upload was removed and the server may have its file: the row to list. */
    kept: (file: Schemas["FileOut"]) => void;
  },
) {
  const api = useApi();
  const port: UploadPort = {
    declare: (body, key) => api.createFile(orgId, body, key),
    send: putFile,
    complete: (id) => api.completeFile(orgId, id),
    discard: (id) => api.deleteFile(orgId, id),
    done: on.done,
    kept: (row) => {
      // Looked up, so that the list says where the file stands now.
      api.getFile(orgId, row.id).then(on.kept, (error: unknown) => {
        // Not looked up, but it may well be there: listed as it was declared, so that it can be deleted.
        if (!hasCode(error, "NOT_FOUND")) on.kept(row);
      });
    },
  };
  const [queue] = useState(() => new UploadQueue(port));
  useLayoutEffect(() => queue.connect(port));
  useEffect(() => {
    queue.resume();
    return () => queue.stop();
  }, [queue]);
  const uploads = useSyncExternalStore(queue.subscribe, queue.snapshot, queue.snapshot);
  return { queue, uploads };
}
