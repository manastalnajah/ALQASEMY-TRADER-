import os
import math
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv(override=False)


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class TradingConfig:
    symbols: tuple[str, ...] = tuple(s.strip().upper() for s in os.getenv("TRADING_SYMBOLS", "EURUSD,GBPUSD").split(",") if s.strip())

    # Multi-timeframe roles.
    direction_timeframe: str = os.getenv("DIRECTION_TIMEFRAME", "H1").upper()
    confirmation_timeframe: str = os.getenv("CONFIRMATION_TIMEFRAME", "M15").upper()
    entry_timeframe: str = os.getenv("ENTRY_TIMEFRAME", "M5").upper()

    # Legacy alias kept for compatibility; execution is always on ENTRY_TIMEFRAME.
    timeframe: str = os.getenv("ENTRY_TIMEFRAME", "M5").upper()

    worker_interval_seconds: int = _int("WORKER_INTERVAL_SECONDS", 5)

    # Historical candle windows used by the MTF engine.
    direction_candle_limit: int = _int("DIRECTION_CANDLE_LIMIT", 200)
    confirmation_candle_limit: int = _int("CONFIRMATION_CANDLE_LIMIT", 300)
    entry_candle_limit: int = _int("ENTRY_CANDLE_LIMIT", 500)
    min_candles_required: int = _int("MIN_CANDLES_REQUIRED", 60)

    # Legacy setting retained for compatibility with older deployments.
    candle_limit: int = _int("CANDLE_LIMIT", 500)

    direction_candle_retention: int = _int("DIRECTION_CANDLE_RETENTION", 5000)
    confirmation_candle_retention: int = _int("CONFIRMATION_CANDLE_RETENTION", 10000)
    entry_candle_retention: int = _int("ENTRY_CANDLE_RETENTION", 20000)
    candle_sync_batch_size: int = _int("CANDLE_SYNC_BATCH_SIZE", 1000)

    enabled_strategies: tuple[str, ...] = tuple(s.strip().lower() for s in os.getenv("ENABLED_STRATEGIES", "trend_following,mean_reversion").split(",") if s.strip())

    # Conservative capital-protection defaults; deployments may override via environment.
    risk_per_trade_pct: float = _float("RISK_PER_TRADE_PCT", 0.5)
    max_open_positions: int = _int("MAX_OPEN_POSITIONS", 1)
    max_pending_orders: int = _int("MAX_PENDING_ORDERS", 1)
    max_symbol_exposure_lots: float = _float("MAX_SYMBOL_EXPOSURE_LOTS", 1.0)
    # Aggregate risk budget for all new candidates admitted in one account cycle.
    max_portfolio_risk_pct: float = _float("MAX_PORTFOLIO_RISK_PCT", 1.5)
    max_currency_exposure_pct: float = _float("MAX_CURRENCY_EXPOSURE_PCT", 1.0)

    max_daily_loss_pct: float = _float("MAX_DAILY_LOSS_PCT", 3.0)
    max_drawdown_pct: float = _float("MAX_DRAWDOWN_PCT", 10.0)

    min_margin_level_pct: float = _float("MIN_MARGIN_LEVEL_PCT", 300.0)
    max_margin_usage_pct: float = _float("MAX_MARGIN_USAGE_PCT", 50.0)
    account_stale_seconds: int = _int("ACCOUNT_STALE_SECONDS", 45)
    # EA command TTL and recovery lease; keep MaxCommandAgeSeconds=3600 in v15.5.
    max_command_age_minutes: int = 60
    command_processing_lease_seconds: int = 300

    signal_cooldown_minutes: int = _int("SIGNAL_COOLDOWN_MINUTES", 5)
    pending_expiry_minutes: int = _int("PENDING_EXPIRY_MINUTES", 60)

    # Strategy stop/target geometry.
    atr_period: int = _int("ATR_PERIOD", 14)
    atr_sl_multiplier: float = _float("ATR_SL_MULTIPLIER", 1.5)
    reward_risk: float = _float("REWARD_RISK", 2.0)

    # FX spread ceiling is normalized by pip, independent of 4/5-digit broker quotes.
    max_spread_pips: float = _float("MAX_SPREAD_PIPS", 3.5)
    # Legacy point-unit fallback for older integrations; new live/replay paths use pips.
    max_spread_points: float = _float("MAX_SPREAD_POINTS", 35.0)

    # Golden Setup
    golden_ema_period: int = _int("GOLDEN_EMA_PERIOD", 200)
    golden_rsi_period: int = _int("GOLDEN_RSI_PERIOD", 14)
    golden_adx_threshold: float = _float("GOLDEN_ADX_THRESHOLD", 25.0)
    golden_max_ema_distance: float = _float("GOLDEN_MAX_EMA_DISTANCE", 0.015)

    # RSI Reversion
    rsi_oversold_level: float = _float("RSI_OVERSOLD_LEVEL", 30.0)
    rsi_overbought_level: float = _float("RSI_OVERBOUGHT_LEVEL", 70.0)

    allow_golden_setup: bool = os.getenv("ALLOW_GOLDEN_SETUP", "true").lower() == "true"
    allow_smart_limits: bool = os.getenv("ALLOW_SMART_LIMITS", "false").lower() == "true"
    allow_scalping: bool = os.getenv("ALLOW_SCALPING", "false").lower() == "true"

    # Fail-closed command gate: both independent flags must be explicitly true.
    # This prevents an old ENABLE_NEW_TRADE_COMMANDS=true deployment value
    # from reopening command delivery without a second deliberate approval.
    allow_new_trade_commands: bool = os.getenv("ALLOW_NEW_TRADE_COMMANDS", "false").strip().lower() == "true"
    enable_new_trade_commands: bool = (
        os.getenv("ENABLE_NEW_TRADE_COMMANDS", "false").strip().lower() == "true"
        and allow_new_trade_commands
    )

    mt5_api_key: str = os.getenv("MT5_API_KEY", "")
    require_mt5_api_key: bool = os.getenv("REQUIRE_MT5_API_KEY", "true").lower() == "true"
    # No built-in secret: set CONTROL_API_KEY explicitly in the deployment environment.
    control_api_key: str = os.getenv("CONTROL_API_KEY", "")
    require_control_api_key: bool = os.getenv("REQUIRE_CONTROL_API_KEY", "true").lower() == "true"

    def __post_init__(self):
        positive_floats = (
            "risk_per_trade_pct", "max_portfolio_risk_pct",
            "max_currency_exposure_pct", "max_symbol_exposure_lots",
            "max_daily_loss_pct", "max_drawdown_pct",
            "min_margin_level_pct", "max_margin_usage_pct",
            "max_spread_pips", "atr_sl_multiplier", "reward_risk",
        )
        for name in positive_floats:
            value = float(getattr(self, name))
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        for name in ("max_daily_loss_pct", "max_drawdown_pct",
                     "max_currency_exposure_pct", "max_margin_usage_pct",
                     "max_portfolio_risk_pct"):
            if float(getattr(self, name)) > 100:
                raise ValueError(f"{name} cannot exceed 100 percent")
        if self.risk_per_trade_pct > 5:
            raise ValueError("risk_per_trade_pct cannot exceed 5 percent")
        if not math.isfinite(float(self.max_spread_points)) or self.max_spread_points < 0:
            raise ValueError("max_spread_points must be finite and non-negative")
        if self.max_open_positions < 1 or self.max_pending_orders < 0:
            raise ValueError("open/pending order limits are invalid")
        if self.account_stale_seconds < 1 or self.max_command_age_minutes < 1:
            raise ValueError("account freshness and command TTL must be positive")
        if self.command_processing_lease_seconds < 30 or (
            self.command_processing_lease_seconds >= self.max_command_age_minutes * 60
        ):
            raise ValueError("command processing lease must be >=30s and shorter than command TTL")
        if self.atr_period < 2 or self.pending_expiry_minutes < 1 or self.signal_cooldown_minutes < 0:
            raise ValueError("indicator and command timing settings are invalid")


config = TradingConfig()
