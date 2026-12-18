-- 002 - Analysis options needed to run (and resume) an analysis (spec 05 §2 POST /analyses).
-- `mode` decides whether generation 1 starts automatically (FR-0); `output_language` is the
-- requested CV language (`auto` = same as the CV); `job_url` is the submitted job link, kept until
-- the page is read and its `job_postings` row exists. All are read again when a run resumes.

create type analysis_mode as enum ('full', 'analysis_only');

alter table analyses
    add column mode            analysis_mode not null default 'full',
    add column output_language text not null default 'auto'
        check (output_language in ('auto', 'en', 'ar', 'he')),
    add column job_url         text check (job_url is null or char_length(job_url) <= 2048);
