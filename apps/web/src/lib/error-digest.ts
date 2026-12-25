/**
 * The server's reference for what an error boundary caught, if it has one. Anything can be thrown, so nothing is
 * assumed: a boundary that fails on what it caught hands the failure to the boundary above it.
 */
export function digestOf(thrown: unknown): string | undefined {
  if (
    typeof thrown === "object" &&
    thrown !== null &&
    "digest" in thrown &&
    typeof thrown.digest === "string"
  ) {
    return thrown.digest;
  }
  return undefined;
}
