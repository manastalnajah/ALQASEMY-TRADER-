-- Idempotent audit trail for trailing take-profit extensions reported by EA v15.5.
CREATE TABLE IF NOT EXISTS position_tp_extensions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    account_number BIGINT NOT NULL,
    ea_id VARCHAR(128) NOT NULL DEFAULT '',
    magic BIGINT NOT NULL,
    position_identifier BIGINT NOT NULL,
    symbol VARCHAR(64) NOT NULL,
    tp_extension_count INTEGER NOT NULL CHECK (tp_extension_count > 0),
    old_tp NUMERIC NOT NULL CHECK (old_tp > 0),
    new_tp NUMERIC NOT NULL CHECK (new_tp > 0),
    reported_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_position_tp_extension_event
        UNIQUE (
            account_number, ea_id, position_identifier,
            tp_extension_count, new_tp
        )
);

CREATE INDEX IF NOT EXISTS idx_position_tp_extensions_lookup
    ON position_tp_extensions (
        account_number, position_identifier, reported_at DESC
    );
