/**
 * An export's answer: a CSV file rather than JSON, its name in `Content-Disposition` and where the next file starts in
 * `Link` (CSV-03).
 */
import { ApiError } from "./errors";

export type RowFile = { content: Blob; name: string; nextCursor: string | null };

const CSV = /^text\/csv\s*(;|$)/i;

/**
 * Reads an export's body whole, under the request's deadline, as the client reads JSON: a success that is no CSV file
 * (a proxy's page, say) is an error, never saved. A failure keeps its problem body for the caller's error.
 */
export async function csvBody(response: Response): Promise<Response> {
  if (response.ok && !CSV.test(response.headers.get("content-type") ?? "")) {
    throw ApiError.unexpectedResponse(response.status);
  }
  // As bytes: a Blob of one realm (a test's DOM, say) is not one the Response constructor of another reads.
  const body = await response.arrayBuffer();
  const { status, statusText, headers } = response;
  return new Response(body, { status, statusText, headers });
}

/** The file of an export: its content, the name the API gave it, and the cursor of the next one. */
export function rowFile(content: Blob, headers: Headers, kind: string): RowFile {
  const named = /filename="([^"/\\]+)"/.exec(headers.get("content-disposition") ?? "")?.[1];
  const next = /<([^<>]*)>\s*;\s*rel="next"/.exec(headers.get("link") ?? "")?.[1];
  const nextCursor = next === undefined ? null : new URLSearchParams(next.split("?")[1] ?? "").get("cursor");
  return { content, name: named ?? `${kind}.csv`, nextCursor };
}
