import { ApiError } from "./errors";
import { csvBody, rowFile } from "./row-files";

const answer = (body: string, status: number, type: string) =>
  new Response(body, { status, headers: { "Content-Type": type } });

it.each(["text/csv; charset=utf-8", "text/csv", "TEXT/CSV;charset=utf-8"])(
  "reads a %s success whole",
  async (type) => {
    const read = await csvBody(answer("\uFEFFname\r\n", 200, type));

    expect(read.status).toBe(200);
    expect(read.headers.get("content-type")).toBe(type);
    expect([...new Uint8Array(await read.arrayBuffer())].slice(0, 3)).toEqual([0xef, 0xbb, 0xbf]);
  },
);

it.each(["text/html", "application/json", "text/csvx", ""])(
  "takes a success that is no CSV (%s) as an error, never as a file",
  async (type) => {
    await expect(csvBody(answer("<html></html>", 200, type))).rejects.toEqual(
      ApiError.unexpectedResponse(200),
    );
  },
);

it("keeps a failure's problem body for the caller's error", async () => {
  const problem = JSON.stringify({ title: "Too many requests", status: 429 });

  const read = await csvBody(answer(problem, 429, "application/problem+json"));

  expect(read.status).toBe(429);
  await expect(read.text()).resolves.toBe(problem);
});

const content = new Blob(["x"]);
const headers = (given: Record<string, string>) => new Headers(given);

it("takes the file's name and the next file's cursor from the answer's headers", () => {
  const found = rowFile(
    content,
    headers({
      "Content-Disposition": 'attachment; filename="projects-2026-06-01.csv"',
      Link: '</api/v1/exports/projects?cursor=a%2Bb%3D>; rel="next"',
    }),
    "projects",
  );

  expect(found).toEqual({ content, name: "projects-2026-06-01.csv", nextCursor: "a+b=" });
});

it("names the file for its kind where the answer names none", () => {
  expect(rowFile(content, headers({}), "projects")).toEqual({
    content,
    name: "projects.csv",
    nextCursor: null,
  });
});

it.each(['attachment; filename="../../etc/passwd"', 'attachment; filename="a\\b.csv"', "attachment"])(
  "never takes a path from the answer as the file's name: %s",
  (disposition) => {
    expect(rowFile(content, headers({ "Content-Disposition": disposition }), "projects").name).toBe(
      "projects.csv",
    );
  },
);

it.each(['</api/v1/exports/projects?cursor=abc>; rel="prev"', '</api/v1/exports/projects>; rel="next"'])(
  "has no next file for a Link that names none: %s",
  (link) => {
    expect(rowFile(content, headers({ Link: link }), "projects").nextCursor).toBeNull();
  },
);
