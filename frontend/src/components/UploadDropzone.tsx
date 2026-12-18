"use client";

import { useId, useRef, useState } from "react";

import { Icon } from "@/components/ui";
import { fileError, formatBytes } from "@/lib/validation";

interface Props {
  file: File | null;
  onChange: (file: File | null) => void;
}

export function UploadDropzone({ file, onChange }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const hintId = useId();
  const errorId = useId();

  function accept(next: File | undefined) {
    if (!next) return;
    const problem = fileError(next);
    setError(problem);
    onChange(problem ? null : next);
  }

  return (
    <div>
      <div
        role="button"
        tabIndex={0}
        aria-label="Upload your CV (PDF or DOCX, up to 5 MB)"
        aria-describedby={error ? `${hintId} ${errorId}` : hintId}
        onClick={() => input.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            input.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          accept(e.dataTransfer.files[0]);
        }}
        className={`flex min-h-36 cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed p-6 text-center transition-colors outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 ${
          over ? "border-accent bg-accent-soft" : "border-line-2 hover:border-accent hover:bg-accent-soft/40"
        }`}
      >
        <span aria-hidden="true" className="text-ink-3">
          <Icon.Upload className="h-6 w-6" />
        </span>
        <span className="flex flex-col gap-0.5">
          <span>
            Drag your CV here or <span className="font-semibold text-accent">choose a file</span>
          </span>
          <span id={hintId} className="text-sm text-ink-3">
            PDF or DOCX, up to 5 MB
          </span>
        </span>
      </div>
      <input
        ref={input}
        type="file"
        accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        data-testid="file-input"
        onChange={(e) => {
          accept(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      {file ? (
        <div className="mt-3 flex items-center justify-between gap-3 rounded-lg border border-line bg-card px-4 py-3 text-sm [animation:var(--animate-fade)]">
          <span className="flex min-w-0 items-center gap-3">
            <span aria-hidden="true" className="grid h-9 w-9 shrink-0 place-items-center rounded bg-accent-soft text-accent">
              <Icon.File className="h-4.5 w-4.5" />
            </span>
            <span className="min-w-0">
              <span className="block truncate font-semibold">{file.name}</span>
              <span className="text-ink-3">{formatBytes(file.size)}</span>
            </span>
          </span>
          <button
            type="button"
            onClick={() => {
              onChange(null);
              setError(null);
            }}
            className="shrink-0 rounded-full px-3 py-1.5 font-semibold text-ink-2 transition-colors hover:bg-paper hover:text-ink outline-none focus-visible:ring-2 focus-visible:ring-accent"
          >
            Remove
          </button>
        </div>
      ) : null}
      {error ? (
        <p id={errorId} role="alert" className="mt-2 flex items-center gap-1.5 text-sm text-missing">
          <Icon.Alert />
          {error}
        </p>
      ) : null}
    </div>
  );
}
