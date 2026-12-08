-- 011_complete_account_owned_state_scope.sql
BEGIN;

-- Refuse to guess account ownership for old login-only management commands.
DO $command_guard$
BEGIN
  IF EXISTS (
    SELECT 1 FROM position_management_commands pm
    WHERE pm.account_id IS NULL
      AND (SELECT COUNT(*) FROM trading_accounts ta
           WHERE ta.account_number=pm.account_number) <> 1
  ) THEN
    RAISE EXCEPTION 'Position command account migration blocked: ambiguous or orphan account_number';
  END IF;
END $command_guard$;

UPDATE position_management_commands pm
SET account_id = ta.id
FROM trading_accounts ta
WHERE pm.account_number = ta.account_number
  AND pm.account_id IS NULL;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM position_management_commands WHERE account_id IS NULL) THEN
    RAISE EXCEPTION 'Orphan position-management commands require manual account reconciliation';
  END IF;
END $$;

ALTER TABLE position_management_commands
  ALTER COLUMN account_id SET NOT NULL;

ALTER TABLE position_tp_extensions
  DROP CONSTRAINT IF EXISTS uq_position_tp_extension_event;

ALTER TABLE position_tp_extensions
  ADD CONSTRAINT uq_position_tp_extension_event
  UNIQUE (account_id, ea_id, position_identifier, tp_extension_count, new_tp);

COMMIT;
