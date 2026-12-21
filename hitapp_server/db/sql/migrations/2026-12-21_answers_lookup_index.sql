/*---------------------------------------------------------------------------------------------
 *  Copyright (c) Microsoft Corporation. All rights reserved.
 *  Licensed under the MIT License. See License.txt in the project root for license information.
 *--------------------------------------------------------------------------------------------*/

-- =============================================================================================
-- One-time migration: index the answer lookup by project, worker and HIT.
-- =============================================================================================
--
-- Every answer submission (add_answer) and every HIT page load (answer_exists) looks up "Answers" by
-- ("ProjectId", "WorkerId", "HITId"). The unique index "Answers_pwh_uniq_fwd" cannot serve these
-- lookups, because it is partial (WHERE dedup_exempt = false) and the lookups also match older
-- answers, so without this index each lookup reads the whole table.
-- init-db.sh creates the index for fresh installs. This migration changes no data and is safe to re-run.
--
-- HOW TO RUN (from the hitapp_server directory)
--   docker compose exec -T dbx sh -c 'psql -U "$APP_DB_USER" -d "$APP_DB_NAME" -f -' \
--       < db/sql/migrations/2026-12-21_answers_lookup_index.sql
--   restore_database.sh runs it automatically after a restore.
-- =============================================================================================

\set ON_ERROR_STOP on

CREATE INDEX IF NOT EXISTS "Answers_project_worker_hit_idx"
    ON public."Answers" ("ProjectId", "WorkerId", "HITId");
