/** The made-up people and organizations of the demo, and their pictures. */
import { Account } from "./clerk.mjs";

const acme = { id: "org_3AcmeStudio000001", name: "Acme Studio", slug: "acme-studio", members: 3 };
const harbor = { id: "org_3HarborCoffee00002", name: "Harbor Coffee", slug: "harbor-coffee", members: 2 };

export const maya = new Account({
  id: "user_3AcmeMayaLindholm01",
  first: "Maya",
  last: "Lindholm",
  email: "maya@acme.example",
  organizations: [{ ...acme, role: "admin" }, { ...harbor, role: "member" }],
});
export const jonas = new Account({
  id: "user_3AcmeJonasBerger002",
  first: "Jonas",
  last: "Berger",
  email: "jonas@acme.example",
  organizations: [{ ...acme, role: "member" }],
});
export const priya = new Account({
  id: "user_3AcmePriyaRamanan03",
  first: "Priya",
  last: "Ramanan",
  email: "priya@acme.example",
  organizations: [{ ...acme, role: "admin" }, { ...harbor, role: "admin" }],
});
export const accounts = [maya, jonas, priya];
export const organization = acme.id;

const PORTRAITS = {
  [maya.id]: ["#3b3bd1", "ML"],
  [jonas.id]: ["#9d174d", "JB"],
  [priya.id]: ["#4d7c0f", "PR"],
  [acme.id]: ["#0f766e", "A"],
  [harbor.id]: ["#b45309", "H"],
};

/** A square with the initials, as an SVG. */
export function portraits(id) {
  const [color, letters] = PORTRAITS[id] ?? ["#5b5b66", ""];
  const size = letters.length > 1 ? 38 : 50;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96"><rect width="96" height="96" fill="${color}"/><text x="48" y="50" fill="#fff" font-family="Inter, system-ui, sans-serif" font-size="${size}" font-weight="600" text-anchor="middle" dominant-baseline="central">${letters}</text></svg>`;
}
