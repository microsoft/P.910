/*---------------------------------------------------------------------------------------------
 *  Copyright (c) Microsoft Corporation. All rights reserved.
 *  Licensed under the MIT License. See License.txt in the project root for license information.
 *--------------------------------------------------------------------------------------------*/

-- =============================================================================================
-- One-time migration: allow every platform that create_project.html offers.
-- =============================================================================================
--
-- Databases created by older versions of init-db.sh only accept 'AMT' in the "PLATFORM" type, so
-- creating a Prolific ('PL'), Clickworker ('CW') or open call ('outside') project fails on them.
-- init-db.sh creates the type with all four values for fresh installs. This migration only adds
-- missing values; it changes no data and is safe to re-run.
--
-- HOW TO RUN (from the hitapp_server directory)
--   docker compose exec -T dbx sh -c 'psql -U "$APP_DB_USER" -d "$APP_DB_NAME" -f -' \
--       < db/sql/migrations/2026-12-19_platform_values.sql
--   restore_database.sh runs it automatically after a restore.
-- =============================================================================================

\set ON_ERROR_STOP on

ALTER TYPE public."PLATFORM" ADD VALUE IF NOT EXISTS 'PL';
ALTER TYPE public."PLATFORM" ADD VALUE IF NOT EXISTS 'CW';
ALTER TYPE public."PLATFORM" ADD VALUE IF NOT EXISTS 'outside';