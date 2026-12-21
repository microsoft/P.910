/*---------------------------------------------------------------------------------------------
 *  Copyright (c) Microsoft Corporation. All rights reserved.
 *  Licensed under the MIT License. See License.txt in the project root for license information.
 *--------------------------------------------------------------------------------------------*/

-- =============================================================================================
-- One-time migration: index the answer lookups by HIT and worker.
-- =============================================================================================
--
-- Every answer submission (add_answer), every HIT page load (answer_exists) and every random_hit
-- request look up "Answers" by "HITId", most of them also by "WorkerId". The unique index
-- "Answers_pwh_uniq_fwd" cannot serve these lookups: it is partial (WHERE dedup_exempt = false), the
-- lookups also match older answers, and random_hit counts the answers of a HIT without a worker.
-- Without this index each lookup reads the whole table, and random_hit does so once per HIT.
-- init-db.sh creates the index for fresh installs. This migration changes no data and is safe to re-run.
-- It also drops "Answers_project_worker_hit_idx", which an earlier version of this file created.
--
-- HOW TO RUN (from the hitapp_server directory)
--   docker compose exec -T dbx sh -c 'psql -U "$APP_DB_USER" -d "$APP_DB_NAME" -f -' \
--       < db/sql/migrations/2026-12-21_answers_lookup_index.sql
--   restore_database.sh runs it automatically after a restore.
-- =============================================================================================

\set ON_ERROR_STOP on

CREATE INDEX IF NOT EXISTS "Answers_hit_worker_idx"
    ON public."Answers" ("HITId", "WorkerId");

DROP INDEX IF EXISTS public."Answers_project_worker_hit_idx";
