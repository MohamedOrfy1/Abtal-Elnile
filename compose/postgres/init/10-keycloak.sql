-- Runs once, on an empty data volume. Keycloak gets its own role and database in the same
-- Postgres, as in production (one CloudNativePG cluster with databases abtal and keycloak).
-- Local development credentials only.
CREATE ROLE keycloak LOGIN PASSWORD 'keycloak';
CREATE DATABASE keycloak OWNER keycloak;
