#!/bin/bash
# ---------------------------------------------------------------------------------------------
#  Copyright (c) Microsoft Corporation. All rights reserved.
#  Licensed under the MIT License. See License.txt in the project root for license information.
# ---------------------------------------------------------------------------------------------

# Change to script directory
cd "$(dirname "$0")"

# Backups contain answers and worker IDs: make every new file and folder readable only by the owner
umask 077

# Read the database settings from the dbx container, which Compose started with .env, so .env is
# never run as shell code
APP_DB_USER=$(docker exec dbx printenv APP_DB_USER)
APP_DB_NAME=$(docker exec dbx printenv APP_DB_NAME)

BACKUP_DIR="./db-backups"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="$BACKUP_DIR/backup_$TIMESTAMP.sql"

# Create backup directory if it doesn't exist
mkdir -p "$BACKUP_DIR"

# Verify the database settings were read
if [ -z "$APP_DB_USER" ] || [ -z "$APP_DB_NAME" ]; then
    echo "Error: cannot read APP_DB_USER and APP_DB_NAME from the dbx container"
    echo "Check that the server is running (docker compose up -d) and that both are set in .env"
    exit 1
fi

# Create backup
echo "Creating database backup..."
echo "Database: $APP_DB_NAME"
echo "User: $APP_DB_USER"

docker exec dbx pg_dump -U "$APP_DB_USER" "$APP_DB_NAME" > "$BACKUP_FILE"

if [ $? -ne 0 ]; then
    echo "Error: Backup failed"
    rm -f "$BACKUP_FILE"
    exit 1
fi

# Compress backup; on failure keep the uncompressed dump and do not delete older backups
echo "Compressing backup..."
if ! gzip "$BACKUP_FILE"; then
    echo "Error: Compression failed. The uncompressed backup is kept: $BACKUP_FILE"
    exit 1
fi

# Delete backups older than 30 days
echo "Cleaning old backups..."
find "$BACKUP_DIR" -name "backup_*.sql.gz" -mtime +30 -delete

echo "Backup complete: ${BACKUP_FILE}.gz"
