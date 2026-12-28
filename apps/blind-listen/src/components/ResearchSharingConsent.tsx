import { RESEARCH_CONSENT_VERSION } from "@/lib/contracts";

export function ResearchSharingConsent({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex items-start gap-3.5 cursor-pointer">
      <input
        type="checkbox"
        name="research_sharing_consent"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-1 h-4 w-4 shrink-0 rounded accent-[var(--lab-accent)]"
      />
      <span className="text-xs sm:text-sm text-lab-ink-secondary leading-relaxed">
        <strong className="text-lab-ink font-medium">Share for research (optional)</strong>{" "}
        I agree that The Algophony Test may share my responses, notes, playback
        timing, listener background and device details under a coded listener ID
        for research. I can participate without sharing. Please leave identifying
        details out of notes. (Consent v{RESEARCH_CONSENT_VERSION})
      </span>
    </label>
  );
}
