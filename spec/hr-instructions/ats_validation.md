# ATS Validation Guidelines

Implemented in code by `services/ats/` (checks ATS-01…ATS-14 in 06 §7). Given to the rewrite prompt as context so it writes content that passes.

1. One column, top-to-bottom reading order. No tables, text boxes, columns, images, icons, charts, skill bars or graphics.
2. Nothing important in the page header or footer; contact details in the body.
3. Standard headings:
   * EN: Professional Summary, Technical Skills, Professional Experience, Projects, Education, Certifications, Languages
   * AR: الملخص المهني، المهارات التقنية، الخبرة المهنية، المشاريع، التعليم، الشهادات، اللغات
   * HE: תקציר מקצועי, כישורים טכניים, ניסיון מקצועי, פרויקטים, השכלה, הסמכות, שפות
4. Dates: one format across the document: `MMM YYYY – MMM YYYY` / `Present` (EN); localized month names for AR/HE, digits 0–9.
5. Bullets: `•` only.
6. Fonts: one family; selectable text; embedded in the PDF.
7. Keywords: use the job's exact term for a skill the candidate really has, at least once, ideally in both Skills and an Experience bullet.
8. File name: `Firstname_Lastname_CV.pdf` (transliterated ASCII + UTF-8 `filename*`).
9. Disclaimer: our score measures these rules only. It does not predict any specific employer's ATS ranking.
