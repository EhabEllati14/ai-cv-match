"use client";

import type { OptimizedCV } from "@/lib/types";

const HEADINGS: Record<OptimizedCV["language"], Record<string, string>> = {
  en: { summary: "Professional Summary", skills: "Technical Skills", experience: "Professional Experience", projects: "Projects", education: "Education", certifications: "Certifications", languages: "Languages" },
  ar: { summary: "الملخص المهني", skills: "المهارات التقنية", experience: "الخبرة المهنية", projects: "المشاريع", education: "التعليم", certifications: "الشهادات", languages: "اللغات" },
  he: { summary: "תקציר מקצועי", skills: "כישורים טכניים", experience: "ניסיון מקצועי", projects: "פרויקטים", education: "השכלה", certifications: "הסמכות", languages: "שפות" },
};

/** HTML preview of the OptimizedCV in the document's own order; the PDF is the authoritative layout.
 * Only this element switches to RTL, the surrounding interface stays LTR (UI-25). Text only, never HTML (UI-22). */
export function CvPreview({ cv, highlight }: { cv: OptimizedCV; highlight?: Set<string> }) {
  const h = HEADINGS[cv.language];
  const section = (title: string) => (
    <h3 className="mt-4 border-b border-ink/70 pb-0.5 text-[11px] font-bold uppercase tracking-[0.08em]">{title}</h3>
  );
  const bullet = (text: string) => (
    <li
      key={text}
      className={highlight?.has(text) ? "-mx-1 rounded bg-indirect-soft px-1 transition-colors duration-700" : undefined}
    >
      {highlight?.has(text) ? <span className="sr-only">Changed: </span> : null}
      {text}
    </li>
  );
  const font =
    cv.language === "ar"
      ? "var(--font-cv-ar), sans-serif"
      : cv.language === "he"
        ? "var(--font-cv-he), sans-serif"
        : "Calibri, Carlito, Arial, sans-serif";
  return (
    <article
      dir={cv.direction}
      lang={cv.language}
      aria-label="CV preview"
      style={{ fontFamily: font }}
      className="rounded-sm bg-white px-6 py-7 text-start text-[12.5px] leading-[1.45] text-[#1a1a1a] shadow-[var(--shadow-paper)] ring-1 ring-line sm:px-10 sm:py-10"
    >
      <p className="text-[22px] font-bold leading-tight tracking-tight">{cv.name}</p>
      <p className="text-[#333]">{cv.headline}</p>
      <p className="text-[11.5px] text-[#333]">{cv.contact_line.join(" · ")}</p>
      {cv.summary ? (
        <>
          {section(h.summary)}
          <p>{cv.summary}</p>
        </>
      ) : null}
      {cv.skills.length ? (
        <>
          {section(h.skills)}
          {cv.skills.map((g) => (
            <p key={g.label}>
              <span className="font-semibold">{g.label}: </span>
              {g.skills.join(", ")}
            </p>
          ))}
        </>
      ) : null}
      {cv.experience.length ? (
        <>
          {section(h.experience)}
          {cv.experience.map((e) => (
            <div key={e.source_entry_id} className="mt-1">
              <p className="flex justify-between gap-2">
                <span>
                  <span className="font-semibold">{e.title}</span> — {e.employer}
                </span>
                <span className="shrink-0">{e.date_range}</span>
              </p>
              <ul className="list-disc ps-5">{e.bullets.map((b) => bullet(b.text))}</ul>
            </div>
          ))}
        </>
      ) : null}
      {cv.projects.length ? (
        <>
          {section(h.projects)}
          {cv.projects.map((p) => (
            <div key={p.source_entry_id}>
              <p className="font-semibold">{p.name}</p>
              {p.description ? <p>{p.description}</p> : null}
              <ul className="list-disc ps-5">{p.bullets.map((b) => bullet(b.text))}</ul>
            </div>
          ))}
        </>
      ) : null}
      {cv.education.length ? (
        <>
          {section(h.education)}
          {cv.education.map((e) => (
            <p key={e.source_entry_id} className="flex justify-between gap-2">
              <span>
                <span className="font-semibold">{e.degree}</span> — {e.institution}
              </span>
              <span className="shrink-0">{e.date_range}</span>
            </p>
          ))}
        </>
      ) : null}
      {cv.certifications.length ? (
        <>
          {section(h.certifications)}
          <p>{cv.certifications.join(" · ")}</p>
        </>
      ) : null}
      {cv.languages.length ? (
        <>
          {section(h.languages)}
          <p>{cv.languages.join(" · ")}</p>
        </>
      ) : null}
    </article>
  );
}

/** Bullet texts of `next` that are not in `previous` (compare view highlighting, UI-21). */
export function changedBullets(previous: OptimizedCV, next: OptimizedCV): Set<string> {
  const before = new Set([...previous.experience, ...previous.projects].flatMap((e) => e.bullets.map((b) => b.text)));
  return new Set([...next.experience, ...next.projects].flatMap((e) => e.bullets.map((b) => b.text)).filter((t) => !before.has(t)));
}
