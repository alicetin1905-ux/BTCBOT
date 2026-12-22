-- Daily Breakout PRO database schema (generated from dbpro/persistence/db.py)
CREATE TABLE ai_reviews (
	id INTEGER NOT NULL, 
	signal_id VARCHAR(40), 
	ts BIGINT, 
	decision VARCHAR(16), 
	risk_multiplier FLOAT, 
	source VARCHAR(16), 
	latency_ms FLOAT, 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_ai_reviews_signal_id ON ai_reviews (signal_id);

CREATE TABLE breakouts (
	id VARCHAR(40) NOT NULL, 
	ts BIGINT, 
	direction VARCHAR(5), 
	level_name VARCHAR(8), 
	level_price FLOAT, 
	accepted BOOLEAN, 
	quality FLOAT, 
	outcome VARCHAR(24), 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_breakouts_ts ON breakouts (ts);

CREATE TABLE candles_1m (
	ts BIGINT NOT NULL, 
	open FLOAT, 
	high FLOAT, 
	low FLOAT, 
	close FLOAT, 
	volume FLOAT, 
	PRIMARY KEY (ts)
);

CREATE TABLE equity (
	ts BIGINT NOT NULL, 
	balance FLOAT, 
	equity FLOAT, 
	PRIMARY KEY (ts)
);

CREATE TABLE fills (
	id INTEGER NOT NULL, 
	trade_id VARCHAR(40), 
	ts BIGINT, 
	kind VARCHAR(32), 
	price FLOAT, 
	qty FLOAT, 
	fee FLOAT, 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_fills_trade_id ON fills (trade_id);

CREATE TABLE kv (
	"key" VARCHAR(64) NOT NULL, 
	value JSON, 
	updated FLOAT, 
	PRIMARY KEY ("key")
);

CREATE TABLE risk_events (
	id INTEGER NOT NULL, 
	ts BIGINT, 
	type VARCHAR(16), 
	name VARCHAR(32), 
	reason TEXT, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_risk_events_ts ON risk_events (ts);

CREATE TABLE setups (
	id VARCHAR(40) NOT NULL, 
	breakout_id VARCHAR(40), 
	state VARCHAR(24), 
	created_ts BIGINT, 
	updated_ts BIGINT, 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_setups_breakout_id ON setups (breakout_id);

CREATE INDEX ix_setups_state ON setups (state);

CREATE TABLE signals (
	id VARCHAR(40) NOT NULL, 
	ts BIGINT, 
	strategy VARCHAR(24), 
	direction VARCHAR(5), 
	score FLOAT, 
	grade VARCHAR(16), 
	status VARCHAR(24), 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_signals_ts ON signals (ts);

CREATE TABLE sweeps (
	id VARCHAR(40) NOT NULL, 
	ts BIGINT, 
	payload JSON, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_sweeps_ts ON sweeps (ts);

CREATE TABLE trades (
	id VARCHAR(40) NOT NULL, 
	signal_id VARCHAR(40), 
	strategy VARCHAR(24), 
	direction VARCHAR(5), 
	state VARCHAR(8), 
	entry_ts BIGINT, 
	exit_ts BIGINT, 
	entry_price FLOAT, 
	qty FLOAT, 
	net_pnl FLOAT, 
	r_multiple FLOAT, 
	exit_reason VARCHAR(32), 
	payload JSON, 
	PRIMARY KEY (id), 
	UNIQUE (signal_id)
);

CREATE INDEX ix_trades_state ON trades (state);

CREATE INDEX ix_trades_entry_ts ON trades (entry_ts);
