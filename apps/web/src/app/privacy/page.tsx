import { pageMetadata } from "@/features/seo"; // pack:seo
import { LegalPage, type LegalSection } from "@/features/site";

export const metadata = {
  title: "Privacy policy",
  description: "What this service does with information about the people who use it.",
};
Object.assign(metadata, pageMetadata({ ...metadata, path: "/privacy" })); // pack:seo

// Yours to write, with advice for where you and your customers are. Every line in square brackets is a placeholder.
// docs/data-inventory.md lists what the app holds and where.
const SECTIONS: readonly LegalSection[] = [
  {
    heading: "Who is responsible",
    paragraphs: ["[Placeholder: who decides what happens to the information, and how to reach them.]"],
  },
  {
    heading: "What is collected",
    paragraphs: ["[Placeholder: the information you collect, from whom, and how.]"],
  },
  {
    heading: "Why it is used",
    paragraphs: ["[Placeholder: each purpose, and what allows you to use the information for it.]"],
  },
  {
    heading: "Who receives it",
    paragraphs: ["[Placeholder: every service and person that receives information, and where they are.]"],
  },
  {
    heading: "Cookies and similar storage",
    paragraphs: ["[Placeholder: what is stored in the browser, and what for.]"],
  },
  {
    heading: "How long it is kept",
    paragraphs: ["[Placeholder: how long each kind of information is kept, and what happens then.]"],
  },
  {
    heading: "Choices and rights",
    paragraphs: ["[Placeholder: what people can ask for, and how to ask.]"],
  },
  {
    heading: "Changes to this policy",
    paragraphs: ["[Placeholder: how people learn of a change, and from when it applies.]"],
  },
];

export default function PrivacyPage() {
  return <LegalPage title="Privacy policy" sections={SECTIONS} />;
}
