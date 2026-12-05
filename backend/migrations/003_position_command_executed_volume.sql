-- Persist the execution volume returned by the v15.5 position-management reporter.
-- Safe for existing installations and repeatable.
ALTER TABLE position_management_commands
    ADD COLUMN IF NOT EXISTS executed_volume NUMERIC NULL;
