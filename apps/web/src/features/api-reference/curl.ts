/**
 * An operation's `curl` example (KEY-11): the address, the key, and the values of the path and of the parameters the
 * operation requires are shell variables. A key only reads, so the request is a `GET` with no body (KEY-02).
 */
const variable = (name: string) => `$${name.toUpperCase().replace(/[^A-Z0-9_]/g, "_")}`;
/** Inside double quotes a shell still reads these. */
const quoted = (text: string) => text.replace(/["\\$`]/g, "\\$&");

export type Call = {
  path: string;
  /** The parameters the operation cannot do without. */
  query: string[];
  headers: string[];
  cookies: string[];
  /** Whether it answers with a stream of events. */
  stream: boolean;
};

export function curlExample({ path, query, headers, cookies, stream }: Call): string {
  const route = path
    .split(/(\{[^}]*\})/)
    .map((part) => (part.startsWith("{") ? variable(part.slice(1, -1)) : quoted(part)))
    .join("");
  const search = query.length ? `?${query.map((name) => `${quoted(name)}=${variable(name)}`).join("&")}` : "";
  return [
    `curl ${stream ? "-N " : ""}"$APP_URL${route}${search}"`,
    '-H "Authorization: Bearer $API_KEY"',
    ...headers.map((name) => `-H "${quoted(name)}: ${variable(name)}"`),
    ...cookies.map((name) => `-b "${quoted(name)}=${variable(name)}"`),
  ].join(" \\\n  ");
}
