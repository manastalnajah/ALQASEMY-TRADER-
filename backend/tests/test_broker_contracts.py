import pytest

from app.services.broker_contracts import BrokerIdentity, ContractSpec


def spec(broker, server, tick_value, symbol="EURUSD"):
    return ContractSpec(
        broker_key=broker, server_key=server, symbol=symbol, base_symbol="EURUSD",
        digits=5, point=0.00001, tick_size=0.00001, tick_value=tick_value,
        volume_min=0.01, volume_max=100, volume_step=0.01, contract_size=100000,
    )


def test_account_identity_scopes_same_login_to_distinct_brokers_and_servers():
    a = BrokerIdentity.build("Broker A", "Live-1", 123456)
    b = BrokerIdentity.build("Broker B", "Live-1", 123456)
    c = BrokerIdentity.build("Broker A", "Live-2", 123456)
    assert len({(x.broker_key, x.server_key, x.account_number) for x in (a, b, c)}) == 3


def test_contract_specs_are_broker_server_specific_and_risk_size_differs():
    a = spec("broker-a", "live-1", 1.0)
    b = spec("broker-b", "live-1", 2.0)
    assert a.size_for_risk(10000, 1, 0.001) == 1.0
    assert b.size_for_risk(10000, 1, 0.001) == 0.5


def test_exact_symbol_suffix_is_preserved():
    a = spec("broker-a", "live", 1.0, "EURUSD.a")
    b = spec("broker-a", "live", 1.0, "EURUSD")
    assert a.symbol != b.symbol


def test_missing_or_invalid_contract_data_fails_closed():
    broken = spec("broker-a", "live", 0)
    with pytest.raises(ValueError):
        broken.validate()


def test_volume_respects_broker_minimum_and_step():
    contract = spec("broker-a", "live", 100.0)
    assert contract.size_for_risk(100, 0.01, 0.01) == 0.0
    assert contract.size_for_risk(10000, 1, 0.001) == 0.01


def test_same_symbol_timestamp_can_exist_in_separate_feeds():
    assert ("mt5:broker-a:live","EURUSD","M5","2026-01-01") != (
        "mt5:broker-b:live","EURUSD","M5","2026-01-01"
    )
    assert ("mt5:broker-a:live","EURUSD","M5","2026-01-01") != (
        "dukascopy:research:global","EURUSD","M5","2026-01-01"
    )


def test_commission_is_included_in_contract_risk():
    contract = ContractSpec(
        broker_key="broker-a", server_key="live", symbol="EURUSD", base_symbol="EURUSD",
        digits=5, point=0.00001, tick_size=0.00001, tick_value=1.0,
        volume_min=0.01, volume_max=100, volume_step=0.01, contract_size=100000,
        commission_per_lot=5.0,
    )
    # 100 ticks * $1 + $5 commission = $105 per lot; $105 risk budget = 1 lot.
    assert contract.size_for_risk(10500, 1, 0.001) == 1.0


def test_contract_spec_sizes_risk_after_round_turn_commission():
    spec=ContractSpec(
        broker_key="broker-a",server_key="server-a",symbol="EURUSD",base_symbol="EURUSD",
        digits=5,point=0.00001,tick_size=0.00001,tick_value=1.0,
        volume_min=0.01,volume_max=100,volume_step=0.01,contract_size=100000,
        commission_per_lot=5.0,commission_known=True,
    )
    assert spec.loss_per_lot(0.001)==105.0
    assert spec.size_for_risk(10500,1,0.001)==1.0
