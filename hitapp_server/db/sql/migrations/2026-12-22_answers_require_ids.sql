/*---------------------------------------------------------------------------------------------
 *  Copyright (c) Microsoft Corporation. All rights reserved.
 *  Licensed under the MIT License. See License.txt in the project root for license information.
 *--------------------------------------------------------------------------------------------*/

-- =============================================================================================
-- One-time migration: every NEW answer must name its project and HIT.
-- =============================================================================================
--
-- Older versions stored answers without "ProjectId" or "HITId" when a client left them out. Such rows
-- cannot be exported, and the NULLs never conflict in the unique index, so one worker could store any
-- number of them. add_answer now rejects them; this CHECK constraint enforces the same in the database.
-- It is added NOT VALID: existing rows are not checked or changed, only rows inserted or updated later.
-- init-db.sh creates the constraint for fresh installs. This migration is safe to re-run.
--
-- HOW TO RUN (from the hitapp_server directory)
--   docker compose exec -T dbx sh -c 'psql -U "$APP_DB_USER" -d "$APP_DB_NAME" -f -' \
--       < db/sql/migrations/2026-12-22_answers_require_ids.sql
--   restore_database.sh runs it automatically after a restore.
-- =============================================================================================

\set ON_ERROR_STOP on

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'Answers_ids_present' AND conrelid = 'public."Answers"'::regclass
    ) THEN
        ALTER TABLE public."Answers"
            ADD CONSTRAINT "Answers_ids_present" CHECK ("ProjectId" IS NOT NULL AND "HITId" IS NOT NULL) NOT VALID;
    END IF;
END
$$;
