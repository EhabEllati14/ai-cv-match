import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import path from "node:path";

/** Builds the test documents with the backend's own fixture builders (nothing binary committed). */
export default function globalSetup(): void {
  const out = path.resolve(__dirname, ".fixtures");
  mkdirSync(out, { recursive: true });
  const script = [
    "import pathlib, sys",
    "from tests.fixtures import builders as b",
    "out = pathlib.Path(sys.argv[1])",
    "(out / 'cv_en.pdf').write_bytes(b.pdf_from_lines(b.EN_CV))",
    "(out / 'cv_en.docx').write_bytes(b.docx_from_lines(b.EN_CV))",
    "from evals.golden import PAIRS",
    "pairs = {p.id: p for p in PAIRS}",
    "(out / 'cv_ar.docx').write_bytes(b.docx_from_lines(pairs['G08-arabic'].cv_lines))",
    "(out / 'job_ar.txt').write_text(pairs['G08-arabic'].job_text, encoding='utf-8')",
    "(out / 'cv_he.docx').write_bytes(b.docx_from_lines(pairs['G09-hebrew-out'].cv_lines))",
    "(out / 'job_en.txt').write_text(pairs['G09-hebrew-out'].job_text, encoding='utf-8')",
    "png = b'\\x89PNG\\r\\n\\x1a\\n' + b'\\x00' * 2048",
    "(out / 'image_renamed.pdf').write_bytes(png)",
  ].join("\n");
  execFileSync("uv", ["run", "python", "-W", "ignore", "-c", script, out], {
    cwd: path.resolve(__dirname, "../../backend"),
    env: { ...process.env, PYTHONPATH: "." },
    stdio: "inherit",
  });
}
