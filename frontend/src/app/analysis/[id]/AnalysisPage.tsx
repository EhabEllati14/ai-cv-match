"use client";

import { AnalysisScreen } from "@/components/AnalysisScreen";
import { Workspace } from "@/components/Workspace";

export function AnalysisPage() {
  return <AnalysisScreen workspace={(analysis) => <Workspace analysis={analysis} />} />;
}
