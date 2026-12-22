import { KnowledgePanel } from "@/features/knowledge";
import { UsagePanel } from "@/features/llm";

export const metadata = { title: "Knowledge base" };

export default function KnowledgePage() {
  return <KnowledgePanel Usage={UsagePanel} />;
}
