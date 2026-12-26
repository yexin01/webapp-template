import { render } from "@testing-library/react";

import { accessibilityFindings } from "./axe.testing";
import { Instant } from "./instant";

const MOMENT = "2026-12-26T23:30:00Z";

describe("Instant", () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each([
    ["America/New_York", 26, 18],
    ["Asia/Tokyo", 27, 8],
  ])("writes a moment as a reader in %s says it, and gives a machine the answer's own", (zone, day, hour) => {
    vi.stubEnv("TZ", zone);
    const there = new Date(MOMENT);
    // The time zone took: without this, a reader's words and the server's could be the same ones.
    expect([there.getDate(), there.getHours()]).toEqual([day, hour]);
    const { container } = render(<Instant value={MOMENT} />);
    const time = container.querySelector("time");
    expect(time).toHaveAttribute("datetime", MOMENT);
    expect(time?.textContent).toBe(there.toLocaleString());
  });

  it("has no accessibility finding", async () => {
    const { container } = render(<Instant value={MOMENT} />);
    expect(container.querySelector("time")).not.toBeNull();
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});
