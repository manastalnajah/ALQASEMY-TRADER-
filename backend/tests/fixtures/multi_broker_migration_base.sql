CREATE TABLE trading_accounts(
 id UUID PRIMARY KEY,account_number BIGINT NOT NULL,server TEXT,ea_id TEXT NOT NULL DEFAULT '',
 is_active BOOLEAN DEFAULT TRUE,is_trade_allowed BOOLEAN DEFAULT TRUE,balance NUMERIC DEFAULT 0,
 equity NUMERIC DEFAULT 0,currency TEXT DEFAULT 'USD',updated_at TIMESTAMPTZ DEFAULT NOW()
);
INSERT INTO trading_accounts(id,account_number,server,ea_id,currency) VALUES
 ('00000000-0000-0000-0000-000000000001',1001,'Server-A','ea-a','USD'),
 ('00000000-0000-0000-0000-000000000002',1001,'Server-B','ea-b','EUR'),
 ('00000000-0000-0000-0000-000000000003',1002,'Server-C','ea-c','USD');
CREATE TABLE open_positions(account_number BIGINT NOT NULL,ticket BIGINT NOT NULL,symbol TEXT NOT NULL,PRIMARY KEY(ticket));
CREATE TABLE pending_orders(account_number BIGINT NOT NULL,ticket BIGINT NOT NULL,symbol TEXT NOT NULL,PRIMARY KEY(ticket));
CREATE TABLE position_snapshots(account_number BIGINT PRIMARY KEY);
CREATE TABLE position_management_state(account_number BIGINT NOT NULL,position_ticket BIGINT NOT NULL,PRIMARY KEY(account_number,position_ticket));
CREATE TABLE position_management_commands(account_id UUID,account_number BIGINT NOT NULL,position_ticket BIGINT NOT NULL);
CREATE TABLE position_tp_extensions(account_number BIGINT NOT NULL,account_id UUID,ea_id TEXT NOT NULL,position_identifier BIGINT NOT NULL,tp_extension_count INTEGER NOT NULL,new_tp DOUBLE PRECISION NOT NULL);
CREATE TABLE symbol_specs(id SERIAL PRIMARY KEY,symbol VARCHAR(64) UNIQUE NOT NULL,digits INTEGER NOT NULL,point DOUBLE PRECISION NOT NULL,tick_size DOUBLE PRECISION NOT NULL,tick_value DOUBLE PRECISION NOT NULL,volume_min DOUBLE PRECISION NOT NULL,volume_max DOUBLE PRECISION NOT NULL,volume_step DOUBLE PRECISION NOT NULL,stops_level_points INTEGER DEFAULT 0,freeze_level_points INTEGER DEFAULT 0,contract_size DOUBLE PRECISION DEFAULT 100000,updated_at TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE candles(id UUID DEFAULT gen_random_uuid(),symbol_name TEXT NOT NULL,timeframe TEXT NOT NULL,open_time TIMESTAMPTZ NOT NULL,open NUMERIC NOT NULL,high NUMERIC NOT NULL,low NUMERIC NOT NULL,close NUMERIC NOT NULL,volume BIGINT NOT NULL,bid_open NUMERIC,bid_high NUMERIC,bid_low NUMERIC,bid_close NUMERIC,ask_open NUMERIC,ask_high NUMERIC,ask_low NUMERIC,ask_close NUMERIC,data_source VARCHAR(32),is_closed BOOLEAN NOT NULL DEFAULT TRUE,CONSTRAINT candles_symbol_name_timeframe_open_time_key UNIQUE(symbol_name,timeframe,open_time));
CREATE INDEX idx_candles_lookup ON candles(symbol_name,timeframe,open_time);
INSERT INTO candles(symbol_name,timeframe,open_time,open,high,low,close,volume,data_source) VALUES('EURUSD','M5','2024-01-01T00:00:00Z',1.1,1.2,1.0,1.15,1,'DUKASCOPY');
CREATE TABLE market_quotes(account_number BIGINT NOT NULL,ea_id TEXT NOT NULL DEFAULT '',symbol TEXT NOT NULL,bid DOUBLE PRECISION NOT NULL,ask DOUBLE PRECISION NOT NULL,quote_time TIMESTAMPTZ NOT NULL,received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),PRIMARY KEY(account_number,ea_id,symbol));
INSERT INTO market_quotes(account_number,ea_id,symbol,bid,ask,quote_time) VALUES(1001,'ea-a','EURUSD',1.1,1.1001,NOW()),(1001,'ea-b','EURUSD',1.2,1.2001,NOW());

CREATE TABLE trade_history(deal_ticket BIGINT PRIMARY KEY,account_number BIGINT NOT NULL,symbol TEXT,position_ticket BIGINT,close_time TIMESTAMPTZ);
INSERT INTO trade_history(deal_ticket,account_number,close_time) VALUES(777,1002,'2024-01-02T00:00:00Z');
