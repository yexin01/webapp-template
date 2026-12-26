import path from "node:path";

import { act, render } from "@testing-library/react";
import type { ComponentType } from "react";

import { appDir, EXPECTED_PUBLIC_ROUTES, routes } from "@/lib/app-routes.testing";

/**
 * Every signed-in page puts its heading the same way: an h1 in a `.page-heading`, the first thing of a `.stack`. The
 * stylesheet gives that pair its space: the heading has no margin of its own, and the stack spaces what follows it. A
 * page that leaves either out draws its first card against the heading, or its heading lower than the other pages do.
 * jsdom cannot lay a page out, so this asks for the two classes.
 */

/** Never answers, so each page shows what it shows first: its heading, and that it is loading. */
const never = () => new Promise<never>(() => {});
vi.mock("@/lib/api/use-api", () => {
  const api = new Proxy({}, { get: () => never });
  return { useApi: () => api };
});
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, isSignedIn: true, userId: "user_1", orgId: null, getToken: never }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null, membership: null }),
  useUser: () => ({ isLoaded: true, isSignedIn: true, user: { id: "user_1" } }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  useSearchParams: () => new URLSearchParams(),
}));

/**
 * Whether a route is a signed-in page of this shape. Not one: a payment's confirmation, which is a card in the middle
 * of the page, and the reference for programs, which is a document with its own, closer spacing.
 */
function ofThisShape(pattern: string): boolean {
  if (pattern === "/billing/success") return false; // pack:stripe
  if (pattern === "/api-keys/reference") return false; // pack:api-keys
  return !pattern.includes("[") && !EXPECTED_PUBLIC_ROUTES.includes(pattern);
}

const signedIn = routes().filter(({ pattern }) => ofThisShape(pattern));

it.each(signedIn)("$pattern puts its heading as the other pages do", async ({ file }) => {
  const { default: Page } = (await import(/* @vite-ignore */ path.join(appDir, file))) as {
    default: ComponentType;
  };
  const { container } = render(<Page />);
  await act(async () => {});

  const headings = [...container.querySelectorAll("h1")];
  expect(headings).toHaveLength(1);
  const wrapper = headings[0]!.parentElement!;
  expect(wrapper).toHaveClass("page-heading");
  expect(wrapper.parentElement).toHaveClass("stack");
});
