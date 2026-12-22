#!/bin/bash
# ---------------------------------------------------------------------------------------------
#  Copyright (c) Microsoft Corporation. All rights reserved.
#  Licensed under the MIT License. See License.txt in the project root for license information.
# ---------------------------------------------------------------------------------------------
# Restore a backup made by backup_database.sh into the running dbx container.
#
# The application database is dropped and created again, so the backup is restored into an empty
# database, not on top of the tables that init-db.sh created. Then every script in
# db/sql/migrations is applied; they are idempotent, so this also upgrades backups made by older
# versions of the server. The api container is stopped during the restore and started again at the end.
#
# Usage (from the hitapp_server folder): sudo ./restore_database.sh <backup_file.sql.gz|backup_file.sql>

set -euo pipefail

if [ $# -ne 1 ]; then
    echo "Usage: ./restore_database.sh <backup_file.sql.gz|backup_file.sql>"
    exit 1
fi
if [ ! -f "$1" ]; then
    echo "Error: backup file '$1' not found"
    exit 1
fi
BACKUP_FILE=$(realpath "$1")

# Change to script directory
cd "$(dirname "$0")"

if ! docker ps >/dev/null 2>&1; then
    echo "Error: cannot reach Docker. Run this script with sudo or as a member of the docker group."
    exit 1
fi
if ! docker ps --format '{{.Names}}' | grep -qx dbx; then
    echo "Error: the dbx container is not running. Start the server first: docker compose up -d"
    exit 1
fi

# Read the database settings from the dbx container, which Compose started with .env, so .env is
# never run as shell code
POSTGRES_USER=$(docker exec dbx printenv POSTGRES_USER || true)
APP_DB_USER=$(docker exec dbx printenv APP_DB_USER || true)
APP_DB_NAME=$(docker exec dbx printenv APP_DB_NAME || true)

if [ -z "$POSTGRES_USER" ] || [ -z "$APP_DB_USER" ] || [ -z "$APP_DB_NAME" ]; then
    echo "Error: POSTGRES_USER, APP_DB_USER and APP_DB_NAME must be set in .env"
    exit 1
fi

echo "This replaces database '$APP_DB_NAME' with the contents of $BACKUP_FILE."
read -r -p "Type 'yes' to continue: " answer
if [ "$answer" != "yes" ]; then
    echo "Cancelled."
    exit 1
fi

trap 'echo "Error: restore failed. The api container is stopped; start it with: docker start api"' ERR

echo "Stopping the api container..."
docker stop api >/dev/null 2>&1 || true

echo "Creating an empty database '$APP_DB_NAME'..."
docker exec dbx psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
    -c "DROP DATABASE IF EXISTS \"$APP_DB_NAME\" WITH (FORCE);" \
    -c "CREATE DATABASE \"$APP_DB_NAME\" OWNER \"$APP_DB_USER\";"

# The OWNER TO lines are removed, so the objects belong to APP_DB_USER even when the backup was made
# with another user name.
echo "Restoring $BACKUP_FILE..."
if [[ "$BACKUP_FILE" == *.gz ]]; then
    gunzip -c "$BACKUP_FILE"
else
    cat "$BACKUP_FILE"
fi | sed -E '/^ALTER [A-Z ]+ .+ OWNER TO [^;]+;$/d' \
   | docker exec -i dbx psql -q -v ON_ERROR_STOP=1 -U "$APP_DB_USER" -d "$APP_DB_NAME" >/dev/null

for migration in db/sql/migrations/*.sql; do
    echo "Applying $migration..."
    docker exec -i dbx psql -q -v ON_ERROR_STOP=1 -U "$APP_DB_USER" -d "$APP_DB_NAME" < "$migration"
done

echo "Starting the api container..."
docker start api >/dev/null

echo "Restore complete!"