import { afterEach, describe, expect, it, vi } from "vitest";

import { saveFile } from "./save-file";

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("saving a file made in the browser", () => {
  it("offers it under its name, leaves no link behind, and gives up its address a minute later", () => {
    vi.useFakeTimers();
    if (!("createObjectURL" in URL)) {
      Object.assign(URL, { createObjectURL: () => "", revokeObjectURL: () => undefined });
    }
    const content = new Blob(["a,b"], { type: "text/csv" });
    const made = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:saved");
    const revoked = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const clicked: [string, string, boolean][] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push([this.href, this.download, this.isConnected]);
    });

    saveFile(content, "rows.csv");

    expect(made).toHaveBeenCalledWith(content);
    expect(clicked).toEqual([["blob:saved", "rows.csv", true]]);
    expect(document.querySelector("a")).toBeNull();
    vi.advanceTimersByTime(59_999);
    expect(revoked).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(revoked).toHaveBeenCalledWith("blob:saved");
  });
});
