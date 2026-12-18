-- AI CV Match & Optimize — initial schema (PostgreSQL 15+/Supabase)
-- Version 1.1 · 2026-12-15 (portable revoke block; pgvector tables)
-- Applied through Alembic; this file is the reviewed reference DDL.

create extension if not exists pgcrypto;
create extension if not exists vector;      -- pgvector

create type job_status        as enum ('queued', 'running', 'completed', 'failed');
create type analysis_stage    as enum ('extracting_cv', 'reading_job', 'matching', 'writing_report', 'done');
create type generation_stage  as enum ('rewriting', 'validating', 'rendering', 'scoring', 'done');
create type job_source_type   as enum ('text', 'url');
create type doc_language      as enum ('en', 'ar', 'he', 'other');
create type file_kind         as enum ('pdf', 'docx');
create type export_format     as enum ('pdf', 'docx');

-- 1. Anonymous sessions ---------------------------------------------------------------
create table sessions (
    id              uuid primary key default gen_random_uuid(),
    token_hash      bytea not null unique,              -- sha256(session token)
    ip_hash         bytea,                              -- sha256(ip + daily salt), abuse control only
    consent_at      timestamptz,                        -- when the consent box was accepted
    consent_version text,
    created_at      timestamptz not null default now(),
    last_seen_at    timestamptz not null default now(),
    expires_at      timestamptz not null
);
create index sessions_expires_idx on sessions (expires_at);

-- 2. Uploaded CVs ---------------------------------------------------------------------
create table cv_documents (
    id               uuid primary key default gen_random_uuid(),
    session_id       uuid not null references sessions(id) on delete cascade,
    file_kind        file_kind not null,
    size_bytes       integer not null check (size_bytes > 0 and size_bytes <= 5242880),
    page_count       smallint check (page_count between 1 and 10),
    sha256           bytea not null,
    storage_key      text not null,                     -- random key, never the user filename
    original_name    text check (char_length(original_name) <= 255), -- display only, sanitized
    language         doc_language,
    used_ocr         boolean not null default false,
    extracted_text   text,
    profile          jsonb,                             -- CandidateProfile
    schema_version   smallint not null default 1,
    created_at       timestamptz not null default now()
);
create index cv_documents_session_idx on cv_documents (session_id);

-- 3. Job postings ---------------------------------------------------------------------
create table job_postings (
    id               uuid primary key default gen_random_uuid(),
    session_id       uuid not null references sessions(id) on delete cascade,
    source_type      job_source_type not null,
    source_url       text check (source_url is null or char_length(source_url) <= 2048),
    raw_text         text not null check (char_length(raw_text) between 300 and 20000),
    language         doc_language,
    profile          jsonb,                             -- JobProfile
    schema_version   smallint not null default 1,
    created_at       timestamptz not null default now(),
    check ((source_type = 'url') = (source_url is not null))
);
create index job_postings_session_idx on job_postings (session_id);

-- 4. Analyses -------------------------------------------------------------------------
create table analyses (
    id                  uuid primary key default gen_random_uuid(),
    session_id          uuid not null references sessions(id) on delete cascade,
    cv_document_id      uuid not null references cv_documents(id) on delete cascade,
    job_posting_id      uuid references job_postings(id) on delete cascade,  -- null until job text is read
    status              job_status not null default 'queued',
    stage               analysis_stage,
    error_code          text,
    match_score         smallint check (match_score between 0 and 100),
    verdict             text check (verdict in ('strong', 'good', 'partial', 'weak')),
    match_result        jsonb,                          -- MatchResult (categories, requirements, strengths, gaps)
    assessment          jsonb,                          -- RecruiterAssessment
    model_fast          text,
    model_quality       text,
    prompt_version      text not null,
    hr_rules_version    text not null,
    schema_version      smallint not null default 1,
    created_at          timestamptz not null default now(),
    updated_at          timestamptz not null default now(),
    completed_at        timestamptz
);
create index analyses_session_idx on analyses (session_id);
create index analyses_running_idx on analyses (status, updated_at) where status in ('queued', 'running');

-- 5. Generations (max 3 per analysis) -------------------------------------------------
create table generations (
    id                uuid primary key default gen_random_uuid(),
    analysis_id       uuid not null references analyses(id) on delete cascade,
    session_id        uuid not null references sessions(id) on delete cascade,
    attempt_no        smallint not null check (attempt_no between 1 and 3),
    parent_id         uuid references generations(id) on delete set null,
    user_instruction  text check (user_instruction is null or char_length(user_instruction) <= 500),
    status            job_status not null default 'queued',
    stage             generation_stage,
    error_code        text,
    optimized_cv      jsonb,                            -- OptimizedCV
    qa_report         jsonb,                            -- FactCheckReport
    repaired          boolean not null default false,
    ats_score         smallint check (ats_score between 0 and 100),
    ats_report        jsonb,                            -- AtsReport
    page_count        smallint,
    is_selected       boolean not null default false,
    model_quality     text,
    prompt_version    text not null,
    hr_rules_version  text not null,
    schema_version    smallint not null default 1,
    created_at        timestamptz not null default now(),
    updated_at        timestamptz not null default now(),
    completed_at      timestamptz,
    unique (analysis_id, attempt_no)
);
-- At most one active generation per analysis
create unique index generations_one_active_idx on generations (analysis_id) where status in ('queued', 'running');
-- At most one selected generation per analysis
create unique index generations_one_selected_idx on generations (analysis_id) where is_selected;
create index generations_session_idx on generations (session_id);

-- 6. Exports --------------------------------------------------------------------------
create table exports (
    id              uuid primary key default gen_random_uuid(),
    generation_id   uuid not null references generations(id) on delete cascade,
    session_id      uuid not null references sessions(id) on delete cascade,
    format          export_format not null,
    storage_key     text not null,
    size_bytes      integer not null check (size_bytes > 0),
    sha256          bytea not null,
    roundtrip_recall numeric(5,4) check (roundtrip_recall between 0 and 1),
    created_at      timestamptz not null default now(),
    unique (generation_id, format)
);

-- 6b. Vector store (pgvector) -------------------------------------------------------------
create type chunk_section as enum ('summary', 'experience', 'project', 'education', 'skills', 'certification', 'other');

create table cv_chunks (
    id              uuid primary key default gen_random_uuid(),
    cv_document_id  uuid not null references cv_documents(id) on delete cascade,
    session_id      uuid not null references sessions(id) on delete cascade,
    section         chunk_section not null,
    entry_id        text,                               -- e.g. 'exp1', 'proj2'
    line_start      integer not null check (line_start >= 1),
    line_end        integer not null check (line_end >= line_start),
    content         text not null check (char_length(content) between 1 and 2000),
    embedding       vector(768) not null,
    embed_model     text not null,
    created_at      timestamptz not null default now()
);
create index cv_chunks_doc_idx on cv_chunks (cv_document_id);
create index cv_chunks_embedding_idx on cv_chunks using hnsw (embedding vector_cosine_ops);

create table skill_aliases (
    id              serial primary key,
    canonical       text not null,                      -- 'Kubernetes'
    alias           text not null,                      -- 'K8s', 'كوبرنيتس', 'קוברנטיס'
    language        doc_language not null default 'en',
    embedding       vector(768),
    unique (canonical, alias)
);
create index skill_aliases_alias_idx on skill_aliases (lower(alias));
create index skill_aliases_embedding_idx on skill_aliases using hnsw (embedding vector_cosine_ops);

create table embedding_cache (
    text_hash       bytea primary key,                  -- sha256(model || dim || text); job/skill text only
    embedding       vector(768) not null,
    embed_model     text not null,
    created_at      timestamptz not null default now()
);

-- 7. LLM usage / audit (no prompt or response content) ---------------------------------
create table llm_calls (
    id               bigint generated always as identity primary key,
    analysis_id      uuid,                              -- no FK: kept after session deletion
    generation_id    uuid,
    prompt_id        text not null,                     -- e.g. 'cv_structure'
    prompt_version   text not null,
    model            text not null,
    input_tokens     integer,
    output_tokens    integer,
    latency_ms       integer,
    outcome          text not null check (outcome in ('ok', 'retry', 'validation_error', 'provider_error', 'timeout', 'quota')),
    created_at       timestamptz not null default now()
);
create index llm_calls_created_idx on llm_calls (created_at);

create table daily_usage (
    usage_date  date primary key,
    llm_calls   integer not null default 0 check (llm_calls >= 0)
);

-- 8. Row-level security: deny everything to Supabase public roles ------------------------
alter table sessions      enable row level security;
alter table cv_documents  enable row level security;
alter table job_postings  enable row level security;
alter table analyses      enable row level security;
alter table generations   enable row level security;
alter table exports       enable row level security;
alter table llm_calls     enable row level security;
alter table daily_usage   enable row level security;
alter table cv_chunks     enable row level security;
alter table skill_aliases enable row level security;
alter table embedding_cache enable row level security;
-- LangGraph checkpointer tables are created by AsyncPostgresSaver.setup() in schema `langgraph`;
-- the migration enables RLS on them and revokes access from anon/authenticated as well.
-- Intentionally no policies: anon/authenticated get no rows. The backend connects with its own role.
-- The roles exist on Supabase; the block makes the script also run on plain Postgres (local, CI).
do $$
declare r text;
begin
    foreach r in array array['anon', 'authenticated'] loop
        if exists (select 1 from pg_roles where rolname = r) then
            execute format('revoke all on all tables in schema public from %I', r);
            execute format('revoke all on all sequences in schema public from %I', r);
            execute format('alter default privileges in schema public revoke all on tables from %I', r);
        end if;
    end loop;
end $$;
