#!/bin/sh
set -eu
psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_secret APP_DB_PASSWORD
\getenv reader_secret EXCEL_READER_PASSWORD
CREATE ROLE ryadom_app LOGIN PASSWORD :'app_secret';
CREATE ROLE excel_reader LOGIN PASSWORD :'reader_secret';
REVOKE ALL ON DATABASE ryadom FROM PUBLIC;
GRANT CONNECT ON DATABASE ryadom TO ryadom_app, excel_reader;
ALTER DATABASE ryadom OWNER TO ryadom_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO ryadom_app;
CREATE SCHEMA analytics AUTHORIZATION ryadom_app;
GRANT USAGE ON SCHEMA analytics TO excel_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE ryadom_app IN SCHEMA analytics GRANT SELECT ON TABLES TO excel_reader;
ALTER ROLE excel_reader SET search_path TO analytics;
ALTER ROLE excel_reader SET default_transaction_read_only TO on;
SQL
