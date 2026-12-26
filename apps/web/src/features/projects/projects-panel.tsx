"use client";

import { useId, useState, type FormEvent } from "react";

import { useFirstStepsSignal } from "@/features/first-steps"; // pack:first-steps
import { ImportExportButtons } from "@/features/import-export"; // pack:import-export
import { submissionKeys } from "@/lib/api/client";
import type { FormErrors } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { useListPanel } from "@/ui/use-list-panel";

const MAX_NAME = 120;
/** Nothing is wrong with what was entered. */
const NO_ERRORS: FormErrors<"name"> = { fields: {}, form: null };
const aboutName = (message: string): FormErrors<"name"> => ({ fields: { name: message }, form: null });

/**
 * Projects in the active tenant. The create form and Delete are shown from the list's `can`, the API's
 * decision; no role is read here (ARCH-03). Mounts anew per signed-in user and tenant, so nothing the
 * previous user or tenant loaded or created stays on screen after a switch. A failure while rendering
 * shows a message in its place, and the rest of the page stays (FE-08).
 */
export function ProjectsPanel() {
  return (
    <TenantScope loading="Loading projects…">
      {(orgId) => (
        <PanelBoundary>
          <ProjectList orgId={orgId} />
        </PanelBoundary>
      )}
    </TenantScope>
  );
}

function ProjectList({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const rowId = useId();
  // The signal stops a read the list no longer needs: a tenant or user switch, Try again, or leaving the page.
  const list = usePagedList(`projects:${orgId ?? "personal"}`, {
    fetchFirst: (signal) => api.listProjects(orgId, null, { signal }),
    fetchNext: (cursor, signal) => api.listProjects(orgId, cursor, { signal }),
  });
  const panel = useListPanel(list, (project) => api.deleteProject(orgId, project.id));
  const { headingRef, loadMoreRef, failureRef } = panel;
  const [name, setName] = useState("");
  // Only problems with what was entered: next to the name, which they mark invalid, or for the form as a whole.
  const [errors, setErrors] = useState(NO_ERRORS);
  // One Idempotency-Key per submission: Create pressed again for the same name after a failure sends the same key,
  // so a project the failed attempt did create is not created twice (API-05).
  const [keys] = useState(() => submissionKeys());
  const create = useAction((trimmed: string) => {
    setErrors(NO_ERRORS);
    panel.clear();
    return api.createProject(orgId, trimmed, keys.keyFor(trimmed));
  });

  // The first page's decision holds for the pages after it; with no answer yet, nothing is offered.
  const { first, items } = list;
  const can = first.data?.can;
  // pack:first-steps:start
  // The dashboard's card of first steps asks again when the first project appears or the last one goes.
  useFirstStepsSignal(first.data ? items.length > 0 : undefined);
  // pack:first-steps:end

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setErrors(aboutName("Enter a project name."));
      return;
    }
    // Characters as the server counts them (code points): an emoji is one, not two.
    if ([...trimmed].length > MAX_NAME) {
      setErrors(aboutName(`Use at most ${MAX_NAME} characters.`));
      return;
    }
    const result = await create.run(trimmed);
    if (!result) return;
    if (result.ok) {
      keys.succeeded();
      list.add(result.value);
      setName("");
      panel.announce(`Created “${result.value.name}”.`);
      return;
    }
    // What the server said about the name goes next to it, the rest about the input to the form; any
    // other failure to the shared error view. The name stays in the field, so nothing is lost if the session
    // expired (FE-04).
    const placed = inputErrors(result.error, ["name"], "name");
    if (placed) setErrors(placed);
    else panel.fail(result.error);
  }

  return (
    <section className="card" aria-labelledby="projects-title">
      <h2 id="projects-title" ref={headingRef} tabIndex={-1}>
        Projects
      </h2>
      {can?.create && (
        <form className="inline-form" onSubmit={onCreate} noValidate>
          <TextField
            label="New project name"
            value={name}
            onChange={setName}
            error={errors.fields.name}
            // In UTF-16 units: room for MAX_NAME characters of any kind; onCreate checks the count.
            maxLength={MAX_NAME * 2}
            autoComplete="off"
            dir="auto"
          >
            <button type="submit" className="button button-primary" disabled={create.pending}>
              {create.pending ? "Creating…" : "Create"}
            </button>
          </TextField>
          <FormError message={errors.form} />
        </form>
      )}
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {panel.announcement}
      </p>
      {panel.failure && (
        <div ref={failureRef}>
          <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
        </div>
      )}

      {first.loading && <LoadingState label="Loading projects…" />}
      {first.error !== undefined && <ErrorState error={first.error} onRetry={panel.startOver} />}
      {first.data && items.length === 0 && (
        <EmptyState title="No projects yet">
          {can?.create && <p>Create your first project above.</p>}
        </EmptyState>
      )}
      {first.data && items.length > 0 && (
        <ul className="list">
          {items.map((project, index) => (
            <li key={project.id} className="list-item">
              <span id={`${rowId}-name-${index}`} dir="auto">
                {project.name}
              </span>
              <span className="muted">{new Date(project.created_at).toLocaleDateString()}</span>
              {can?.delete && (
                // Named "Delete <name>" through aria-labelledby: error reports copy aria-label, never text.
                <button
                  ref={panel.deleteButton(project.id)}
                  id={`${rowId}-delete-${index}`}
                  type="button"
                  className="button button-small"
                  aria-labelledby={`${rowId}-delete-${index} ${rowId}-name-${index}`}
                  disabled={panel.isDeleting(project.id)}
                  onClick={() => void panel.deleteItem(project)}
                >
                  {panel.isDeleting(project.id) ? "Deleting…" : "Delete"}
                </button>
              )}
            </li>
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
      {/* pack:import-export:start */}
      <ImportExportButtons orgId={orgId} kind="projects" onImported={list.restart} retryFocus={headingRef} />
      {/* pack:import-export:end */}
    </section>
  );
}
