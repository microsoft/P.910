/*---------------------------------------------------------------------------------------------
 *  Copyright (c) Microsoft Corporation. All rights reserved.
 *  Licensed under the MIT License. See License.txt in the project root for license information.
 *--------------------------------------------------------------------------------------------*/

-- =============================================================================================
-- One-time migration: enforce UNIQUE (ProjectId, WorkerId, HITId) for NEW answers ONLY.
-- =============================================================================================
--
-- PURPOSE
--   Going forward we want at most one answer row per (ProjectId, WorkerId, HITId). Existing live
--   databases, however, already contain legacy duplicate rows (re-serves that leaked past the
--   client-side guard). This migration enforces the rule **only from now on** and leaves every
--   existing row completely untouched — nothing is deleted or rewritten.
--
-- HOW IT WORKS (non-destructive, forward-only)
--   1. Add a boolean flag column `dedup_exempt`. It is added with DEFAULT true, so ALL existing
--      rows are instantly flagged exempt (this is a fast, metadata-only change — no table rewrite,
--      no data touched). The default is then switched to false so every FUTURE inserted row is
--      "not exempt".
--   2. Create a PARTIAL unique index over (ProjectId, WorkerId, HITId) WHERE dedup_exempt = false.
--      Because it is partial, it ignores the exempt (legacy) rows entirely — so it can be created
--      even though duplicates exist today, and it only constrains rows inserted from now on.
--   The application's add_answer() UPSERT targets this same partial index
--   (`ON CONFLICT (...) WHERE dedup_exempt = false`), so new submissions dedup among themselves
--   while legacy rows are never considered. init-db.sh sets this up identically for fresh installs.
--
--   Net effect on the existing dataset: unchanged (every legacy row kept as-is, just marked
--   dedup_exempt = true). A worker who had a legacy duplicate and is re-served after this migration
--   will get one new (enforced) row; further re-serves of it then UPSERT rather than duplicate.
--
-- DEPLOY ORDER (IMPORTANT)
--   The new add_answer() code uses "ON CONFLICT (...) WHERE dedup_exempt = false", which REQUIRES
--   this column + partial index to exist. Run this migration BEFORE deploying/rebuilding the api
--   container, otherwise every answer submission will fail.
--
-- SAFETY
--   This migration deletes nothing and modifies no answer data. It is still good practice to take
--   a backup first (schema change). Everything runs in one transaction.
--
-- HOW TO RUN (from the hitapp_server directory on the VM)
--   ./backup_database.sh
--   docker compose exec -T dbx sh -c 'psql -U "$APP_DB_USER" -d "$APP_DB_NAME" -f -' \
--       < db/sql/migrations/2026-07-24_answers_unique_forward_only.sql
--   (The 'sh -c' wrapper makes $APP_DB_USER/$APP_DB_NAME expand INSIDE the dbx container, where
--    env_file: ./.env defines them — expanding them in the host shell yields empty values and psql
--    falls back to role "root", which does not exist.)
-- =============================================================================================

\set ON_ERROR_STOP on

-- ---------------------------------------------------------------------------------------------
-- Step 0 (informational): existing duplicate groups that will be PRESERVED (not deleted).
-- ---------------------------------------------------------------------------------------------
SELECT COUNT(*) AS existing_duplicate_groups_preserved
FROM (
    SELECT 1
    FROM "Answers"
    WHERE "ProjectId" IS NOT NULL AND "HITId" IS NOT NULL
    GROUP BY "ProjectId", "WorkerId", "HITId"
    HAVING COUNT(*) > 1
) t;

BEGIN;

-- ---------------------------------------------------------------------------------------------
-- Step 1: add the dedup_exempt flag. DEFAULT true flags all existing rows exempt (fast,
--         metadata-only); the default is then switched to false for all future rows.
-- ---------------------------------------------------------------------------------------------
ALTER TABLE public."Answers" ADD COLUMN IF NOT EXISTS dedup_exempt boolean NOT NULL DEFAULT true;
ALTER TABLE public."Answers" ALTER COLUMN dedup_exempt SET DEFAULT false;

-- ---------------------------------------------------------------------------------------------
-- Step 2: partial unique index — enforces uniqueness only among non-exempt (future) rows.
--         Idempotent: safe to re-run.
-- ---------------------------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = 'Answers_pwh_uniq_fwd') THEN
        CREATE UNIQUE INDEX "Answers_pwh_uniq_fwd"
            ON public."Answers" ("ProjectId", "WorkerId", "HITId") WHERE dedup_exempt = false;
    END IF;
END$$;

COMMIT;

-- ---------------------------------------------------------------------------------------------
-- Step 3 (verification): legacy rows are all flagged exempt, and the partial index exists.
-- ---------------------------------------------------------------------------------------------
SELECT COUNT(*) AS legacy_rows_exempt FROM "Answers" WHERE dedup_exempt = true;
SELECT to_regclass('public."Answers_pwh_uniq_fwd"') IS NOT NULL AS forward_index_exists;
