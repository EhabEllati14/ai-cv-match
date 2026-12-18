"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

import { ErrorBanner } from "@/components/ErrorBanner";
import { ProgressStepper } from "@/components/ProgressStepper";
import { ReportView } from "@/components/Report";
import { buttonPrimary } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { JOB_URL_ERRORS, messageFor } from "@/lib/messages";
import { usePolling } from "@/lib/poll";
import type { AnalysisView } from "@/lib/types";

const finished = (a: AnalysisView) => a.status === "completed" || a.status === "failed";

export function AnalysisScreen({ workspace }: { workspace?: (analysis: AnalysisView) => React.ReactNode }) {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data, error, slowStart, elapsedMs } = usePolling(() => api.getAnalysis(id), finished, id);

  if (error) {
    const code = error instanceof ApiError ? error.code : "INTERNAL_ERROR";
    return (
      <ErrorBanner message={messageFor(code)}>
        <Link href="/" className="font-medium underline underline-offset-2">
          Start a new analysis
        </Link>
      </ErrorBanner>
    );
  }
  if (!data || data.status === "queued" || data.status === "running") {
    return <ProgressStepper stage={data?.stage ?? null} elapsedMs={elapsedMs} slowStart={slowStart} />;
  }
  if (data.status === "failed") {
    const code = data.error?.code ?? "INTERNAL_ERROR";
    return (
      <ErrorBanner message={messageFor(code, data.error?.message)}>
        {JOB_URL_ERRORS.has(code) ? (
          <button
            type="button"
            onClick={() => router.push("/?retry=paste")}
            className={buttonPrimary}
          >
            Paste the job text instead
          </button>
        ) : (
          <Link href="/" className="font-medium underline underline-offset-2">
            Try again
          </Link>
        )}
      </ErrorBanner>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      {data.result ? <ReportView report={data.result} /> : null}
      {workspace ? workspace(data) : null}
    </div>
  );
}
