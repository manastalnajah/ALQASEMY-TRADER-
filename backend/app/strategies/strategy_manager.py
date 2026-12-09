"""Canonical facade for the regime-aware alpha registry.

Legacy aliases (golden, RSI, smart-limits, scalping and MA crossover) are
intentionally retired from live signal generation. They must not duplicate votes.
"""
from __future__ import annotations

from app.services.regime_strategy_engine import (
    MarketIdentity, MarketRegimeClassifier, StrategyRegistry, Regime,
)
from app.logging.logger import system_logger


class StrategyManager:
    def __init__(self):
        self.registry = StrategyRegistry()
        self.classifier = MarketRegimeClassifier()

    def execute(self, strategy_name: str, market_data: dict):
        strategy_id = str(strategy_name or "").strip().lower()
        strategy = self.registry.get(strategy_id)
        if strategy is None:
            system_logger.warning(
                "Retired or unknown strategy ID %s; only canonical IDs are supported",
                strategy_name,
            )
            return {"decision": "HOLD", "status": "retired_or_unknown_strategy"}
        snapshot_id = str(market_data.get("snapshot_id") or "")
        candle_time = str(market_data.get("candle_time") or market_data.get("open_time") or "")
        identity = MarketIdentity.from_market(market_data, snapshot_id, candle_time)
        assessment = self.classifier.classify(
            identity,
            market_data.get("candles_h1") or [],
            market_data.get("candles_m15") or [],
            market_data.get("candles") or [],
        )
        if assessment.regime not in strategy.spec.supported_regimes:
            return {
                "decision": "HOLD", "status": "regime_not_supported",
                "regime": assessment.regime.value,
                "strategy_id": strategy.spec.strategy_id,
            }
        signal = strategy.evaluate(
            identity, assessment, market_data,
            market_data.get("candles_h1") or [],
            market_data.get("candles_m15") or [],
            market_data.get("candles") or [],
        )
        if signal is None:
            return {
                "decision": "HOLD", "status": "no_signal",
                "regime": assessment.regime.value,
                "strategy_id": strategy.spec.strategy_id,
            }
        return {
            "decision": signal.direction.value,
            "status": "candidate_only",
            "strategy_id": signal.strategy_id,
            "strategy_version": signal.strategy_version,
            "confidence": signal.confidence,
            "reason": signal.reason,
            "entry_price": signal.entry_reference,
            "invalidation_reference": signal.stop_reference,
            "target_reference": signal.target_reference,
            "regime": assessment.regime.value,
        }


manager = StrategyManager()
