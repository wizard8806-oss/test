-- Read-only checks for a dedicated UI-preview MySQL account.
-- Connect using the preview account and select its own database first.
-- Run with the existing protected local SQL helper; do not put passwords
-- in command-line arguments, reports, or Git.
-- Expected: the dedicated account/schema from the private manifest, no
-- global privileges beyond USAGE, no grants on other schemas or objects,
-- no GRANT OPTION, and no active roles extending the account's scope.
-- These queries report evidence; they do not create accounts or grant rights.

SELECT CURRENT_USER() AS authenticated_account,
       DATABASE() AS selected_database,
       VERSION() AS server_version;

-- MySQL 8.0, as used by the existing installation. Confirm the current
-- server version before running the role query on another DBMS/version.
SELECT CURRENT_ROLE() AS active_roles;

SET @preview_grantee = CONCAT(
    QUOTE(SUBSTRING_INDEX(CURRENT_USER(), '@', 1)),
    '@',
    QUOTE(SUBSTRING_INDEX(CURRENT_USER(), '@', -1))
);

SELECT PRIVILEGE_TYPE, IS_GRANTABLE
FROM information_schema.USER_PRIVILEGES
WHERE GRANTEE = @preview_grantee
ORDER BY PRIVILEGE_TYPE;

SELECT TABLE_SCHEMA, PRIVILEGE_TYPE, IS_GRANTABLE
FROM information_schema.SCHEMA_PRIVILEGES
WHERE GRANTEE = @preview_grantee
ORDER BY TABLE_SCHEMA, PRIVILEGE_TYPE;

SELECT TABLE_SCHEMA, TABLE_NAME, PRIVILEGE_TYPE, IS_GRANTABLE
FROM information_schema.TABLE_PRIVILEGES
WHERE GRANTEE = @preview_grantee
ORDER BY TABLE_SCHEMA, TABLE_NAME, PRIVILEGE_TYPE;

SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, PRIVILEGE_TYPE, IS_GRANTABLE
FROM information_schema.COLUMN_PRIVILEGES
WHERE GRANTEE = @preview_grantee
ORDER BY TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, PRIVILEGE_TYPE;

SELECT TABLE_NAME, ENGINE
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = DATABASE()
ORDER BY TABLE_NAME;

-- Additional checks belong in the private local helper:
-- 1. Verify the account has no role memberships/extra privileges using
--    the existing administrative connection, without exporting secrets.
-- 2. Against a confirmed existing working-archive table, SELECT ... LIMIT 0
--    as the preview account must fail with access denied (1044/1142).
--    Missing database/table is not evidence of denied access.
-- 3. While preview runs, inspect only USER/DB/COMMAND for its SQL sessions
--    through the admin connection. Do not export PROCESSLIST.INFO.
