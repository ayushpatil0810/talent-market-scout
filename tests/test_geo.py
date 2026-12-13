import pytest

from app.analysis.geo import is_countrywide_location, resolve_country_and_currency


@pytest.mark.parametrize(("location", "expected"), [
    ("Pune Maharashtra", ("in", "INR")), ("Bengaluru", ("in", "INR")),
    ("Remote London", ("gb", "GBP")), ("London, Ontario", ("ca", "CAD")),
    ("Austin, Texas", ("us", "USD")), ("München", ("de", "EUR")),
    ("Sydney", ("au", "AUD")), ("Singapore", ("sg", "SGD")),
])
def test_known_geography_replaces_stale_country_and_currency(location, expected):
    assert resolve_country_and_currency(location, "mx", "MXN", None) == expected


def test_resolver_keeps_explicit_currency_and_accepts_model_country_for_unmapped_city():
    assert resolve_country_and_currency("Pune", "us", "USD", "EUR") == ("in", "EUR")
    assert resolve_country_and_currency("Reading", "gb", "USD", None) == ("gb", "GBP")


def test_countrywide_query_is_distinct_from_a_regional_query():
    assert is_countrywide_location("All India", "in")
    assert is_countrywide_location("Country-wide (GB)", "gb")
    assert not is_countrywide_location("England", "gb")
