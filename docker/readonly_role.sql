-- Defense in depth: Redash connects with a role that can only read.
-- Even if a write statement slipped past the gateway, the database would refuse it.
CREATE ROLE readonly LOGIN PASSWORD 'readonly';
GRANT CONNECT ON DATABASE analytics TO readonly;
GRANT USAGE ON SCHEMA public TO readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO readonly;
ALTER ROLE readonly SET statement_timeout = '30s';
ALTER ROLE readonly SET default_transaction_read_only = on;
