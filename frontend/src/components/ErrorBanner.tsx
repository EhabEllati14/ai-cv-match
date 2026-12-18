"use client";

import { Icon } from "@/components/ui";

export function ErrorBanner({ message, children }: { message: string; children?: React.ReactNode }) {
  return (
    <div role="alert" className="flex gap-3 rounded-lg border border-missing/25 bg-missing-soft p-4 text-sm text-missing">
      <Icon.Alert className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="flex flex-col gap-3">
        <p className="leading-relaxed">{message}</p>
        {children ? <div>{children}</div> : null}
      </div>
    </div>
  );
}
