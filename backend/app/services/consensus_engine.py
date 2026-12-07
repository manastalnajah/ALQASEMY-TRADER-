"""Fail-closed core-layer consensus with two non-conflicting confirmation layers."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Iterable, Mapping

REQUIRED_LAYERS = ("regime", "structure", "momentum", "entry", "quant")
CORE_LAYERS = ("regime", "structure", "entry")
OPTIONAL_LAYERS = ("momentum", "quant")
DIRECTIONS = {"BUY", "SELL", "HOLD"}

@dataclass(frozen=True)
class StrategyVote:
    layer: str
    direction: str
    symbol: str
    timeframe: str
    snapshot_id: str
    candle_time: str
    ready: bool
    reason: str = ""
    order_type: str | None = None
    entry_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None

@dataclass(frozen=True)
class ConsensusResult:
    approved: bool
    direction: str
    reason: str
    snapshot_id: str | None
    votes: tuple[StrategyVote, ...]

def _normalize_vote(raw: StrategyVote | Mapping) -> StrategyVote | None:
    if isinstance(raw, StrategyVote):
        return raw
    if not isinstance(raw, Mapping):
        return None
    try:
        return StrategyVote(
            layer=str(raw.get("layer", "")).strip().lower(),
            direction=str(raw.get("direction", "HOLD")).strip().upper(),
            symbol=str(raw.get("symbol", "")).strip().upper(),
            timeframe=str(raw.get("timeframe", "")).strip().upper(),
            snapshot_id=str(raw.get("snapshot_id", "")).strip(),
            candle_time=str(raw.get("candle_time", "")).strip(),
            ready=raw.get("ready") is True,
            reason=str(raw.get("reason", "")),
            order_type=raw.get("order_type"),
            entry_price=raw.get("entry_price"),
            stop_loss=raw.get("stop_loss"),
            take_profit=raw.get("take_profit"),
        )
    except (TypeError, ValueError):
        return None

def evaluate_consensus(votes: Iterable[StrategyVote | Mapping]) -> ConsensusResult:
    """Require regime, structure and entry agreement; momentum/quant may abstain.

    Every layer must still be present and belong to the same closed-candle
    snapshot. Any ready directional vote that opposes the core direction vetoes.
    """
    normalized = tuple(v for item in votes if (v := _normalize_vote(item)) is not None)
    by_layer: dict[str, StrategyVote] = {}
    for vote in normalized:
        if vote.layer in by_layer:
            return ConsensusResult(False, "HOLD", f"duplicate_vote:{vote.layer}", None, normalized)
        by_layer[vote.layer] = vote
    missing = [layer for layer in REQUIRED_LAYERS if layer not in by_layer]
    if missing:
        return ConsensusResult(False, "HOLD", "missing_layers:" + ",".join(missing), None, normalized)

    ordered = tuple(by_layer[layer] for layer in REQUIRED_LAYERS)
    identity = {(v.symbol, v.timeframe, v.snapshot_id, v.candle_time) for v in ordered}
    if len(identity) != 1 or any(not all((v.symbol, v.timeframe, v.snapshot_id, v.candle_time)) for v in ordered):
        return ConsensusResult(False, "HOLD", "snapshot_mismatch_or_incomplete", None, ordered)
    if any(v.direction not in DIRECTIONS for v in ordered):
        return ConsensusResult(False, "HOLD", "invalid_direction", None, ordered)

    core = tuple(by_layer[layer] for layer in CORE_LAYERS)
    if any(not vote.ready for vote in core):
        return ConsensusResult(False, "HOLD", "layer_not_ready", None, ordered)
    if any(vote.direction == "HOLD" for vote in core):
        return ConsensusResult(False, "HOLD", "abstention_veto", None, ordered)

    core_directions = {vote.direction for vote in core}
    if len(core_directions) != 1:
        return ConsensusResult(False, "HOLD", "direction_conflict", None, ordered)
    direction = next(iter(core_directions))

    for layer in OPTIONAL_LAYERS:
        vote = by_layer[layer]
        # An unavailable optional confirmation is an abstention, not an entry
        # approval. A directional vote is considered only when it is ready.
        if not vote.ready:
            if vote.direction != "HOLD":
                return ConsensusResult(False, "HOLD", f"unready_directional_vote:{layer}", None, ordered)
            continue
        if vote.direction not in {"BUY", "SELL", "HOLD"}:
            return ConsensusResult(False, "HOLD", "invalid_direction", None, ordered)
        if vote.direction in {"BUY", "SELL"} and vote.direction != direction:
            return ConsensusResult(False, "HOLD", "direction_conflict", None, ordered)

    return ConsensusResult(True, direction, "core_layers_agree_optional_non_conflicting",
                           ordered[0].snapshot_id, ordered)
