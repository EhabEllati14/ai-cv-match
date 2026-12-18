import type { Metadata } from "next";
import { Noto_Sans_Arabic, Noto_Sans_Hebrew } from "next/font/google";
import Link from "next/link";

import { DeleteMyData } from "@/components/DeleteMyData";
import "./globals.css";

// The interface uses the platform's system font. The CV preview uses the same script fonts as the PDF;
// they are loaded only when an RTL CV is shown.
const arabic = Noto_Sans_Arabic({ subsets: ["arabic"], variable: "--font-cv-ar", preload: false });
const hebrew = Noto_Sans_Hebrew({ subsets: ["hebrew"], variable: "--font-cv-he", preload: false });

export const metadata: Metadata = {
  title: "CV Match — evidence-based CV analysis",
  description: "See how your CV reads against a job, with evidence for every requirement, then get ATS-ready versions that keep every fact true.",
};

const navLink =
  "rounded px-1 py-1 text-ink-2 transition-colors hover:text-ink outline-none focus-visible:ring-2 focus-visible:ring-accent";

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // The interface is English and LTR; only the CV preview switches to RTL (UI-25).
    <html lang="en" dir="ltr" className={`h-full ${arabic.variable} ${hebrew.variable}`}>
      <body className="flex min-h-full flex-col bg-paper text-ink">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-ink focus:px-4 focus:py-2 focus:text-white"
        >
          Skip to content
        </a>
        <header className="sticky top-0 z-40 border-b border-line bg-card">
          <nav aria-label="Site" className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 text-sm sm:px-6">
            <Link href="/" className="flex items-center gap-2 rounded outline-none focus-visible:ring-2 focus-visible:ring-accent">
              <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded bg-accent text-[13px] font-bold tracking-tight text-white">
                CV
              </span>
              <span className="text-[17px] font-semibold tracking-tight">CV Match</span>
            </Link>
            <div className="flex items-center gap-4 sm:gap-6">
              <Link href="/" className={`hidden sm:inline ${navLink}`}>
                New analysis
              </Link>
              <Link href="/privacy" className={navLink}>
                Privacy
              </Link>
              <DeleteMyData />
            </div>
          </nav>
        </header>
        <div id="main" className="flex flex-1 flex-col">
          {children}
        </div>
        <footer className="border-t border-line bg-card">
          <div className="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-5 text-xs text-ink-3 sm:flex-row sm:items-center sm:justify-between sm:px-6">
            <p>CV Match · Evidence-based CV analysis</p>
            <p>
              Your files are deleted automatically after 24 hours.{" "}
              <Link href="/privacy" className="underline-offset-2 hover:underline">
                Privacy notice
              </Link>
            </p>
          </div>
        </footer>
      </body>
    </html>
  );
}
