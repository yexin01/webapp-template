import { UsagePanel } from "@/features/llm";
import { TextToolsPanel } from "@/features/nlp";

export const metadata = { title: "Text tools" };

export default function TextToolsPage() {
  return <TextToolsPanel Usage={UsagePanel} />;
}
