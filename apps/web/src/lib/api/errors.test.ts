// @vitest-environment node
import { expectTypeOf } from "vitest";

import {
  API_ERROR_CODES,
  ApiError,
  formErrors,
  hasCode,
  isInputError,
  presentError,
  type ApiErrorCode,
  type ErrorCode,
  type ErrorPresentation,
  type FieldIssue,
  type FormErrors,
} from "./errors";

/**
 * FE-10: one mapping from API errors to what the user reads and the action offered. Every code the mapping
 * names is listed here with its exact copy, so a changed title, a changed recovery action, or a server
 * message shown where it must not be, fails by name. client.test.ts covers the same mapping through the client.
 */
const SERVER = "A message the server wrote for the user.";
const REQUEST_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0";
const GENERIC: ErrorPresentation = {
  title: "Something went wrong",
  message: "An unexpected error occurred.",
  action: "retry",
};
const UNAVAILABLE: ErrorPresentation = { title: "Temporarily unavailable", message: SERVER, action: "retry" };
const REFUSED: ErrorPresentation = { title: "Could not complete this", message: SERVER, action: "none" };

/** [status, code, what the user is shown]. A message of SERVER is the server's own text, shown as it is. */
const TABLE: [number, ApiErrorCode, ErrorPresentation][] = [
  [422, "VALIDATION_FAILED", { title: "Check your input", message: SERVER, action: "none" }],
  [409, "CONFLICT", { title: "Could not complete this", message: SERVER, action: "retry" }],
  [400, "INVALID_REQUEST", { title: "Request not accepted", message: SERVER, action: "retry" }],
  [400, "CONTEXT_TOO_LONG", { title: "Too long", message: SERVER, action: "none" }], // pack:llm
  [
    401,
    "UNAUTHENTICATED",
    { title: "Your session has ended", message: "Sign in again to continue.", action: "sign-in" },
  ],
  [0, "AUTH_UNAVAILABLE", { title: "Sign-in unavailable", message: SERVER, action: "retry" }],
  [403, "ENTITLEMENT_REQUIRED", { title: "Pro feature", message: SERVER, action: "upgrade" }], // pack:stripe
  [403, "FORBIDDEN", { title: "Not allowed", message: SERVER, action: "none" }],
  // The same submission's first attempt is still running: its own copy, not the API's text about the header.
  [
    409,
    "IDEMPOTENCY_KEY_IN_USE",
    {
      title: "Still in progress",
      message: "Your last attempt is still being processed. Wait a moment, then try again.",
      action: "retry",
    },
  ],
  [
    404,
    "NOT_FOUND",
    {
      title: "Not found",
      message: "This item does not exist or you do not have access to it.",
      action: "none",
    },
  ],
  [
    429,
    "RATE_LIMITED",
    { title: "Slow down", message: "Too many requests. Wait a moment and try again.", action: "retry" },
  ],
  // A shared budget, not the user's own pace: retrying soon cannot help.
  [429, "BUDGET_EXCEEDED", { title: "Limit reached", message: SERVER, action: "none" }],
  [503, "DEPENDENCY_UNAVAILABLE", UNAVAILABLE],
  [503, "NOT_CONFIGURED", UNAVAILABLE],
  [0, "NETWORK_ERROR", UNAVAILABLE],
  [0, "TIMEOUT", UNAVAILABLE],
  // A failure of ours, or a response outside the contract: its text is never shown.
  [500, "INTERNAL_ERROR", GENERIC],
  [502, "HTTP_ERROR", GENERIC],
  [404, "HTTP_ERROR", GENERIC],
  // Not the API's answer (the hosting platform's or a proxy's), and still a limit: waiting is what helps.
  [
    429,
    "HTTP_ERROR",
    { title: "Slow down", message: "Too many requests. Wait a moment and try again.", action: "retry" },
  ],
  // No presentation of their own: presented by status, as a code a newer API adds is.
  [405, "METHOD_NOT_ALLOWED", REFUSED],
  [413, "PAYLOAD_TOO_LARGE", REFUSED],
  [415, "UNSUPPORTED_MEDIA_TYPE", REFUSED],
  [400, "WEBHOOK_SIGNATURE_INVALID", REFUSED],
  [404, "UNRECOGNIZED_CODE", REFUSED],
];

/** What a code with no presentation of its own shows, by the response's status. */
const BY_STATUS: [number, ErrorPresentation][] = [
  [399, GENERIC],
  [400, REFUSED],
  [404, REFUSED],
  [499, REFUSED],
  [500, GENERIC],
  [502, GENERIC],
  [503, UNAVAILABLE],
  [504, GENERIC],
];

const BY_STATUS_CODES = [
  "INTERNAL_ERROR",
  "METHOD_NOT_ALLOWED",
  "PAYLOAD_TOO_LARGE",
  "UNSUPPORTED_MEDIA_TYPE",
  "WEBHOOK_SIGNATURE_INVALID",
  "UNRECOGNIZED_CODE",
] as const;

/** A problem body as the API sends it (RFC 9457). */
const problem = (code: string, status: number, extra: Record<string, unknown> = {}) => ({
  type: "about:blank",
  title: "A title",
  status,
  code,
  detail: SERVER,
  request_id: REQUEST_ID,
  ...extra,
});

/** A failed response, as the client sees it once openapi-fetch has read the body apart. */
const failed = (status: number, headers: Record<string, string> = {}) =>
  new Response(null, { status, headers });

describe("presentError", () => {
  it.each(TABLE)("presents %i %s", (status, code, expected) => {
    expect(
      presentError(new ApiError(status, code, SERVER, "req-1")),
      `${code}: the title, the copy, or the recovery action changed`,
    ).toEqual(expected);
  });

  it("has a row for every code, so a new code cannot go untested", () => {
    expect(new Set(TABLE.map(([, code]) => code))).toEqual(new Set(API_ERROR_CODES));
  });

  describe.each(BY_STATUS_CODES)("%s, which has no presentation of its own", (code) => {
    it.each(BY_STATUS)("is presented by its status: %i", (status, expected) => {
      expect(presentError(new ApiError(status, code, SERVER, null))).toEqual(expected);
    });
  });

  it.each(BY_STATUS)(
    "presents a code this build does not know, from the wire, with status %i",
    (status, expected) => {
      const error = ApiError.fromResponse(failed(status), problem("A_MODULE_CODE", status));
      expect(error).toMatchObject({ code: "UNRECOGNIZED_CODE", wireCode: "A_MODULE_CODE" });
      expect(presentError(error)).toEqual(expected);
    },
  );

  it("never shows the text of anything that is not an API error", () => {
    const detail = "Database exploded at db.internal:5432";
    for (const error of [
      new Error(detail),
      detail,
      null,
      undefined,
      { code: "NOT_FOUND", message: detail },
    ]) {
      expect(presentError(error)).toEqual(GENERIC);
    }
  });

  it("shows the copy of the errors the client raises itself", () => {
    expect(presentError(ApiError.network())).toEqual({
      title: "Temporarily unavailable",
      message: "Could not reach the server. Check your connection and try again.",
      action: "retry",
    });
    expect(presentError(ApiError.timeout())).toEqual({
      title: "Temporarily unavailable",
      message: "The server took too long to respond. Try again.",
      action: "retry",
    });
    expect(presentError(ApiError.authUnavailable())).toEqual({
      title: "Sign-in unavailable",
      message: "Sign-in could not be loaded. Check your connection, then reload the page.",
      action: "retry",
    });
    expect(presentError(ApiError.unexpectedResponse(200))).toEqual(GENERIC);
  });

  it("presents a code that got past the types by its status, and never throws", () => {
    const cast = new ApiError(404, "NOT_A_CODE" as ApiErrorCode, SERVER, null);
    expect(presentError(cast)).toEqual(REFUSED);
    expect(presentError(new ApiError(500, "toString" as ApiErrorCode, SERVER, null))).toEqual(GENERIC);
  });

  describe("how long to wait, when the server says", () => {
    const limited = (
      code: "RATE_LIMITED" | "BUDGET_EXCEEDED",
      retryAfterSeconds: number | null,
      text = SERVER,
    ) => presentError(new ApiError(429, code, text, null, { retryAfterSeconds }));

    it.each([
      [1, "1 second"],
      [30, "30 seconds"],
      [59, "59 seconds"],
      [60, "1 minute"],
      [61, "2 minutes"],
      [120, "2 minutes"],
      [121, "3 minutes"],
      [3540, "59 minutes"],
      // Rounding 3541 s up to minutes would give "60 minutes".
      [3541, "1 hour"],
      [3600, "1 hour"],
      [3601, "2 hours"],
      [10_800, "3 hours"],
      [86_400, "24 hours"],
      [0.2, "1 second"],
    ])("tells %f s as %s, rounded up", (seconds, text) => {
      expect(limited("RATE_LIMITED", seconds)).toEqual({
        title: "Slow down",
        message: `Too many requests. Try again in about ${text}.`,
        action: "retry",
      });
      expect(limited("BUDGET_EXCEEDED", seconds, "Budget used up.")).toEqual({
        title: "Limit reached",
        message: `Budget used up. Try again in about ${text}.`,
        action: "none",
      });
    });

    it.each([[null], [0], [-1], [Number.NaN], [Number.POSITIVE_INFINITY]])(
      "keeps today's text when the wait is %s",
      (seconds) => {
        expect(limited("RATE_LIMITED", seconds).message).toBe(
          "Too many requests. Wait a moment and try again.",
        );
        expect(limited("BUDGET_EXCEEDED", seconds).message).toBe(SERVER);
      },
    );

    it("lets the wait replace the API's own 'Try again later.' instead of repeating it", () => {
      const api = "The usage budget for this feature is used up. Try again later.";
      expect(limited("BUDGET_EXCEEDED", 7200, api).message).toBe(
        "The usage budget for this feature is used up. Try again in about 2 hours.",
      );
      expect(limited("BUDGET_EXCEEDED", 7200, "Try again later.").message).toBe(
        "Try again in about 2 hours.",
      );
      expect(limited("BUDGET_EXCEEDED", null, api).message).toBe(api);
    });

    it("changes no other code's copy", () => {
      const error = new ApiError(503, "DEPENDENCY_UNAVAILABLE", SERVER, null, { retryAfterSeconds: 120 });
      expect(presentError(error)).toEqual(UNAVAILABLE);
    });
  });
});

describe("ApiError", () => {
  it("keeps the four-argument constructor, with nothing more known", () => {
    const error = new ApiError(404, "NOT_FOUND", "Not found.", "req-1");
    expect(error).toBeInstanceOf(Error);
    expect(error).toMatchObject({
      name: "ApiError",
      status: 404,
      code: "NOT_FOUND",
      message: "Not found.",
      requestId: "req-1",
      fieldErrors: [],
      fieldErrorsTruncated: false,
      retryAfterSeconds: null,
      wireCode: null,
    });
  });

  it("takes what more a response said as a fifth argument", () => {
    const fieldErrors = [{ location: "body", field: "name", message: "Required", type: "missing" }];
    const error = new ApiError(422, "VALIDATION_FAILED", "Invalid.", null, {
      fieldErrors,
      fieldErrorsTruncated: true,
      retryAfterSeconds: 3,
    });
    expect(error).toMatchObject({
      fieldErrors,
      fieldErrorsTruncated: true,
      retryAfterSeconds: 3,
      wireCode: null,
    });
    const unknown = new ApiError(404, "UNRECOGNIZED_CODE", "Gone.", null, { wireCode: "REPORT_NOT_READY" });
    expect(unknown.wireCode).toBe("REPORT_NOT_READY");
  });
});

describe("ApiError.fromResponse", () => {
  const validation = {
    detail: "The request body or parameters are invalid.",
    errors: [
      { loc: ["body", "name"], msg: "String should have at least 1 character", type: "string_too_short" },
      { loc: ["body", "items", "0", "name"], msg: "Field required", type: "missing" },
      { loc: ["body"], msg: "Input should be a valid dictionary", type: "model_attributes_type" },
      { loc: ["query", "limit"], msg: "Input should be less than or equal to 100", type: "less_than_equal" },
    ],
  };

  it("keeps a problem's status, code, message, and request ID", () => {
    const error = ApiError.fromResponse(failed(403), problem("FORBIDDEN", 403));
    expect(error).toMatchObject({
      status: 403,
      code: "FORBIDDEN",
      message: SERVER,
      requestId: REQUEST_ID,
      fieldErrors: [],
      fieldErrorsTruncated: false,
      retryAfterSeconds: null,
      wireCode: null,
    });
  });

  it.each(
    API_ERROR_CODES.filter(
      (code) => !["NETWORK_ERROR", "TIMEOUT", "AUTH_UNAVAILABLE", "UNRECOGNIZED_CODE"].includes(code),
    ),
  )("knows %s, which the API sends", (code) => {
    const error = ApiError.fromResponse(failed(400), problem(code, 400));
    expect(error).toMatchObject({ code, wireCode: null });
  });

  it("splits a 422's field errors into where the value was sent and which field it is", () => {
    const error = ApiError.fromResponse(
      failed(422),
      problem("VALIDATION_FAILED", 422, { ...validation, errors_truncated: true }),
    );
    expect(error).toMatchObject({ status: 422, code: "VALIDATION_FAILED", message: validation.detail });
    expect(error.fieldErrors).toEqual<FieldIssue[]>([
      {
        location: "body",
        field: "name",
        message: "String should have at least 1 character",
        type: "string_too_short",
      },
      // Nested paths are joined with dots.
      { location: "body", field: "items.0.name", message: "Field required", type: "missing" },
      // The location itself is invalid: no field.
      {
        location: "body",
        field: "",
        message: "Input should be a valid dictionary",
        type: "model_attributes_type",
      },
      {
        location: "query",
        field: "limit",
        message: "Input should be less than or equal to 100",
        type: "less_than_equal",
      },
    ]);
    expect(error.fieldErrorsTruncated).toBe(true);
  });

  it("reports no truncation unless the server says so", () => {
    for (const flag of [undefined, false, "true", 1, null]) {
      const error = ApiError.fromResponse(
        failed(422),
        problem("VALIDATION_FAILED", 422, { ...validation, errors_truncated: flag }),
      );
      expect(error.fieldErrors).toHaveLength(4);
      expect(error.fieldErrorsTruncated).toBe(false);
    }
  });

  it("takes field errors only from a VALIDATION_FAILED problem", () => {
    const error = ApiError.fromResponse(
      failed(409),
      problem("CONFLICT", 409, { ...validation, errors_truncated: true }),
    );
    expect(error.fieldErrors).toEqual([]);
    expect(error.fieldErrorsTruncated).toBe(false);
  });

  it("skips an entry that is not a field error, and turns a number in a path into text", () => {
    const error = ApiError.fromResponse(
      failed(422),
      problem("VALIDATION_FAILED", 422, {
        errors: [
          null,
          "name",
          { loc: "body", msg: "Not a list", type: "x" },
          { loc: ["body", "a"], type: "x" },
          { loc: ["body", "items", 0, "name"], msg: "Required", type: 5 },
        ],
      }),
    );
    expect(error.fieldErrors).toEqual([
      { location: "body", field: "items.0.name", message: "Required", type: "" },
    ]);
    const noList = ApiError.fromResponse(failed(422), problem("VALIDATION_FAILED", 422, { errors: "name" }));
    expect(noList.fieldErrors).toEqual([]);
    const noLocation = ApiError.fromResponse(
      failed(422),
      problem("VALIDATION_FAILED", 422, { errors: [{ loc: [], msg: "Invalid", type: "x" }] }),
    );
    expect(noLocation.fieldErrors).toEqual([{ location: "", field: "", message: "Invalid", type: "x" }]);
  });

  describe("code", () => {
    it("is UNRECOGNIZED_CODE for a code this build does not know, and keeps what the server sent", () => {
      const error = ApiError.fromResponse(
        failed(404),
        problem("REPORT_NOT_READY", 404, { detail: "Still preparing." }),
      );
      expect(error).toMatchObject({
        status: 404,
        code: "UNRECOGNIZED_CODE",
        wireCode: "REPORT_NOT_READY",
        message: "Still preparing.",
        requestId: REQUEST_ID,
      });
      expect(presentError(error)).toEqual({
        title: "Could not complete this",
        message: "Still preparing.",
        action: "none",
      });
    });

    it.each([
      "NETWORK_ERROR",
      "TIMEOUT",
      "AUTH_UNAVAILABLE",
      "UNRECOGNIZED_CODE",
      "",
      "toString",
      "validation_failed",
    ])("does not let a response claim %j, which is not a code the API sends", (code) => {
      const error = ApiError.fromResponse(failed(502), problem(code, 502));
      expect(error).toMatchObject({ code: "UNRECOGNIZED_CODE", wireCode: code });
    });
  });

  describe("a response that is not a problem", () => {
    it.each([
      ["a missing body", undefined],
      ["an empty body", ""],
      ["null", null],
      ["text", "Bad gateway"],
      ["a number", 502],
      ["a list", [problem("NOT_FOUND", 404)]],
      ["JSON of another shape", { detail: "upstream said no" }],
      ["a body without a status", { code: "NOT_FOUND", detail: "Gone." }],
      ["a body without a detail", { code: "NOT_FOUND", status: 404 }],
      ["a code that is not text", { code: 404, status: 404, detail: "Gone." }],
      ["a detail that is not text", { code: "NOT_FOUND", status: 404, detail: { text: "Gone." } }],
    ])("is an unexpected response, with %s", (_label, body) => {
      const error = ApiError.fromResponse(failed(502), body);
      expect(error).toMatchObject({
        status: 502,
        code: "HTTP_ERROR",
        message: ApiError.unexpectedResponse(502).message,
        requestId: null,
        fieldErrors: [],
        wireCode: null,
      });
      expect(error.message).not.toContain("upstream");
      expect(presentError(error)).toEqual(GENERIC);
    });
  });

  describe("X-Request-ID", () => {
    it("is read from the header when the body is not a problem", () => {
      const error = ApiError.fromResponse(failed(502, { "X-Request-ID": REQUEST_ID }), "Bad gateway");
      expect(error).toMatchObject({ code: "HTTP_ERROR", requestId: REQUEST_ID });
    });

    it("is read from the header when the problem has none", () => {
      for (const request_id of [null, undefined, ""]) {
        const error = ApiError.fromResponse(
          failed(500, { "x-request-id": REQUEST_ID }),
          problem("INTERNAL_ERROR", 500, { request_id }),
        );
        expect(error.requestId).toBe(REQUEST_ID);
      }
    });

    it("is the problem's own when it has one", () => {
      const error = ApiError.fromResponse(
        failed(500, { "X-Request-ID": "header-id-1234" }),
        problem("INTERNAL_ERROR", 500, { request_id: "body-id-12345" }),
      );
      expect(error.requestId).toBe("body-id-12345");
    });

    it.each([
      ["too short", "short"],
      ["too long", "a".repeat(65)],
      ["with a space", "has a space inside"],
      ["with a slash", "path/like/id1"],
      ["markup", "<script>alert(1)</script>"],
      ["two IDs", "first-id-1234, second-id-5678"],
    ])("is not taken from the header when it is %s", (_label, header) => {
      expect(
        ApiError.fromResponse(failed(502, { "X-Request-ID": header }), "Bad gateway").requestId,
      ).toBeNull();
      expect(
        ApiError.fromResponse(
          failed(500, { "X-Request-ID": header }),
          problem("INTERNAL_ERROR", 500, { request_id: null }),
        ).requestId,
      ).toBeNull();
    });

    it.each(["abcdefgh", "a".repeat(64), "0f1e2d3c-4b5a.6978_8796"])("takes %s, in the API's shape", (id) => {
      expect(ApiError.fromResponse(failed(502, { "X-Request-ID": id }), "x").requestId).toBe(id);
    });
  });

  describe("Retry-After", () => {
    afterEach(() => vi.useRealTimers());
    const retryAfter = (value: string | null, status = 429) =>
      ApiError.fromResponse(
        failed(status, value === null ? {} : { "Retry-After": value }),
        problem("RATE_LIMITED", status),
      ).retryAfterSeconds;

    it.each([
      ["1", 1],
      ["120", 120],
      ["0", 0],
      ["007", 7],
      ["86400", 86_400],
    ])("reads %j as seconds", (value, seconds) => {
      expect(retryAfter(value)).toBe(seconds);
    });

    it("reads an HTTP-date as the seconds from now, rounded up", () => {
      vi.useFakeTimers({ now: new Date("2026-12-07T12:00:00.500Z") });
      expect(retryAfter("Mon, 07 Dec 2026 12:02:00 GMT")).toBe(120);
      expect(retryAfter("Mon, 07 Dec 2026 12:00:01 GMT")).toBe(1);
      expect(retryAfter(new Date(Date.now() + 3_600_000).toUTCString())).toBe(3600);
      // The obsolete RFC 850 form is still read.
      expect(retryAfter("Monday, 07-Dec-26 12:02:00 GMT")).toBe(120);
    });

    it("never goes negative for a date already past", () => {
      vi.useFakeTimers({ now: new Date("2026-12-07T12:00:00Z") });
      expect(retryAfter("Mon, 07 Dec 2026 11:00:00 GMT")).toBe(0);
      expect(retryAfter("Mon, 07 Dec 2026 12:00:00 GMT")).toBe(0);
    });

    it("is null when the response gave none", () => {
      expect(retryAfter(null)).toBeNull();
    });

    it.each([
      [""],
      ["   "],
      ["soon"],
      ["1e3"],
      ["0x10"],
      ["12 s"],
      ["120, 120"],
      // More than a number can hold exactly.
      ["99999999999999999999"],
      // Date.parse reads each of these as a date (a decimal, or a sign, as one in 2001), and they are no HTTP-date.
      ["1.5"],
      ["-5"],
      ["+5"],
      ["2026-12-07T12:02:00Z"],
      ["12/07/2026"],
      // An HTTP-date in shape that is no date.
      ["Mon"],
      ["Mon, garbage GMT"],
      ["Mon, 99 Foo 2026 25:61:61 GMT"],
    ])("is null for %j, which is malformed", (value) => {
      expect(retryAfter(value)).toBeNull();
    });

    it("tells the wait of a 429 that is not the API's own, and never its text", () => {
      const platform = ApiError.fromResponse(failed(429, { "Retry-After": "120" }), "Too Many Requests");
      expect(presentError(platform)).toEqual({
        title: "Slow down",
        message: "Too many requests. Try again in about 2 minutes.",
        action: "retry",
      });
    });

    it("is read from a response that is not a problem too, and from any status", () => {
      const proxied = ApiError.fromResponse(failed(503, { "Retry-After": "30" }), "<html>Busy</html>");
      expect(proxied).toMatchObject({ code: "HTTP_ERROR", retryAfterSeconds: 30 });
      expect(retryAfter("45", 503)).toBe(45);
    });
  });
});

describe("hasCode", () => {
  it("is true for an ApiError with that code", () => {
    expect(hasCode(new ApiError(404, "NOT_FOUND", "x", null), "NOT_FOUND")).toBe(true);
    expect(hasCode(ApiError.timeout(), "TIMEOUT")).toBe(true);
    expect(hasCode(ApiError.fromResponse(failed(404), problem("NEW_CODE", 404)), "UNRECOGNIZED_CODE")).toBe(
      true,
    );
  });

  it("is false for another code, and for anything that is not an ApiError", () => {
    expect(hasCode(new ApiError(404, "NOT_FOUND", "x", null), "FORBIDDEN")).toBe(false);
    for (const other of [new Error("NOT_FOUND"), { code: "NOT_FOUND" }, "NOT_FOUND", null, undefined, 404]) {
      expect(hasCode(other, "NOT_FOUND")).toBe(false);
    }
  });

  it("narrows an unknown error to an ApiError", () => {
    const caught: unknown = new ApiError(403, "FORBIDDEN", "x", null);
    if (hasCode(caught, "FORBIDDEN")) {
      expectTypeOf(caught).toEqualTypeOf<ApiError>();
      expect(caught.status).toBe(403);
    } else {
      expect.unreachable("the error has the code");
    }
  });
});

describe("isInputError", () => {
  it.each(API_ERROR_CODES)("is %s an input error?", (code) => {
    const expected = ["VALIDATION_FAILED", "INVALID_REQUEST", "CONFLICT"].includes(code);
    expect(isInputError(new ApiError(400, code, "x", null))).toBe(expected);
  });

  it("is false for anything that is not an ApiError", () => {
    expect(isInputError(new Error("VALIDATION_FAILED"))).toBe(false);
    expect(isInputError({ code: "VALIDATION_FAILED" })).toBe(false);
    expect(isInputError(undefined)).toBe(false);
  });
});

describe("formErrors", () => {
  const FIELDS = ["name", "email"] as const;
  const issue = (location: string, field: string, message: string): FieldIssue => ({
    location,
    field,
    message,
    type: "value_error",
  });
  const rejected = (...fieldErrors: FieldIssue[]) =>
    new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", null, {
      fieldErrors,
    });

  it("returns what belongs next to each field, and nothing for the form when every issue found its field", () => {
    const result = formErrors(
      rejected(issue("body", "name", "Too short"), issue("body", "email", "Not an email")),
      FIELDS,
    );
    expect(result).toEqual({ fields: { name: "Too short", email: "Not an email" }, form: null });
    expectTypeOf(result).toEqualTypeOf<FormErrors<"name" | "email">>();
    expectTypeOf(result.fields).toEqualTypeOf<Partial<Record<"name" | "email", string>>>();
    expectTypeOf(result.form).toEqualTypeOf<string | null>();
  });

  it("sends an issue for a field the form does not have to the form", () => {
    expect(formErrors(rejected(issue("body", "nickname", "Not allowed")), FIELDS)).toEqual({
      fields: {},
      form: "Not allowed",
    });
    expect(
      formErrors(
        rejected(issue("body", "name", "Too short"), issue("body", "nickname", "Not allowed")),
        FIELDS,
      ),
    ).toEqual({
      fields: { name: "Too short" },
      form: "Not allowed",
    });
  });

  it("sends an issue for the whole body, or an empty list of fields, to the form", () => {
    expect(formErrors(rejected(issue("body", "", "Invalid body")), FIELDS)).toEqual({
      fields: {},
      form: "Invalid body",
    });
    expect(formErrors(rejected(issue("body", "name", "Too short")), [])).toEqual({
      fields: {},
      form: "Too short",
    });
  });

  it("matches only the body: the same name in the query, path, or header goes to the form", () => {
    for (const location of ["query", "path", "header", "cookie", ""]) {
      expect(formErrors(rejected(issue(location, "name", "Elsewhere")), FIELDS)).toEqual({
        fields: {},
        form: "Elsewhere",
      });
    }
  });

  it("keeps the first issue for a field, and does not move the others to the form", () => {
    expect(
      formErrors(rejected(issue("body", "name", "First"), issue("body", "name", "Second")), FIELDS),
    ).toEqual({ fields: { name: "First" }, form: null });
  });

  it("gives one string for several issues that match no field", () => {
    const result = formErrors(
      rejected(
        issue("body", "a", "Field required"),
        issue("query", "limit", "Input should be a valid integer"),
      ),
      FIELDS,
    );
    expect(result.form).toBe("Field required. Input should be a valid integer.");
    // A message that ends a sentence already is not given a second full stop, and one said twice is said once.
    expect(
      formErrors(
        rejected(
          issue("body", "a", "Name is taken."),
          issue("body", "b", "Is it ok?"),
          issue("body", "c", "Field required"),
          issue("body", "d", "Field required"),
        ),
        FIELDS,
      ).form,
    ).toBe("Name is taken. Is it ok? Field required.");
  });

  it("gives the error's own message when it lists no issue, input error or not", () => {
    for (const error of [
      new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", null),
      new ApiError(409, "CONFLICT", "This project already exists.", null),
      new ApiError(400, "INVALID_REQUEST", "The cursor is invalid.", null),
      new ApiError(403, "FORBIDDEN", "Only admins can do this.", null),
      new ApiError(404, "NOT_FOUND", "Not found.", null),
      new ApiError(429, "RATE_LIMITED", "Too many.", null, { retryAfterSeconds: 120 }),
      ApiError.network(),
    ]) {
      expect(formErrors(error, FIELDS)).toEqual({ fields: {}, form: presentError(error).message });
    }
    expect(formErrors(new ApiError(409, "CONFLICT", "This project already exists.", null), FIELDS).form).toBe(
      "This project already exists.",
    );
    expect(
      formErrors(new ApiError(429, "RATE_LIMITED", "Too many.", null, { retryAfterSeconds: 120 }), FIELDS)
        .form,
    ).toBe("Too many requests. Try again in about 2 minutes.");
  });

  it("gives the generic message for anything that is not an ApiError", () => {
    for (const error of [
      new Error("Database exploded at db.internal:5432"),
      "boom",
      null,
      undefined,
      { fieldErrors: [issue("body", "name", "x")] },
    ]) {
      expect(formErrors(error, FIELDS)).toEqual({ fields: {}, form: GENERIC.message });
    }
  });

  it("works end to end from a response", () => {
    const error = ApiError.fromResponse(
      failed(422),
      problem("VALIDATION_FAILED", 422, {
        errors: [
          { loc: ["body", "name"], msg: "String should have at least 1 character", type: "string_too_short" },
          { loc: ["body", "extra"], msg: "Extra inputs are not permitted", type: "extra_forbidden" },
        ],
      }),
    );
    expect(formErrors(error, FIELDS)).toEqual({
      fields: { name: "String should have at least 1 character" },
      form: "Extra inputs are not permitted",
    });
  });

  it("treats field names as plain data: nothing reaches the prototype", () => {
    const hostile = formErrors(
      rejected(issue("body", "__proto__", "Polluted"), issue("body", "toString", "Shadowed")),
      ["__proto__", "toString"],
    );
    expect(Object.getPrototypeOf(hostile.fields)).toBe(Object.prototype);
    expect(Object.hasOwn(hostile.fields, "__proto__")).toBe(true);
    expect(Object.hasOwn(hostile.fields, "toString")).toBe(true);
    expect(({} as Record<string, unknown>)["polluted"]).toBeUndefined();
    // An issue for a name only Object.prototype has is not a field of the form.
    expect(formErrors(rejected(issue("body", "constructor", "No")), FIELDS)).toEqual({
      fields: {},
      form: "No",
    });
  });
});

describe("compile-time codes (enforced by `pnpm typecheck`)", () => {
  it("types exactly the codes the API sends and the client raises", () => {
    expectTypeOf<ApiErrorCode>().toEqualTypeOf<
      ErrorCode | "NETWORK_ERROR" | "TIMEOUT" | "AUTH_UNAVAILABLE" | "UNRECOGNIZED_CODE"
    >();
    expectTypeOf<(typeof API_ERROR_CODES)[number]>().toEqualTypeOf<ApiErrorCode>();
    expectTypeOf<ApiError["code"]>().toEqualTypeOf<ApiErrorCode>();
    expectTypeOf<ApiError["fieldErrors"]>().toEqualTypeOf<readonly FieldIssue[]>();
    expectTypeOf<ApiError["retryAfterSeconds"]>().toEqualTypeOf<number | null>();
    expectTypeOf<ApiError["wireCode"]>().toEqualTypeOf<string | null>();
  });

  it("rejects a code that is not one", () => {
    // Never invoked: each line must fail to compile, or `tsc` reports an unused directive.
    const misuse = (error: unknown, known: ApiError) => {
      // @ts-expect-error -- misspelled code
      void hasCode(error, "NOT_FOUNd");
      // @ts-expect-error -- not a code at all
      void new ApiError(404, "MADE_UP", "x", null);
      // @ts-expect-error -- a code from another API
      void new ApiError(404, "ERR_NOT_FOUND", "x", null);
      // @ts-expect-error -- a plain string is not a code
      void new ApiError(404, String(known.code), "x", null);
      // @ts-expect-error -- the fifth argument names only what the response said
      void new ApiError(404, "NOT_FOUND", "x", null, { shown: true });
      // @ts-expect-error -- fieldErrors is read-only
      known.fieldErrors = [];
      // @ts-expect-error -- and so is the list
      known.fieldErrors.push({ location: "body", field: "name", message: "m", type: "t" });
      // @ts-expect-error -- the form's fields are names, not numbers
      void formErrors(error, [1, 2]);
    };
    expect(misuse).toBeTypeOf("function");
  });
});
