import pytest

from app.services.symbol_profile import validate_iana_timezone


@pytest.mark.parametrize("zone", ["Etc/UTC", "Europe/London", "Europe/Athens", "America/New_York"])
def test_valid_iana_broker_timezones_are_accepted(zone):
    assert validate_iana_timezone(zone) == zone


def test_blank_timezone_remains_unconfigured_for_non_ea_clients():
    assert validate_iana_timezone("") == ""


def test_invalid_fixed_offset_string_is_rejected():
    with pytest.raises(ValueError, match="Invalid IANA broker timezone"):
        validate_iana_timezone("GMT+2")
