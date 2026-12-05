-- Add EA ownership scope for pending orders; safe for existing databases.
ALTER TABLE pending_orders
    ADD COLUMN IF NOT EXISTS magic BIGINT NULL;

CREATE INDEX IF NOT EXISTS ix_pending_orders_magic
    ON pending_orders (magic);

CREATE INDEX IF NOT EXISTS idx_pending_orders_account_magic
    ON pending_orders (account_number, magic);
