// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/**
 * ARCH-03: the UI renders the API's decisions and never re-derives them. A role or permission read from
 * Clerk in the browser copies a server rule, and can disagree with it: Clerk's role is live, the API's is
 * a mirror that may be minutes old. Show an action from what the API returned, such as a list's `can`.
 */
// A membership as Clerk gives it, one of a user's list too, then `.role`, `!.role` or `["role"]`; or a
// destructuring of one. The scan reads one line at a time.
const membershipField = (field: string) =>
  new RegExp(
    String.raw`[Mm]emberships?(?:\[[^\]]*\])?[?!]?(?:\??\.|\[["'])${field}\b` +
      String.raw`|\{[^}]*\b${field}\b[^}]*\}\s*=[^;]*[Mm]emberships?\b`,
  );

const READS_A_ROLE: [string, RegExp][] = [
  ["a Clerk role name", /["'`]org:[a-z_]+(?::[a-z_]+)*["'`]/],
  ["the membership's role", membershipField("role")],
  ["the membership's permissions", membershipField("permissions")],
  ["the session token's claims", /\b(?:sessionClaims|org_role|org_permissions)\b/],
  ["orgRole or orgPermissions", /\b(?:orgRole|orgPermissions)\b/],
  ["a has({ role }) or has({ permission }) check", /\bhas(?:\?\.)?\(\s*\{\s*(?:role|permission)\b/],
  ["<Protect>, or <Show> gated by a role or permission", /<Protect\b|when=\{\{\s*(?:role|permission)\b/],
];

const srcDir = import.meta.dirname;

function sources(dir = srcDir): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) return sources(file);
    return /\.tsx?$/.test(entry.name) && !/\.(?:test|d)\.tsx?$/.test(entry.name) ? [file] : [];
  });
}

describe("the UI never reads a role (ARCH-03)", () => {
  it("scans the application's sources", () => {
    const files = sources().map((file) => path.relative(srcDir, file));
    expect(files).toEqual(
      expect.arrayContaining(["features/projects/projects-panel.tsx", "features/workspace/workspace.tsx"]),
    );
  });

  it("finds no role, permission, or membership read from Clerk in any source", () => {
    const found = sources().flatMap((file) =>
      readFileSync(file, "utf8")
        .split("\n")
        .flatMap((line, index) =>
          READS_A_ROLE.filter(([, pattern]) => pattern.test(line)).map(
            ([what]) => `${path.relative(srcDir, file)}:${index + 1} reads ${what}`,
          ),
        ),
    );
    expect(
      found,
      "Show an action from what the API returned, for example the list's `can`, not from a role.",
    ).toEqual([]);
  });

  it.each([
    ['membership?.role === "org:admin"', ["a Clerk role name", "the membership's role"]],
    ["const { orgRole } = useAuth();", ["orgRole or orgPermissions"]],
    [
      'if (has({ role: "org:admin" })) {}',
      ["a Clerk role name", "a has({ role }) or has({ permission }) check"],
    ],
    [
      "has({ permission: 'org:sys_memberships:manage' })",
      ["a Clerk role name", "a has({ role }) or has({ permission }) check"],
    ],
    [
      '<Protect role="org:admin">',
      ["a Clerk role name", "<Protect>, or <Show> gated by a role or permission"],
    ],
    [
      "<Show when={{ role: 'org:admin' }}>",
      ["a Clerk role name", "<Protect>, or <Show> gated by a role or permission"],
    ],
    ["const admin = membership!.role;", ["the membership's role"]],
    ['const role = membership["role"];', ["the membership's role"]],
    ["user?.organizationMemberships[0]?.role", ["the membership's role"]],
    ["const { role } = useOrganization().membership ?? {};", ["the membership's role"]],
    ["membership?.permissions.includes(name)", ["the membership's permissions"]],
    ["const { permissions = [] } = membership ?? {};", ["the membership's permissions"]],
    ["const claims = useAuth().sessionClaims;", ["the session token's claims"]],
    ["if (claims.org_role) {}", ["the session token's claims"]],
    ["has?.({ permission: name })", ["a has({ role }) or has({ permission }) check"]],
  ])("recognizes %s", (code, expected) => {
    expect(READS_A_ROLE.filter(([, pattern]) => pattern.test(code)).map(([what]) => what)).toEqual(expected);
  });

  it("lets the sign-in switches and organization ids through", () => {
    for (const code of [
      '<Show when="signed-in">{children}</Show>',
      "const { organization } = useOrganization();",
      "const orgId = organization?.id ?? null;",
      "const { organization, membership } = useOrganization();",
      "Clerk memberships), so none survive an account switch.",
      "const { data } = useOrganization({ memberships: true });",
    ]) {
      expect(READS_A_ROLE.filter(([, pattern]) => pattern.test(code))).toEqual([]);
    }
  });
});
