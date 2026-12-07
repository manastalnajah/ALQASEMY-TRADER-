import math
import pandas as pd
from app.strategies.base_strategy import BaseStrategy
from app.indicators.moving_average import calculate_ema
from app.indicators.rsi import calculate_rsi
from app.indicators.adx import calculate_adx
from app.logging.logger import system_logger
from app.config import config


class GoldenSetupStrategy(BaseStrategy):
    def __init__(self):
        super().__init__(name="golden")
        self.ema_period = config.golden_ema_period
        self.rsi_period = config.golden_rsi_period
        self.adx_threshold = config.golden_adx_threshold
        self.max_ema_distance = config.golden_max_ema_distance

    def analyze(self, market_data: dict) -> dict:
        candles = market_data.get("candles", [])
        if len(candles) < self.ema_period + 10:
            return {"decision": "HOLD", "message": f"Not enough candles (Need {self.ema_period + 10})"}

        df = pd.DataFrame(candles)
        for col in ("close", "high", "low"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        if df[["close", "high", "low"]].isna().any().any():
            return {"decision": "HOLD", "message": "Invalid candle prices"}

        df["ema"] = calculate_ema(df, "close", self.ema_period)
        df["rsi"] = calculate_rsi(df, "close", self.rsi_period)
        adx_data = calculate_adx(df, self.rsi_period)
        df["adx"] = adx_data["ADX"]

        last = df.iloc[-1]
        prev = df.iloc[-2]
        price = float(last["close"])
        ema_value = float(last["ema"])
        current_rsi = float(last["rsi"])
        previous_rsi = float(prev["rsi"])
        adx_value = float(last["adx"])

        if not all(math.isfinite(value) for value in (price, ema_value, current_rsi, previous_rsi, adx_value)):
            return {"decision": "HOLD", "message": "Non-finite indicator value"}
        if ema_value <= 0:
            return {"decision": "HOLD", "message": "Invalid EMA value"}

        distance = abs(price - ema_value) / ema_value
        if distance > self.max_ema_distance:
            return {"decision": "HOLD", "message": f"Price over-extended ({distance:.2%} from EMA)"}

        trend_up = price > ema_value
        trend_down = price < ema_value
        strength_ok = adx_value > self.adx_threshold

        # Relaxed continuation confirmation: RSI no longer has to cross 50
        # on this exact candle; it must remain on the trend side and keep
        # moving in that direction. EMA, ADX and extension guards remain.
        buy_momentum = current_rsi > 50.0 and current_rsi >= previous_rsi
        sell_momentum = current_rsi < 50.0 and current_rsi <= previous_rsi

        if trend_up and strength_ok and buy_momentum:
            system_logger.info("GOLDEN SETUP: BUY Signal on %s", market_data.get("symbol"))
            return {"decision": "BUY", "message": "Trend continuation above EMA with rising RSI"}

        if trend_down and strength_ok and sell_momentum:
            system_logger.info("GOLDEN SETUP: SELL Signal on %s", market_data.get("symbol"))
            return {"decision": "SELL", "message": "Trend continuation below EMA with falling RSI"}

        reasons = []
        if not strength_ok:
            reasons.append(f"ADX={adx_value:.2f} <= {self.adx_threshold:.2f}")
        if trend_up and not buy_momentum:
            reasons.append(f"BUY momentum not confirmed (RSI {previous_rsi:.2f}->{current_rsi:.2f})")
        elif trend_down and not sell_momentum:
            reasons.append(f"SELL momentum not confirmed (RSI {previous_rsi:.2f}->{current_rsi:.2f})")
        if not trend_up and not trend_down:
            reasons.append("price equals EMA")
        return {"decision": "HOLD", "message": "; ".join(reasons) or "No valid trend continuation"}
