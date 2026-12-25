import type { components } from "./schema";

export type Problem = components["schemas"]["Problem"];
/** The codes the API documents. A new one may be added within /api/v1: see UNRECOGNIZED_CODE. */
export type ErrorCode = components["schemas"]["ErrorCode"];
/** Raised by the client itself: no response carries these. */
export type ClientErrorCode = "NETWORK_ERROR" | "TIMEOUT" | "AUTH_UNAVAILABLE" | "UNRECOGNIZED_CODE";
/** Every `ApiError.code`. presentError has one row for each, so a new code cannot go unpresented. */
export type ApiErrorCode = ErrorCode | ClientErrorCode;

/** One entry of a 422's `errors`, with its `loc` split into where the value was sent and which field it is. */
export type FieldIssue = {
  /** "body", "query", "path", "header" or "cookie". */
  location: string;
  /** The field's path inside the location, joined with dots ("name", "items.0.name"); "" for the location itself. */
  field: string;
  message: string;
  type: string;
};

/** What a response says beyond its status, code, and message. */
export type ApiErrorExtra = {
  fieldErrors?: readonly FieldIssue[];
  fieldErrorsTruncated?: boolean;
  retryAfterSeconds?: number | null;
  wireCode?: string | null;
};

/** The IDs the API assigns, and accepts from a caller, in X-Request-ID. */
export const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{8,64}$/;

const UNEXPECTED = "The server returned an unexpected response.";

/** A normalized API failure (API-02). Never contains submitted values. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: ApiErrorCode;
  readonly requestId: string | null;
  /** What was wrong with each field of a rejected request (a 422); empty for every other failure. */
  readonly fieldErrors: readonly FieldIssue[];
  /** The server had more issues than it lists (it sends at most 20). */
  readonly fieldErrorsTruncated: boolean;
  /** Seconds to wait before trying again, from `Retry-After`; null when the response gave none. */
  readonly retryAfterSeconds: number | null;
  /** The code the server sent, when this build does not know it (`code` is then UNRECOGNIZED_CODE). */
  readonly wireCode: string | null;

  constructor(
    status: number,
    code: ApiErrorCode,
    detail: string,
    requestId: string | null,
    extra: ApiErrorExtra = {},
  ) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.fieldErrors = extra.fieldErrors ?? [];
    this.fieldErrorsTruncated = extra.fieldErrorsTruncated ?? false;
    this.retryAfterSeconds = extra.retryAfterSeconds ?? null;
    this.wireCode = extra.wireCode ?? null;
  }

  /**
   * The one place where a failed response becomes an ApiError. `body` is what the response said: a problem
   * (RFC 9457) gives its code, message, and request ID, and a 422's field issues; anything else is a response
   * outside the contract, whose text is dropped. Retry-After and X-Request-ID are read from the headers either
   * way: the ID is a fallback, taken only in the shape the API assigns.
   */
  static fromResponse(response: Response, body: unknown): ApiError {
    const { status, headers } = response;
    const retryAfterSeconds = parseRetryAfter(headers.get("Retry-After"));
    const headerId = headers.get("X-Request-ID");
    const fallbackId = headerId !== null && REQUEST_ID_PATTERN.test(headerId) ? headerId : null;
    if (!isProblem(body)) {
      return new ApiError(status, "HTTP_ERROR", UNEXPECTED, fallbackId, { retryAfterSeconds });
    }
    const { code } = body;
    const known = isErrorCode(code);
    const validation = code === "VALIDATION_FAILED";
    return new ApiError(
      status,
      known ? code : "UNRECOGNIZED_CODE",
      body.detail,
      typeof body.request_id === "string" && body.request_id ? body.request_id : fallbackId,
      {
        fieldErrors: validation ? readFieldIssues(body.errors) : [],
        fieldErrorsTruncated: validation && body.errors_truncated === true,
        retryAfterSeconds,
        wireCode: known ? null : code,
      },
    );
  }

  static network(): ApiError {
    return new ApiError(
      0,
      "NETWORK_ERROR",
      "Could not reach the server. Check your connection and try again.",
      null,
    );
  }

  static timeout(): ApiError {
    return new ApiError(0, "TIMEOUT", "The server took too long to respond. Try again.", null);
  }

  /** A response outside the contract: a success without a JSON body, or an error that is not a problem. */
  static unexpectedResponse(status: number): ApiError {
    return new ApiError(status, "HTTP_ERROR", UNEXPECTED, null);
  }

  /** clerk-js never loaded (a blocked script, or its CDN or Frontend API is down), so no session exists. */
  static authUnavailable(): ApiError {
    return new ApiError(
      0,
      "AUTH_UNAVAILABLE",
      "Sign-in could not be loaded. Check your connection, then reload the page.",
      null,
    );
  }
}

type WireProblem = {
  code: string;
  detail: string;
  request_id?: unknown;
  errors?: unknown;
  errors_truncated?: unknown;
};

/** A problem has a string code and detail, and a status; a proxy's error page, or another API's body, has not. */
function isProblem(body: unknown): body is WireProblem {
  if (typeof body !== "object" || body === null || !("status" in body)) return false;
  const { code, detail } = body as { code?: unknown; detail?: unknown };
  return typeof code === "string" && typeof detail === "string";
}

function readFieldIssues(errors: unknown): FieldIssue[] {
  if (!Array.isArray(errors)) return [];
  return errors.flatMap((entry: unknown) => {
    if (typeof entry !== "object" || entry === null) return [];
    const { loc, msg, type } = entry as { loc?: unknown; msg?: unknown; type?: unknown };
    if (!Array.isArray(loc) || typeof msg !== "string") return [];
    const parts = loc
      .filter((part): part is string | number => typeof part === "string" || typeof part === "number")
      .map(String);
    const [location = "", ...path] = parts;
    return [{ location, field: path.join("."), message: msg, type: typeof type === "string" ? type : "" }];
  });
}

/**
 * A delay in seconds, or an HTTP-date (RFC 9110 §10.2.3) turned into the seconds from now, rounded up and
 * never negative. Anything else is null: Date.parse alone would read "1.5" as a date in 2001, so a date must
 * first look like one (a weekday, a time, GMT).
 */
function parseRetryAfter(value: string | null): number | null {
  const text = value?.trim();
  if (!text) return null;
  if (/^\d+$/.test(text)) {
    const seconds = Number(text);
    return Number.isSafeInteger(seconds) ? seconds : null;
  }
  if (!/^[A-Za-z]{3,9}, .+ \d{2}:\d{2}:\d{2} GMT$/.test(text)) return null;
  const at = Date.parse(text);
  return Number.isNaN(at) ? null : Math.max(0, Math.ceil((at - Date.now()) / 1000));
}

/** True for an ApiError with this code. Call it on an `unknown` (a catch clause): on a value typed ApiError, its else branch is `never`. */
export function hasCode(error: unknown, code: ApiErrorCode): error is ApiError {
  return error instanceof ApiError && error.code === code;
}

const INPUT_ERRORS: ReadonlySet<ApiErrorCode> = new Set<ApiErrorCode>([
  "VALIDATION_FAILED",
  "INVALID_REQUEST",
  "CONFLICT",
]);

/**
 * For a form submission: true when the server rejected what the user entered,
 * so the message belongs next to the field. Outside a form, the same codes
 * describe the request or the current state, and presentError titles them so.
 */
export function isInputError(error: unknown): boolean {
  return error instanceof ApiError && INPUT_ERRORS.has(error.code);
}

export type ErrorPresentation = {
  title: string;
  message: string;
  action:
    | "sign-in"
    | "retry"
    | "upgrade" // pack:stripe
    | "none";
};

const GENERIC: ErrorPresentation = {
  title: "Something went wrong",
  message: "An unexpected error occurred.",
  action: "retry",
};

type Presenter = (error: ApiError) => ErrorPresentation;

const unavailable: Presenter = (error) => ({
  title: "Temporarily unavailable",
  message: error.message,
  action: "retry",
});

/** For a code with no copy of its own: a module's error codes have a 4xx or 503 status, and messages written for users. */
const byStatus: Presenter = (error) => {
  if (error.status >= 400 && error.status < 500) {
    return { title: "Could not complete this", message: error.message, action: "none" };
  }
  if (error.status === 503) return unavailable(error);
  return GENERIC;
};

/** The wait as a user reads it, in the largest unit that fits and rounded up: "30 seconds", "2 minutes", "3 hours". */
function waitText(seconds: number): string {
  const count = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"}`;
  const wait = Math.ceil(seconds);
  if (wait < 60) return count(wait, "second");
  const minutes = Math.ceil(wait / 60);
  // 3541 s is "1 hour", not "60 minutes".
  return minutes < 60 ? count(minutes, "minute") : count(Math.ceil(wait / 3600), "hour");
}

const tryAgainIn = (seconds: number) => `Try again in about ${waitText(seconds)}.`;

/** A delay worth telling the user: a missing one, or one that is already over, is not. */
const isWait = (seconds: number | null): seconds is number =>
  seconds !== null && Number.isFinite(seconds) && seconds > 0;

const rateLimited: Presenter = (error) => ({
  title: "Slow down",
  message: isWait(error.retryAfterSeconds)
    ? `Too many requests. ${tryAgainIn(error.retryAfterSeconds)}`
    : "Too many requests. Wait a moment and try again.",
  action: "retry",
});

/**
 * How each code the API sends is presented. A code added to the contract fails to compile until it has a row
 * here (and a row removed from the contract, until it is gone): `byStatus` is the row for a code whose
 * messages are written for users, the way a module's own error codes are.
 */
const API_PRESENTERS: Record<ErrorCode, Presenter> = {
  VALIDATION_FAILED: (error) => ({ title: "Check your input", message: error.message, action: "none" }),
  // The current state does not allow it, for example the item already exists.
  CONFLICT: (error) => ({ title: "Could not complete this", message: error.message, action: "retry" }),
  INVALID_REQUEST: (error) => ({ title: "Request not accepted", message: error.message, action: "retry" }),
  CONTEXT_TOO_LONG: (error) => ({ title: "Too long", message: error.message, action: "none" }), // pack:llm
  // The first attempt of the same submission is still running (API-05): sending it again shortly gets its result.
  IDEMPOTENCY_KEY_IN_USE: () => ({
    title: "Still in progress",
    message: "Your last attempt is still being processed. Wait a moment, then try again.",
    action: "retry",
  }),
  UNAUTHENTICATED: () => ({
    title: "Your session has ended",
    message: "Sign in again to continue.",
    action: "sign-in",
  }),
  ENTITLEMENT_REQUIRED: (error) => ({ title: "Pro feature", message: error.message, action: "upgrade" }), // pack:stripe
  FORBIDDEN: (error) => ({ title: "Not allowed", message: error.message, action: "none" }),
  NOT_FOUND: () => ({
    title: "Not found",
    message: "This item does not exist or you do not have access to it.",
    action: "none",
  }),
  RATE_LIMITED: rateLimited,
  // A day's budget, the user's own or everyone's, or a provider's quota: retrying soon cannot help.
  BUDGET_EXCEEDED: (error) => ({
    title: "Limit reached",
    // The API's text ends in its generic "Try again later.": the wait replaces it instead of repeating it.
    message: isWait(error.retryAfterSeconds)
      ? `${error.message.replace(/\s*Try again later\.?$/i, "")} ${tryAgainIn(error.retryAfterSeconds)}`.trim()
      : error.message,
    action: "none",
  }),
  DEPENDENCY_UNAVAILABLE: unavailable,
  NOT_CONFIGURED: unavailable,
  // A response outside the contract (a proxy's or the hosting platform's page): its text is never shown. A 429 is
  // still a limit, so it says so, with the wait if the response gave one.
  HTTP_ERROR: (error) => (error.status === 429 ? rateLimited(error) : GENERIC),
  INTERNAL_ERROR: byStatus,
  METHOD_NOT_ALLOWED: byStatus,
  PAYLOAD_TOO_LARGE: byStatus,
  // The CSP report endpoint's refusal of another media type: the app never calls it.
  UNSUPPORTED_MEDIA_TYPE: byStatus,
  WEBHOOK_SIGNATURE_INVALID: byStatus,
};

const CLIENT_PRESENTERS: Record<ClientErrorCode, Presenter> = {
  AUTH_UNAVAILABLE: (error) => ({ title: "Sign-in unavailable", message: error.message, action: "retry" }),
  NETWORK_ERROR: unavailable,
  TIMEOUT: unavailable,
  // A code from a newer API (a deploy in progress): its status says what to show.
  UNRECOGNIZED_CODE: byStatus,
};

const PRESENTERS = new Map<string, Presenter>(Object.entries({ ...API_PRESENTERS, ...CLIENT_PRESENTERS }));
const WIRE_CODES: ReadonlySet<string> = new Set(Object.keys(API_PRESENTERS));

/** Every code an ApiError can carry. */
export const API_ERROR_CODES = [...PRESENTERS.keys()] as readonly ApiErrorCode[];

function isErrorCode(code: string): code is ErrorCode {
  return WIRE_CODES.has(code);
}

/** One mapping from API errors to user-facing copy, used by every screen (FE-10). */
export function presentError(error: unknown): ErrorPresentation {
  if (!(error instanceof ApiError)) return GENERIC;
  // A code that got past the types (a cast) is still presented by its status.
  return (PRESENTERS.get(error.code) ?? byStatus)(error);
}

export type FormErrors<F extends string> = { fields: Partial<Record<F, string>>; form: string | null };

/** Several messages as one: each ends like a sentence, and a message said twice is said once. */
function joinMessages(messages: readonly string[]): string {
  const unique = [...new Set(messages)];
  return (unique.length > 1 ? unique.map((m) => (/[.!?]$/.test(m) ? m : `${m}.`)) : unique).join(" ");
}

/**
 * Splits a rejected submission into what belongs next to each of the form's `fields` and what belongs to the
 * form. A body issue for a field of the form goes to that field (the first one for it); every other issue,
 * for a field the form does not have or from outside the body, goes to `form`, and so does the error's own
 * message when it lists no issue at all (a 409, a network failure, or anything that is not an ApiError).
 * `form` is null when every issue found its field.
 */
export function formErrors<F extends string>(error: unknown, fields: readonly F[]): FormErrors<F> {
  const issues = error instanceof ApiError ? error.fieldErrors : [];
  if (issues.length === 0) return { fields: {}, form: presentError(error).message };
  const declared: ReadonlySet<string> = new Set(fields);
  const matched = new Map<string, string>();
  const rest: string[] = [];
  for (const issue of issues) {
    if (issue.location === "body" && declared.has(issue.field)) {
      if (!matched.has(issue.field)) matched.set(issue.field, issue.message);
    } else {
      rest.push(issue.message);
    }
  }
  return {
    fields: Object.fromEntries(matched) as Partial<Record<F, string>>,
    form: rest.length > 0 ? joinMessages(rest) : null,
  };
}
