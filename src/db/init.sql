-- PostgreSQL init script — runs once on first container start.
-- SQLAlchemy create_all() handles the actual table creation; this
-- just sets database-level defaults for performance.

-- Use UTC for all timestamps
SET timezone = 'UTC';

-- Tuning for a homelab (ThinkPad X250 — moderate RAM/CPU)
-- Adjust if you have more RAM available.
ALTER SYSTEM SET shared_buffers = '256MB';
ALTER SYSTEM SET effective_cache_size = '768MB';
ALTER SYSTEM SET maintenance_work_mem = '64MB';
ALTER SYSTEM SET checkpoint_completion_target = '0.9';
ALTER SYSTEM SET wal_buffers = '16MB';
ALTER SYSTEM SET default_statistics_target = '100';
ALTER SYSTEM SET random_page_cost = '1.1';
ALTER SYSTEM SET effective_io_concurrency = '200';

SELECT pg_reload_conf();
