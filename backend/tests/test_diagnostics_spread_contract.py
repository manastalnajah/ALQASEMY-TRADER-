from pathlib import Path


def test_historical_rejection_diagnostics_report_pip_normalized_spread_gate():
    source = (Path(__file__).parents[1] / "scripts" / "diagnose_signal_rejections.py").read_text(
        encoding="utf-8"
    )
    assert "max_spread_pips=float(config.max_spread_pips)" in source
    assert '"max_spread_pips": float(config.max_spread_pips)' in source
    assert "MAX_SPREAD_PIPS=" in source
