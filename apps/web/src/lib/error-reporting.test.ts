import { errorReporters, reportError } from "./error-reporting";

/** The adapters' reporters, put back after each test, which replaces them with its own. */
const adapters = [...errorReporters];

afterEach(() => {
  errorReporters.splice(0, errorReporters.length, ...adapters);
});

describe("reportError (OBS-06)", () => {
  it("hands the error to each reporter", () => {
    const [first, second] = [vi.fn(), vi.fn()];
    errorReporters.splice(0, errorReporters.length, first, second);
    const error = new Error("boom");
    reportError(error);
    expect(first).toHaveBeenCalledExactlyOnceWith(error);
    expect(second).toHaveBeenCalledExactlyOnceWith(error);
  });

  it("neither throws nor skips the other reporters when one of them throws", () => {
    const failing = vi.fn(() => {
      throw new Error("reporter failure");
    });
    const after = vi.fn();
    errorReporters.splice(0, errorReporters.length, failing, after);
    expect(() => reportError(new Error("boom"))).not.toThrow();
    expect(failing).toHaveBeenCalledOnce();
    expect(after).toHaveBeenCalledOnce();
  });

  it("does nothing, and does not throw, without a reporter", () => {
    errorReporters.splice(0, errorReporters.length);
    expect(() => reportError(new Error("boom"))).not.toThrow();
  });
});
