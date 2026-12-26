"""Test guards: tests must never open a real network connection."""

import socket

import pytest


@pytest.fixture(autouse=True)
def _no_real_sockets(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("tests must not open real sockets")

    monkeypatch.setattr(socket.socket, "connect", refuse)
