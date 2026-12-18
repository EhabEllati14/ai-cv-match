"use client";

import { useSearchParams } from "next/navigation";

import { AnalyzeForm } from "@/components/AnalyzeForm";
import { Icon } from "@/components/ui";

export function HomeForm() {
  const params = useSearchParams();
  return (
    <>
      {params.get("deleted") === "1" ? (
        <p role="status" className="mb-6 flex items-center gap-2 rounded-lg bg-proven-soft px-4 py-3 text-sm text-proven">
          <Icon.Check />
          Your data was deleted: CV, job description, analyses and CV versions.
        </p>
      ) : null}
      <AnalyzeForm key={params.get("deleted") ?? "form"} pasteInstead={params.get("retry") === "paste"} />
    </>
  );
}
