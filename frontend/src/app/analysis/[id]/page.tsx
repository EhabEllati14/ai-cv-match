import { Suspense } from "react";

import { AnalysisPage } from "./AnalysisPage";

export default function Page() {
  return (
    <main className="mx-auto flex w-full max-w-6xl flex-col gap-4 px-4 py-6 sm:px-6 sm:py-8">
      <h1 className="text-xl font-semibold tracking-tight">Your match analysis</h1>
      <Suspense>
        <AnalysisPage />
      </Suspense>
    </main>
  );
}
