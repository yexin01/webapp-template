/** Sample data, made through the app's own API by the made-up people. */
import { randomUUID } from "node:crypto";

import { jonas, maya, organization, priya } from "./people.mjs";

const PROJECTS = [
  [priya, "Spring pricing study"],
  [jonas, "Mobile app"],
  [maya, "Customer portal"],
  [maya, "Website relaunch"],
];

const DOCUMENTS = [
  [
    priya,
    "Security overview",
    `# How we keep data safe

Customer data is stored in Frankfurt, on encrypted disks. Backups are made every night and kept for 30 days. A restore is rehearsed every quarter.

Staff reach customer data only with a ticket that names the reason, and each access is written to the audit log. Passwords are never stored: sign-in is handled by our identity provider.

Report a vulnerability to the address on our security page. We answer within two business days.`,
  ],
  [
    jonas,
    "Support handbook",
    `# How we answer customers

## Response times

We answer a message on the Pro plan within four business hours, and one on the Free plan within one business day. An outage is answered at once, day and night, with an update every 30 minutes until it ends.

## Tone

Say what happened, what we did and what comes next. Never blame another team. Offer a call when a thread has gone back and forth three times.

## Escalation

Give a case to the on-call engineer when data looks wrong or a customer cannot sign in. Give it to finance when a charge is disputed.`,
  ],
  [
    maya,
    "Refund policy",
    `# When we pay money back

## Monthly plans

A customer can ask for a refund within 14 days of a monthly payment. We refund that payment in full, and the plan ends at once.

## Annual plans

A customer can ask for a refund within 30 days of an annual payment. We refund it in full. After 30 days we do not pay money back: the unused months become credit on the customer's account, which stays valid for 12 months.

## How the money goes back

Refunds go to the card that paid and arrive within five to ten business days. A support lead approves every refund above 500 euros.`,
  ],
];

/** Done after everything else, for the audit log: what an administrator does, and what a member may not. */
async function administer(api) {
  await api.get(priya)("POST", "/webhook-endpoints", { url: "https://example.com/webhooks", events: ["project.created", "file.ready"] });
  await api.get(maya)("POST", "/api-keys", { name: "Nightly report", permissions: ["project:read"], expires_in_days: 90 });
  const { id } = await api.get(jonas)("POST", "/projects", { name: "Old landing page" });
  await api.get(jonas)("DELETE", `/projects/${id}`, undefined, 403);
  await api.get(maya)("DELETE", `/projects/${id}`);
}

const FILES = [
  [jonas, "release-notes.md", "text/markdown", "# Release notes\n\n- The customer portal opens in January.\n- Invoices can be downloaded as a file.\n"],
  [maya, "customers.csv", "text/csv", "name,plan,since\nHarbor Coffee,pro,2026-03-02\nNorthwind Books,free,2026-07-19\nFjord Cycles,pro,2026-09-08\n"],
];

/** Calls the API as `person`, in the organization. `refused`: the status a call must be refused with. */
export function caller({ origin, token }, person) {
  return async (method, path, body, refused) => {
    const response = await fetch(`${origin}/api/v1/orgs/${organization}${path}`, {
      method,
      headers: {
        authorization: `Bearer ${token(person, organization)}`,
        ...(body && { "content-type": "application/json" }),
        ...(method !== "GET" && { "idempotency-key": randomUUID() }),
      },
      body: body && JSON.stringify(body),
    });
    const text = await response.text();
    if (refused ? response.status !== refused : !response.ok) throw new Error(`${method} ${path}: ${response.status} ${text.slice(0, 300)}`);
    return text ? JSON.parse(text) : undefined;
  };
}

/** Asks until `done(answer)` holds, for two minutes. */
async function until(ask, done, what) {
  for (let tries = 0; tries < 240; tries++) {
    const answer = await ask();
    if (done(answer)) return answer;
    await new Promise((next) => setTimeout(next, 500));
  }
  throw new Error(`${what}: not done within two minutes`);
}

export async function seed(demo) {
  const as = new Map([maya, jonas, priya].map((person) => [person, caller(demo, person)]));
  for (const [person, name] of PROJECTS) await as.get(person)("POST", "/projects", { name });
  for (const [person, title, text] of DOCUMENTS) await as.get(person)("POST", "/rag/documents", { title, text });
  for (const [person, name, media_type, text] of FILES) {
    const { file, upload } = await as.get(person)("POST", "/files", { name, media_type, size_bytes: Buffer.byteLength(text) });
    const sent = await fetch(upload.url, { method: upload.method, headers: upload.headers, body: text });
    if (!sent.ok) throw new Error(`upload of ${name}: ${sent.status}`);
    await as.get(person)("POST", `/files/${file.id}/complete`);
  }
  await until(
    () => as.get(maya)("GET", "/rag/documents"),
    ({ items }) => {
      const failed = items.find(({ status }) => status === "failed");
      if (failed) throw new Error(`${failed.title} was not indexed`);
      return items.every(({ status }) => status === "ready");
    },
    "indexing the documents",
  );
  await administer(as);
}
