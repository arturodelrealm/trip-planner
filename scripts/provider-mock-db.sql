-- Idempotent: gives the provider mock its own role and database on the shared server.
-- The application never receives these credentials. Demo values, not secrets.
SELECT 'CREATE ROLE provider_mock LOGIN PASSWORD ''provider_mock'''
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'provider_mock')\gexec

SELECT 'CREATE DATABASE provider_mock OWNER provider_mock'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'provider_mock')\gexec
