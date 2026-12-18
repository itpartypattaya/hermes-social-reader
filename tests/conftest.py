"""Shared test setup: the plugin's script and vendor directories on sys.path, and no network.

The no-network guard is research-sources' (tests/conftest.py at 9faa9c4, Copyright (c) 2026 Samuel Zhang, MIT).
"""

import ipaddress
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "social-reader"
for path in (SKILL / "vendor", SKILL / "scripts"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_getaddrinfo = socket.getaddrinfo


def _loopback(address) -> bool:
    if not isinstance(address, tuple):
        return True  # AF_UNIX path
    try:
        return ipaddress.ip_address(address[0]).is_loopback
    except ValueError:
        return False  # hostnames are not resolved; tests use literal 127.0.0.1


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests run offline: any connection off this machine fails the test (loopback is allowed)."""
    def connect(self, address):
        if not _loopback(address):
            raise AssertionError(f"test tried to open a network connection to {address!r}")
        return _connect(self, address)

    def connect_ex(self, address):
        if not _loopback(address):
            raise AssertionError(f"test tried to open a network connection to {address!r}")
        return _connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if host not in (None, "localhost") and not _loopback((host,)):
            raise AssertionError(f"test tried to resolve {host!r}")
        return _getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
