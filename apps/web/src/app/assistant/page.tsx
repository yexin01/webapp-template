import { AssistantPanel } from "@/features/assistant";
import { UsagePanel } from "@/features/llm";

export const metadata = { title: "Assistant" };

export default function AssistantPage() {
  return <AssistantPanel Usage={UsagePanel} />;
}
