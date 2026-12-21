/*---------------------------------------------------------------------------------------------
 *  Copyright (c) Microsoft Corporation. All rights reserved.
 *  Licensed under the MIT License. See License.txt in the project root for license information.
 *--------------------------------------------------------------------------------------------*/

-- =============================================================================================
-- One-time migration: index the answer and HIT lookups by project.
-- =============================================================================================
--
-- Every answer submission (add_answer), every HIT page load (answer_exists), every random_hit request
-- and every answer export look up "Answers" by "ProjectId" and "HITId", most of them also by
-- "WorkerId". The unique index "Answers_pwh_uniq_fwd" cannot serve these lookups: it is partial
-- (WHERE dedup_exempt = false) and the lookups also match older answers. add_answer and random_hit
-- also look up "Hits" by project. Without these indexes each lookup reads the whole table.
-- init-db.sh creates the indexes for fresh installs. This migration changes no data and is safe to re-run.
-- It also drops "Answers_project_worker_hit_idx" and "Answers_hit_worker_idx", which earlier versions of
-- this file created.
--
-- HOW TO RUN (from the hitapp_server directory)
--   docker compose exec -T dbx sh -c 'psql -U "$APP_DB_USER" -d "$APP_DB_NAME" -f -' \
--       < db/sql/migrations/2026-12-21_answers_lookup_index.sql
--   restore_database.sh runs it automatically after a restore.
-- =============================================================================================

\set ON_ERROR_STOP on

CREATE INDEX IF NOT EXISTS "Answers_project_hit_worker_idx"
    ON public."Answers" ("ProjectId", "HITId", "WorkerId");

CREATE INDEX IF NOT EXISTS "Hits_project_hash_idx"
    ON public."Hits" (project_id, hash_id);

DROP INDEX IF EXISTS public."Answers_project_worker_hit_idx";
DROP INDEX IF EXISTS public."Answers_hit_worker_idx";
