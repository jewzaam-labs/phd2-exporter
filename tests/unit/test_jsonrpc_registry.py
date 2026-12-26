"""Tests for the JSONRPC callback registry lifecycle."""

from unittest.mock import patch

import pytest

from phd2_exporter.jsonrpc import (
    callback_request_current_equipment,
    handle_jsonrpc_response,
    random_jrpc_request_id,
    request_current_equipment,
)
from phd2_exporter.state import PHD2State


def test_equipment_response_unregisters_callback():
    state = PHD2State()
    state.set_global_labels("h", 1)
    sock = type("S", (), {"sendall": lambda *_: None})()
    with (
        patch("phd2_exporter.jsonrpc.get_state", return_value=state),
        patch("phd2_exporter.jsonrpc.utility_set"),
    ):
        request_current_equipment(sock)
        (request_id,) = state.jrpc_callbacks
        handle_jsonrpc_response(
            {"jsonrpc": "2.0", "id": request_id, "result": {"camera": {}}}
        )
        assert state.jrpc_callbacks == {}


def test_error_response_unregisters_callback():
    state = PHD2State()
    state.set_global_labels("h", 1)
    with patch("phd2_exporter.jsonrpc.get_state", return_value=state):
        state.jrpc_callbacks[9] = callback_request_current_equipment
        with pytest.raises(KeyError):  # no "result" in an error response
            handle_jsonrpc_response({"jsonrpc": "2.0", "id": 9, "error": {}})
        assert 9 not in state.jrpc_callbacks


def test_request_id_exhaustion_raises_instead_of_spinning():
    state = PHD2State()
    state.jrpc_callbacks = dict.fromkeys(range(1, 50001), 0)
    with (
        patch("phd2_exporter.jsonrpc.get_state", return_value=state),
        pytest.raises(RuntimeError),
    ):
        random_jrpc_request_id()
    assert state.mutex.acquire(blocking=False)  # mutex was released
