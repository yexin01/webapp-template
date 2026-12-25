import { FeatureFlagsPanel, FlagGate } from "@/features/feature-flags";

export const metadata = { title: "Feature flags" };

export default function FeatureFlagsPage() {
  return (
    <FeatureFlagsPanel>
      <FlagGate flag="feature_flags.example">
        <p>You see this line because the flag feature_flags.example is on for you here.</p>
      </FlagGate>
    </FeatureFlagsPanel>
  );
}
