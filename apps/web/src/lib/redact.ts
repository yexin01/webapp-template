/**
 * Client- and server-side redaction for telemetry (OBS-02): what an error monitor's scrubbers and analytics take
 * out of what they send. Mirrors the API's patterns (app/kernel/infrastructure/redaction.py), all but the one for a
 * database URL's password: no web code holds such a URL.
 */

/**
 * Query parameters whose values are credentials, one-time tokens, or session
 * IDs: Clerk's (tickets, invitations, handshakes, development sessions),
 * session IDs, redirect targets (which can embed either), common token
 * names, and Vercel's protection-bypass secret. Error reports redact them, along with any other Clerk
 * parameter; analytics masks them in the URLs it stores.
 */
export const SENSITIVE_QUERY_PARAMETERS = [
  "__clerk_ticket",
  "__clerk_invitation_token",
  "__clerk_status",
  "__clerk_handshake",
  "__clerk_handshake_nonce",
  "__clerk_db_jwt",
  "__clerk_created_session",
  "__clerk_testing_token",
  "__clerk_modal_state",
  "__clerk_redirect_url",
  "__clerk_satellite_url",
  "redirect_url",
  "session_id",
  "token",
  "access_token",
  "id_token",
  "code",
  "key",
  "api_key",
  "secret",
  "signature",
  "ticket",
  "password",
  "x-vercel-protection-bypass",
] as const;

const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const SENSITIVE_PARAMETER_NAMES = [...SENSITIVE_QUERY_PARAMETERS.map(escapeRegExp), "__clerk[a-z_]*"].join(
  "|",
);

// Letters, digits, and combining accents of any script; the top-level domain is letters.
const EMAIL_LOCAL = "[\\p{L}\\p{N}\\p{M}._%+-]";
const EMAIL_DOMAIN = "@[\\p{L}\\p{N}\\p{M}.-]+\\.\\p{L}{2,}";
// Tried only from the start of a local-part run (linear, whole address), with any glued on: "a@b.cc+d@e.ff".
const EMAIL = new RegExp(
  `(?<!${EMAIL_LOCAL})${EMAIL_LOCAL}+${EMAIL_DOMAIN}(?:[\\p{N}\\p{M}._%+-]${EMAIL_LOCAL}*${EMAIL_DOMAIN})*`,
  "gu",
);

// Each pattern runs in linear time: no long run of characters is rescanned from every position in it.
const PATTERNS: [RegExp, string][] = [
  [/\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{6,}/g, "[REDACTED]"],
  [/\bwhsec_[A-Za-z0-9+/=]{6,}/g, "[REDACTED]"],
  [/\bsk-[A-Za-z0-9_-]{10,}/g, "[REDACTED]"], // the sk- key shape several providers use
  // A JWT ([\w-] is [A-Za-z0-9_-]): tried once per run of token characters, from its first "eyJ".
  [
    /(?<![\w-])(?=[\w-]+\.[\w-]{5,}\.[\w-]{5,})([\w-]*?)\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}/g,
    "$1[REDACTED]",
  ],
  [/\bbearer\s+[A-Za-z0-9._~+/=-]{8,}/gi, "[REDACTED]"],
  [EMAIL, "[REDACTED]"],
  [new RegExp(`([?&](?:${SENSITIVE_PARAMETER_NAMES})=)[^&\\s"']+`, "gi"), "$1[REDACTED]"],
];

/** The longest string the patterns scan, so the work per string is bounded. */
const MAX_TEXT_LENGTH = 4096;
// A token cut in half by the limit could escape its pattern, so it is dropped as well.
const TOKEN_AT_END = /(?<![\p{L}\p{N}\p{M}_.%+/=~@-])[\p{L}\p{N}\p{M}_.%+/=~@-]+$/u;

/** Redacts secret- and email-shaped text. Text past `maxLength` characters is dropped and marked. */
export function redactText(value: string, maxLength = MAX_TEXT_LENGTH): string {
  const text =
    value.length > maxLength ? `${value.slice(0, maxLength).replace(TOKEN_AT_END, "")}[truncated]` : value;
  return PATTERNS.reduce((acc, [pattern, replacement]) => acc.replace(pattern, replacement), text);
}

export function stripQuery(url: string): string {
  const end = url.search(/[?#]/);
  return end === -1 ? url : url.slice(0, end);
}

/** Limits per call, like an error monitor SDK's normalization depth and breadth, plus a total. */
const MAX_DEPTH = 5;
const MAX_BREADTH = 1000;
const MAX_NODES = 10_000;
/** What a value that cannot be read becomes. */
export const UNSERIALIZABLE = "[Unserializable]";

type Walk = { ancestors: object[]; seen: WeakSet<object>; budget: number };

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const proto: unknown = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/** Reads and redacts one child; a getter that throws becomes a marker, not an exception. */
function redactChild(read: () => unknown, depth: number, walk: Walk): unknown {
  try {
    return redactNode(read(), depth, walk);
  } catch {
    return UNSERIALIZABLE;
  }
}

function redactNode(value: unknown, depth: number, walk: Walk): unknown {
  try {
    if (typeof value === "string") return redactText(value);
    if (value === null || typeof value !== "object") return value;
    if (walk.ancestors.includes(value)) return "[Circular]";
    if (walk.seen.has(value)) return "[Repeated]";
    if (depth >= MAX_DEPTH || walk.budget <= 0) return "[Truncated]";
    walk.budget -= 1;
    walk.seen.add(value);
    if (value instanceof Error) return redactText(`${value.name}: ${value.message}`);
    if (ArrayBuffer.isView(value) || value instanceof ArrayBuffer) return "[Binary]";
    if (!Array.isArray(value) && !isPlainObject(value)) return redactText(String(value));

    walk.ancestors.push(value);
    try {
      if (Array.isArray(value)) {
        const items: unknown[] = value;
        const out = items.slice(0, MAX_BREADTH).map((_, i) => redactChild(() => items[i], depth + 1, walk));
        if (items.length > MAX_BREADTH) out.push(`[${items.length - MAX_BREADTH} more items]`);
        return out;
      }
      const keys = Object.keys(value);
      const out: Record<string, unknown> = {};
      for (const key of keys.slice(0, MAX_BREADTH)) {
        out[redactText(key)] = redactChild(() => value[key], depth + 1, walk);
      }
      if (keys.length > MAX_BREADTH) out["[more]"] = `${keys.length - MAX_BREADTH} more keys`;
      return out;
    } finally {
      walk.ancestors.pop();
    }
  } catch {
    return UNSERIALIZABLE;
  }
}

/**
 * Redacts every string, and every object key, in a JSON-like value. Errors
 * and other class instances become redacted strings. It never throws: a value
 * that cannot be read (a throwing getter or toString, an instance without
 * Object.prototype) becomes "[Unserializable]". Cycles and repeated
 * references are cut, and depth, breadth, and the number of objects visited
 * are capped, so the cost stays bounded whatever a console call holds.
 */
export function redactDeep(value: unknown): unknown {
  return redactNode(value, 0, { ancestors: [], seen: new WeakSet(), budget: MAX_NODES });
}
