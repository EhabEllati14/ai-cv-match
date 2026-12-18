import Link from "next/link";
import { Suspense } from "react";

import { Card } from "@/components/ui";

import { HomeForm } from "./HomeForm";

const RESULTS = [
  ["Match score", "A score out of 100 with a verdict, broken down by category."],
  ["Evidence for each requirement", "Demonstrated, indirect or missing, with the exact line from your CV."],
  ["Gaps to fix first", "Missing requirements ranked by how much they matter to this job."],
  ["Optimized CV", "Up to three versions in PDF and Word, checked for ATS readiness."],
] as const;

export default function Home() {
  return (
    <main className="mx-auto grid w-full max-w-6xl gap-6 px-4 py-6 sm:px-6 sm:py-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <Card className="overflow-hidden">
        <div className="border-b border-line px-5 py-5 sm:px-6">
          <h1 className="text-xl font-semibold tracking-tight">Check your CV against a job</h1>
          <p className="mt-1 text-sm text-ink-3">
            Upload your CV and add the job description. The analysis usually takes less than a minute.
          </p>
        </div>
        <div className="px-5 py-6 sm:px-6">
          <Suspense>
            <HomeForm />
          </Suspense>
        </div>
      </Card>

      <aside className="flex flex-col gap-4" aria-label="About the analysis">
        <Card className="p-5">
          <h2 className="text-base font-semibold">What you get</h2>
          <dl className="mt-3 flex flex-col gap-3 text-sm">
            {RESULTS.map(([term, text]) => (
              <div key={term}>
                <dt className="font-medium">{term}</dt>
                <dd className="mt-0.5 text-ink-3">{text}</dd>
              </div>
            ))}
          </dl>
        </Card>
        <Card className="p-5 text-sm">
          <h2 className="text-base font-semibold">Your facts stay true</h2>
          <p className="mt-2 text-ink-3">
            Employers, job titles, dates and numbers are checked against your original CV before any version is shown.
            Nothing is added that you did not write.
          </p>
        </Card>
        <Card className="p-5 text-sm">
          <h2 className="text-base font-semibold">Privacy</h2>
          <p className="mt-2 text-ink-3">
            Files are kept for 24 hours and then deleted. You can delete everything earlier from the top bar.
          </p>
          <Link href="/privacy" className="mt-2 inline-block font-semibold text-accent hover:underline">
            Read the privacy notice
          </Link>
        </Card>
      </aside>
    </main>
  );
}
