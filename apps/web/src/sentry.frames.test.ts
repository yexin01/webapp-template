// @vitest-environment node
/**
 * OBS-02: the web server's Sentry events name no home folder. The Node SDK records each stack frame's file as the
 * absolute path the server ran it from, which on a developer's machine lies in a home folder and names the person.
 * sentry.frames.ts sends it relative to the repository instead, as the API does, or keeps no more of a file outside
 * the repository than its path from node_modules on, or its name. A path that is not absolute but names a home folder
 * gets the same rewrite (decided by the owner on 2026-12-16). The paths here are fake: "/home/example".
 */
import type { Event, StackFrame } from "@sentry/nextjs";

import { framePath, repositoryRoot, withoutHomePaths } from "./sentry.frames";

const HOME = "/home/example";
const CHECKOUT = `${HOME}/webapp-template`;
const WINDOWS_CHECKOUT = "C:\\Users\\example\\webapp-template";

describe("repositoryRoot", () => {
  it.each([
    ["the web app's directory in a checkout", `${CHECKOUT}/apps/web`, CHECKOUT],
    ["the web app's directory, with a separator at its end", `${CHECKOUT}/apps/web/`, CHECKOUT],
    ["the function's copy of the web app on Vercel", "/var/task/apps/web", "/var/task"],
    [
      "the web app's directory on Windows",
      `${WINDOWS_CHECKOUT}\\apps\\web`,
      "C:/Users/example/webapp-template",
    ],
    ["a directory that is not the web app's: the directory itself", "/srv/site", "/srv/site"],
    ["a directory whose name merely ends in web", "/srv/myapps/web", "/srv/myapps/web"],
  ])("is the repository for %s", (_case, directory, root) => {
    expect(repositoryRoot(directory)).toBe(root);
  });

  it.each(["/", "/apps/web", "C:\\", "C:\\apps\\web"])(
    "is undefined for %j: the root of a file system holds every home folder",
    (directory) => {
      expect(repositoryRoot(directory)).toBeUndefined();
    },
  );

  it.each(["", "apps/web"])("is undefined for %j, which is no absolute directory", (directory) => {
    expect(repositoryRoot(directory)).toBeUndefined();
  });

  it("resolves the directory's dot segments and doubled separators first, as the API does", () => {
    expect(repositoryRoot(`${HOME}//webapp-template/apps/../apps/web/.`)).toBe(CHECKOUT);
    expect(repositoryRoot("/apps/web/../..")).toBeUndefined();
  });
});

describe("framePath", () => {
  it.each([
    [
      "a file in the repository: relative to it",
      `${CHECKOUT}/apps/web/src/app/page.tsx`,
      "apps/web/src/app/page.tsx",
    ],
    [
      "a built file named by a file URL",
      `file://${CHECKOUT}/apps/web/.next/server/chunks/ssr/page.js`,
      "apps/web/.next/server/chunks/ssr/page.js",
    ],
    [
      "a dependency in the repository",
      `${CHECKOUT}/node_modules/.pnpm/next@16.4.6/node_modules/next/dist/server/base-server.js`,
      "node_modules/.pnpm/next@16.4.6/node_modules/next/dist/server/base-server.js",
    ],
    [
      "a dependency outside the repository: from node_modules on",
      `${HOME}/.cache/pnpm/node_modules/@sentry/core/build/cjs/client.js`,
      "node_modules/@sentry/core/build/cjs/client.js",
    ],
    ["a file outside the repository: nothing", `${HOME}/scratch/helper.js`, undefined],
    [
      "a folder whose name starts with the repository's",
      `${CHECKOUT}-other/apps/web/src/page.tsx`,
      undefined,
    ],
    ["a file named node_modules, in no such folder", `${HOME}/node_modules`, undefined],
  ])("keeps no home folder of %s", (_case, path, kept) => {
    expect(framePath(path, CHECKOUT)).toBe(kept);
  });

  it("reads Windows paths and file URLs", () => {
    const root = repositoryRoot(`${WINDOWS_CHECKOUT}\\apps\\web`);
    expect(framePath(`${WINDOWS_CHECKOUT}\\apps\\web\\src\\app\\page.tsx`, root)).toBe(
      "apps/web/src/app/page.tsx",
    );
    expect(framePath("file:///C:/Users/example/webapp-template/apps/web/src/app/page.tsx", root)).toBe(
      "apps/web/src/app/page.tsx",
    );
    expect(framePath("D:\\example\\node_modules\\next\\dist\\server\\base-server.js", root)).toBe(
      "node_modules/next/dist/server/base-server.js",
    );
    expect(framePath("C:\\Users\\example\\scratch\\helper.js", root)).toBeUndefined();
  });

  it("decodes a file URL before comparing it with the repository", () => {
    const root = `${HOME}/my projects/webapp-template`;
    expect(framePath(`file://${HOME}/my%20projects/webapp-template/apps/web/src/app/page.tsx`, root)).toBe(
      "apps/web/src/app/page.tsx",
    );
  });

  it.each([
    "node:internal/process/task_queues",
    "app:///_next/server/app/page.js",
    "webpack-internal:///(rsc)/./src/app/page.tsx",
    "<anonymous>",
    "native",
    "apps/web/src/app/page.tsx",
  ])("leaves %j, which is not absolute, as it is", (path) => {
    expect(framePath(path, CHECKOUT)).toBe(path);
  });

  // A path whose leading separator was cut off, or a source path whose `..` climbs out of its project, still names
  // the home folder it lies in once read from the root of the file system: it is cut as an absolute path is.
  it.each([
    [
      "the repository, its leading separator cut off",
      `${CHECKOUT}/apps/web/src/app/page.tsx`.slice(1),
      "apps/web/src/app/page.tsx",
    ],
    [
      "a dependency in a home folder, its leading separator cut off",
      `${HOME}/.cache/pnpm/node_modules/@sentry/core/build/cjs/client.js`.slice(1),
      "node_modules/@sentry/core/build/cjs/client.js",
    ],
    [
      "a file in a home folder, its leading separator cut off",
      `${HOME}/scratch/helper.js`.slice(1),
      undefined,
    ],
    ["a home folder on macOS", "Users/example/scratch/helper.js", undefined],
    ["root's home folder", "root/scratch/helper.js", undefined],
    ["a Windows home folder without its drive", "Users\\example\\scratch\\helper.js", undefined],
    [
      "a source path whose `..` climbs into a home folder",
      "webpack://_N_E/../../home/example/scratch/helper.js",
      undefined,
    ],
  ])("cuts %s, which names a home folder, as it cuts an absolute path", (_case, path, kept) => {
    expect(framePath(path, CHECKOUT)).toBe(kept);
  });

  it.each(["home/page.tsx", "src/home/example/page.tsx", "webpack://_N_E/./src/app/home/page.tsx"])(
    "leaves %j, which names no home folder, as it is",
    (path) => {
      expect(framePath(path, CHECKOUT)).toBe(path);
    },
  );

  it("without a repository, keeps a file's path from node_modules on, and otherwise nothing", () => {
    expect(framePath(`${CHECKOUT}/apps/web/src/app/page.tsx`, undefined)).toBeUndefined();
    expect(framePath(`${CHECKOUT}/node_modules/next/dist/server/base-server.js`, undefined)).toBe(
      "node_modules/next/dist/server/base-server.js",
    );
  });

  // Node resolves a module's path before V8 names its frames, but a script compiled under a name of its own (node:vm)
  // keeps the name as given. Cut as text, a `..` would carry the folders it climbs back into past the cut.
  it.each([
    ["a `..` out of the repository", `${CHECKOUT}/apps/web/../../../secret/helper.js`, undefined],
    [
      "a `..` out of a node_modules folder, back into the home folder",
      `${HOME}/other/node_modules/x/../../../example/helper.js`,
      undefined,
    ],
    [
      "a file URL whose `..` is percent-encoded",
      `file://${CHECKOUT}/apps/web/%2e%2e/%2e%2e/%2e%2e/secret/helper.js`,
      undefined,
    ],
    [
      "a `..` within the repository",
      `${CHECKOUT}/apps/../apps/web/src/app/page.tsx`,
      "apps/web/src/app/page.tsx",
    ],
    [
      "`.` segments and doubled separators",
      `${HOME}//webapp-template/./apps/web//src/app/page.tsx`,
      "apps/web/src/app/page.tsx",
    ],
    [
      "a `..` above the root of the file system",
      `/../..${CHECKOUT}/apps/web/src/app/page.tsx`,
      "apps/web/src/app/page.tsx",
    ],
    [
      "a `..` within a package folder",
      `${HOME}/.cache/pnpm/node_modules/next/../@sentry/core/build/cjs/client.js`,
      "node_modules/@sentry/core/build/cjs/client.js",
    ],
  ])("resolves %s before it cuts the path", (_case, path, kept) => {
    expect(framePath(path, CHECKOUT)).toBe(kept);
  });

  it("resolves the dot segments of Windows paths, up to the drive", () => {
    const root = repositoryRoot(`${WINDOWS_CHECKOUT}\\apps\\web`);
    expect(framePath(`${WINDOWS_CHECKOUT}\\apps\\web\\..\\..\\..\\secret\\helper.js`, root)).toBeUndefined();
    expect(framePath("C:\\..\\Users\\example\\webapp-template\\apps\\web\\src\\app\\page.tsx", root)).toBe(
      "apps/web/src/app/page.tsx",
    );
  });
});

/** An event with a stack trace in each place the SDK puts one: chained exceptions and a thread. */
function event(): Event {
  return {
    exception: {
      values: [
        {
          type: "TypeError",
          value: "the cause",
          stacktrace: {
            frames: [{ filename: `${HOME}/scratch/helper.js`, function: "helper", lineno: 3, in_app: true }],
          },
        },
        {
          type: "Error",
          value: "Render failed",
          stacktrace: {
            frames: [
              { filename: "node:internal/process/task_queues", function: "processTicksAndRejections" },
              {
                filename: `${CHECKOUT}/apps/web/src/app/page.tsx`,
                abs_path: `${CHECKOUT}/apps/web/src/app/page.tsx`,
                module: "page",
                function: "Page",
                lineno: 10,
                colno: 5,
                context_line: "  throw new Error('Render failed');",
                in_app: true,
              },
              { abs_path: `${HOME}/scratch/page.tsx`, function: "noFilename" },
              { function: "noPath" },
            ],
          },
        },
        { type: "Error", value: "no stack trace" },
      ],
    },
    threads: {
      values: [
        {
          id: 1,
          stacktrace: {
            frames: [{ filename: `file://${HOME}/.cache/pnpm/node_modules/next/dist/server/app-render.js` }],
          },
        },
      ],
    },
  };
}

const framesOf = (processed: Event): StackFrame[] => [
  ...(processed.exception?.values ?? []).flatMap((value) => value.stacktrace?.frames ?? []),
  ...(processed.threads?.values ?? []).flatMap((thread) => thread.stacktrace?.frames ?? []),
];

describe("withoutHomePaths", () => {
  it("rewrites every frame's paths, and nothing else", () => {
    const original = event();
    const processed = withoutHomePaths(CHECKOUT)(original);
    expect(processed).toBe(original);
    expect(framesOf(processed)).toEqual([
      { filename: "helper.js", function: "helper", lineno: 3, in_app: true },
      { filename: "node:internal/process/task_queues", function: "processTicksAndRejections" },
      {
        filename: "apps/web/src/app/page.tsx",
        abs_path: "apps/web/src/app/page.tsx",
        module: "page",
        function: "Page",
        lineno: 10,
        colno: 5,
        context_line: "  throw new Error('Render failed');",
        in_app: true,
      },
      { function: "noFilename" },
      { function: "noPath" },
      { filename: "node_modules/next/dist/server/app-render.js" },
    ]);
    expect(processed.exception?.values?.[2]).toEqual({ type: "Error", value: "no stack trace" });
    expect(JSON.stringify(processed)).not.toContain(HOME.slice(1));
  });

  it("rewrites a frame once: a second pass changes nothing", () => {
    const once = withoutHomePaths(CHECKOUT)(event());
    const twice = withoutHomePaths(CHECKOUT)(structuredClone(once));
    expect(twice).toEqual(once);
  });

  it("without a repository, keeps no more of a file than its path from node_modules on, or its name", () => {
    const processed = withoutHomePaths(undefined)(event());
    expect(framesOf(processed).map((frame) => [frame.filename, frame.abs_path])).toEqual([
      ["helper.js", undefined],
      ["node:internal/process/task_queues", undefined],
      ["page.tsx", undefined],
      [undefined, undefined],
      [undefined, undefined],
      ["node_modules/next/dist/server/app-render.js", undefined],
    ]);
    expect(JSON.stringify(processed)).not.toContain(HOME.slice(1));
  });

  it("keeps no folder a `..` climbs back into: only the file's name", () => {
    const path = `${HOME}/other/node_modules/x/../../../example/helper.js`;
    const processed = withoutHomePaths(CHECKOUT)({
      exception: {
        values: [{ type: "Error", stacktrace: { frames: [{ filename: path, abs_path: path }] } }],
      },
    });
    expect(framesOf(processed)).toEqual([{ filename: "helper.js" }]);
  });

  it("rewrites a path that names a home folder without being absolute, as it rewrites an absolute one", () => {
    const frames = [
      `${CHECKOUT}/apps/web/src/app/page.tsx`.slice(1),
      "Users/example/scratch/helper.js",
      "webpack://_N_E/../../home/example/.cache/pnpm/node_modules/next/dist/server/app-render.js",
    ].map((path) => ({ filename: path, abs_path: path }));
    const processed = withoutHomePaths(CHECKOUT)({
      exception: { values: [{ type: "Error", stacktrace: { frames } }] },
    });
    expect(framesOf(processed)).toEqual([
      { filename: "apps/web/src/app/page.tsx", abs_path: "apps/web/src/app/page.tsx" },
      { filename: "helper.js" },
      {
        filename: "node_modules/next/dist/server/app-render.js",
        abs_path: "node_modules/next/dist/server/app-render.js",
      },
    ]);
    expect(JSON.stringify(processed)).not.toMatch(/home\/example|Users\/example/);
    expect(withoutHomePaths(CHECKOUT)(structuredClone(processed))).toEqual(processed);
  });

  it("passes an event without a stack trace through", () => {
    const transaction: Event = { type: "transaction", transaction: "GET /dashboard" };
    expect(withoutHomePaths(CHECKOUT)(transaction)).toEqual({
      type: "transaction",
      transaction: "GET /dashboard",
    });
  });
});
