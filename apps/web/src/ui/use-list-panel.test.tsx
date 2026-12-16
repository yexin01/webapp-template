import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ApiError } from "@/lib/api/errors";
import { usePagedList } from "@/lib/use-paged-list";
import { ErrorState } from "@/ui/state-views";

import { useListPanel } from "./use-list-panel";

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_a" }),
  useClerk: () => ({}),
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));

type Item = { id: string; name: string };
type ItemPage = { items: Item[]; next_cursor: string | null };
const page = (ids: string[], next: string | null = null): ItemPage => ({
  items: ids.map((id) => ({ id, name: `Item ${id}` })),
  next_cursor: next,
});

const fetchFirst = vi.fn<(signal: AbortSignal) => Promise<ItemPage>>();
const fetchNext = vi.fn<(cursor: string, signal: AbortSignal) => Promise<ItemPage>>();
const remove = vi.fn<(item: Item) => Promise<void>>();

/** A list panel with no copy of its own, and an action of its own that fails. */
function Harness() {
  const list = usePagedList("items", { fetchFirst, fetchNext });
  const panel = useListPanel(list, remove);
  const { headingRef, loadMoreRef, failureRef } = panel;
  return (
    <section>
      <h2 ref={headingRef} tabIndex={-1}>
        Items
      </h2>
      <button
        type="button"
        onClick={() => {
          panel.clear();
          panel.fail(ApiError.network());
        }}
      >
        Own action
      </button>
      <p role="status">{panel.announcement}</p>
      {panel.failure && (
        <div ref={failureRef}>
          <ErrorState error={panel.failure.error} onRetry={panel.failure.retry} />
        </div>
      )}
      {list.first.error !== undefined && <ErrorState error={list.first.error} onRetry={panel.startOver} />}
      <ul>
        {list.items.map((item) => (
          <li key={item.id}>
            {item.name}
            <button
              ref={panel.deleteButton(item.id)}
              type="button"
              aria-label={`Delete ${item.name}`}
              disabled={panel.isDeleting(item.id)}
              onClick={() => void panel.deleteItem(item)}
            >
              Delete
            </button>
          </li>
        ))}
      </ul>
      {list.cursor && (
        <button
          ref={loadMoreRef}
          type="button"
          disabled={list.loadingMore}
          onClick={() => void panel.loadMore()}
        >
          Load more
        </button>
      )}
    </section>
  );
}

beforeEach(() => {
  fetchFirst.mockReset().mockResolvedValue(page(["1", "2"], "c2"));
  fetchNext.mockReset().mockResolvedValue(page(["3"]));
  remove.mockReset().mockResolvedValue(undefined);
});

afterEach(() => vi.restoreAllMocks());

describe("useListPanel", () => {
  it("asks before deleting, sends nothing when the user declines, and one request for two clicks at once", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    render(<Harness />);
    const button = await screen.findByRole("button", { name: "Delete Item 1" });
    act(() => button.click());
    expect(confirm).toHaveBeenCalledWith("Delete “Item 1”? This cannot be undone.");
    expect(remove).not.toHaveBeenCalled();

    // Both clicks come before the render that disables the button.
    act(() => {
      button.click();
      button.click();
    });
    await waitFor(() => expect(screen.queryByText("Item 1")).toBeNull());
    expect(remove).toHaveBeenCalledOnce();
    expect(screen.getByRole("status")).toHaveTextContent("Deleted “Item 1”.");
  });

  it("counts an item already gone as deleted, and keeps one whose delete failed, with focus on its Delete", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    remove
      .mockRejectedValueOnce(new ApiError(404, "NOT_FOUND", "Not found.", null))
      .mockRejectedValueOnce(new ApiError(403, "FORBIDDEN", "Only admins can delete.", null));
    render(<Harness />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete Item 1" }));
    await waitFor(() => expect(screen.queryByText("Item 1")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
    // Focus goes to the neighbor of the item deleted.
    const next = screen.getByRole("button", { name: "Delete Item 2" });
    expect(next).toHaveFocus();

    await userEvent.click(next);
    expect(await screen.findByRole("alert")).toHaveTextContent("Not allowed");
    expect(screen.getByText("Item 2")).toBeInTheDocument();
    expect(next).toHaveFocus();
  });

  it("keeps Load more after a failure, with focus on it, and Try again sends the same cursor", async () => {
    fetchNext.mockRejectedValueOnce(ApiError.network());
    render(<Harness />);
    (await screen.findByRole("button", { name: "Load more" })).focus();
    await userEvent.keyboard("{Enter}");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Temporarily unavailable");
    expect(screen.getByRole("button", { name: "Load more" })).toHaveFocus();

    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Item 3")).toBeInTheDocument();
    // Each with the signal that would stop it.
    expect(fetchNext.mock.calls).toEqual([
      ["c2", expect.any(AbortSignal)],
      ["c2", expect.any(AbortSignal)],
    ]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("starts over from the first page after a refused cursor, with focus on the heading", async () => {
    fetchNext.mockRejectedValueOnce(
      new ApiError(400, "INVALID_REQUEST", "The pagination cursor is invalid.", null),
    );
    render(<Harness />);
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    const alert = await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    const retry = within(alert).getByRole("button", { name: "Try again" });
    expect(retry).toHaveFocus();

    await userEvent.click(retry);
    expect(screen.getByRole("heading", { name: "Items" })).toHaveFocus();
    expect(await screen.findByRole("button", { name: "Load more" })).toBeInTheDocument();
    expect(fetchFirst).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("clears the last result when the panel's own action starts, and shows its failure without a Try again", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<Harness />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete Item 1" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Deleted “Item 1”."));

    await userEvent.click(screen.getByRole("button", { name: "Own action" }));
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Temporarily unavailable");
    expect(within(alert).queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });
});
