#!/bin/sh
# Runs once, when the database folder is new: the usage records' database, with the cost sink's table and its two roles
# (the door may only INSERT, the dashboard may only SELECT), passwords from the Compose secrets (never in this file).
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE DATABASE usage"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d usage \
  -v writer_password="'$(cat /run/secrets/usage-writer-password)'" \
  -v reader_password="'$(cat /run/secrets/usage-reader-password)'" \
  -f /docker-entrypoint-initdb.d/usage.sql.txt
