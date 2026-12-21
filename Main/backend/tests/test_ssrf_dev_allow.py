"""SSRF_DEV_ALLOW_NETS: a development-only exception to the fetch guard.

Some local proxies answer every DNS lookup with a placeholder address (the
"fake-IP" mode of Clash, sing-box and Surge uses 198.18.0.0/15) and map it back
to the real host when the connection is made. The guard rightly treats that
range as non-routable, so on such a machine every fetch is refused. The setting
names ranges to let through. It must do nothing in production, and it must never
open the addresses an attacker actually wants.
"""
from unittest import mock

import pytest
from django.test import override_settings

from datascraper import ssrf_guard

PLACEHOLDER = "198.18.0.67"
URL = "https://finance.yahoo.com/quote/AAPL/"


@pytest.fixture
def resolves_to_placeholder():
    with mock.patch.object(ssrf_guard, "_resolve_ips", return_value=[PLACEHOLDER]):
        yield


def test_the_placeholder_range_is_refused_when_nothing_is_set(monkeypatch, resolves_to_placeholder):
    monkeypatch.delenv("SSRF_DEV_ALLOW_NETS", raising=False)
    with override_settings(DEBUG=True):
        assert ssrf_guard._is_blocked_ip(PLACEHOLDER)
        with pytest.raises(ssrf_guard.UnsafeURLError):
            ssrf_guard.validate_fetch_url(URL)


def test_a_named_range_is_let_through_in_debug(monkeypatch, resolves_to_placeholder):
    monkeypatch.setenv("SSRF_DEV_ALLOW_NETS", "198.18.0.0/15")
    with override_settings(DEBUG=True):
        assert not ssrf_guard._is_blocked_ip(PLACEHOLDER)
        assert ssrf_guard.validate_fetch_url(URL) == URL


def test_the_setting_does_nothing_when_debug_is_off(monkeypatch, resolves_to_placeholder):
    monkeypatch.setenv("SSRF_DEV_ALLOW_NETS", "198.18.0.0/15")
    with override_settings(DEBUG=False):
        assert ssrf_guard._is_blocked_ip(PLACEHOLDER)
        with pytest.raises(ssrf_guard.UnsafeURLError):
            ssrf_guard.validate_fetch_url(URL)


@pytest.mark.parametrize("address", [
    "127.0.0.1",        # loopback
    "::1",              # loopback, IPv6
    "169.254.169.254",  # cloud metadata (link-local)
    "fe80::1",          # link-local, IPv6
    "0.0.0.0",          # unspecified
    "224.0.0.1",        # multicast
    "::ffff:127.0.0.1", # loopback written as IPv4-mapped IPv6
])
def test_no_value_opens_loopback_metadata_or_multicast(monkeypatch, address):
    monkeypatch.setenv("SSRF_DEV_ALLOW_NETS", "0.0.0.0/0,::/0")
    with override_settings(DEBUG=True):
        assert ssrf_guard._is_blocked_ip(address)


@pytest.mark.parametrize("address", ["10.0.0.5", "192.168.1.1", "100.64.0.1", "198.20.0.1"])
def test_addresses_outside_the_named_range_stay_refused(monkeypatch, address):
    monkeypatch.setenv("SSRF_DEV_ALLOW_NETS", "198.18.0.0/15")
    with override_settings(DEBUG=True):
        # 198.20.0.1 is public and was never blocked; the other three must stay so.
        assert ssrf_guard._is_blocked_ip(address) == (address != "198.20.0.1")


def test_a_malformed_value_allows_nothing(monkeypatch):
    monkeypatch.setenv("SSRF_DEV_ALLOW_NETS", "198.18.0.0/15, not-a-network")
    with override_settings(DEBUG=True):
        assert ssrf_guard._is_blocked_ip(PLACEHOLDER)
