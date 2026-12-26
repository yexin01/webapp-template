import { pageMetadata } from "@/features/seo"; // pack:seo
import { LegalPage, type LegalSection } from "@/features/site";

export const metadata = {
  title: "Terms of service",
  description: "The terms this service is offered under.",
};
Object.assign(metadata, pageMetadata({ ...metadata, path: "/terms" })); // pack:seo

// Yours to write, with advice for where you and your customers are. Every line in square brackets is a placeholder.
const SECTIONS: readonly LegalSection[] = [
  {
    heading: "Who provides this service",
    paragraphs: ["[Placeholder: who provides the service, and how to reach them.]"],
  },
  {
    heading: "What you may do",
    paragraphs: ["[Placeholder: what people may use the service for, and what they may not.]"],
  },
  {
    heading: "Accounts and organizations",
    paragraphs: ["[Placeholder: who is responsible for an account and for what its members do.]"],
  },
  {
    heading: "Fees and payment",
    paragraphs: ["[Placeholder: what costs money, when it is charged, and how to stop.]"],
  },
  {
    heading: "Ending the agreement",
    paragraphs: ["[Placeholder: how you and the customer can end it, and what happens to their data.]"],
  },
  {
    heading: "Warranties and liability",
    paragraphs: ["[Placeholder: what you promise, what you do not, and the limits your lawyer advises.]"],
  },
  {
    heading: "Changes to these terms",
    paragraphs: ["[Placeholder: how people learn of a change, and from when it applies.]"],
  },
];

export default function TermsPage() {
  return <LegalPage title="Terms of service" sections={SECTIONS} />;
}
