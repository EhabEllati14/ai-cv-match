import type { Metadata } from "next";

import { CONSENT_TEXT, MAX_SESSION_HOURS, RETENTION_HOURS } from "@/lib/privacy";

export const metadata: Metadata = { title: "Privacy notice · AI CV Match & Optimize" };

/** Privacy notice (FR-7, spec 07 §6). Every statement here matches what the system does (PRV-04). */
export default function PrivacyPage() {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-10 leading-relaxed">
      <h1 className="text-3xl font-semibold">Privacy notice</h1>
      <section aria-labelledby="consent">
        <h2 id="consent" className="text-xl font-semibold">What you agree to</h2>
        <p>{CONSENT_TEXT}</p>
      </section>
      <section aria-labelledby="provider">
        <h2 id="provider" className="text-xl font-semibold">AI provider</h2>
        <p>
          The text of your CV and the job description is sent to Google&apos;s Gemini API to structure it, match it
          and write the optimized CV. On the free tier, Google may use this data to improve its products. For real
          recruiting use, the service must move to a paid tier with different data-use terms and a data processing
          agreement.
        </p>
      </section>
      <section aria-labelledby="data">
        <h2 id="data" className="text-xl font-semibold">What we store</h2>
        <ul className="list-disc pl-5">
          <li>Only what you give us: your CV file and its text, the job description (or the page your link points to), the analysis and up to three CV versions.</li>
          <li>No account: an anonymous session cookie connects you to your data.</li>
          <li>Logs contain request ids, routes, status codes, timings and error codes. They never contain CV text, job text, names, email addresses, file names or AI prompts and answers.</li>
        </ul>
      </section>
      <section aria-labelledby="retention">
        <h2 id="retention" className="text-xl font-semibold">How long we keep it</h2>
        <p>
          Everything is deleted automatically {RETENTION_HOURS} hours after your last activity (and never later than{" "}
          {MAX_SESSION_HOURS} hours after your first visit) by an hourly cleanup job.
          Press <strong>Delete my data</strong> (top of every page) to delete it immediately: files first, then saved
          processing state, then the database records, including the search index built from your CV.
        </p>
      </section>
      <section aria-labelledby="rights">
        <h2 id="rights" className="text-xl font-semibold">Your rights</h2>
        <p>
          The legal basis is your consent. You can withdraw it at any time by deleting your data. We do not use your
          data for profiling or any purpose other than this analysis. The analysis and CV versions never mention or use
          age, gender, family status, religion, ethnicity, nationality, health or photos.
        </p>
      </section>
    </main>
  );
}
