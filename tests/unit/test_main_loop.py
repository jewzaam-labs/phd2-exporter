"""Tests for the exporter socket loop and CLI parsing (fake sockets only)."""

import json
import sys
from unittest.mock import patch

import pytest

from phd2_exporter import main as main_mod
from phd2_exporter.state import PHD2State


class _Stop(BaseException):
    """Ends the infinite loop; not an Exception so the loop cannot swallow it."""


class FakeSocket:
    """Context-manager socket returning scripted recv chunks."""

    def __init__(self, chunks, connect_error=None):
        self.chunks = list(chunks)
        self.connect_error = connect_error
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def connect(self, _addr):
        if self.connect_error:
            raise self.connect_error

    def setblocking(self, flag):
        pass

    def settimeout(self, t):
        pass

    def recv(self, _n):
        if not self.chunks:
            raise _Stop
        return self.chunks.pop(0)

    def sendall(self, data):
        self.sent.append(data)


def _run(fake, state=None):
    state = state or PHD2State()
    events, responses, incs = [], [], []

    def sleep(_):
        raise _Stop

    with (
        patch.object(main_mod.socket, "socket", return_value=fake),
        patch.object(main_mod.time, "sleep", sleep),
        patch.object(main_mod, "get_state", return_value=state),
        patch.object(main_mod, "handle_event", lambda _s, d: events.append(d)),
        patch.object(main_mod, "handle_jsonrpc_response", responses.append),
        patch.object(main_mod, "utility_inc", lambda n, _labels: incs.append(n)),
        pytest.raises(_Stop),
    ):
        main_mod.run_exporter_loop("h", 1)
    return events, responses, incs, state


def test_line_split_across_recv_chunks():
    line = json.dumps({"Event": "GuideStep", "dx": 1}).encode() + b"\r\n"
    events, _, incs, _ = _run(FakeSocket([line[:7], line[7:]]))
    assert events == [{"Event": "GuideStep", "dx": 1}]
    assert "phd2_error" not in incs


def test_multibyte_char_split_across_chunks():
    line = json.dumps({"Event": "Version", "Host": "hé"}, ensure_ascii=False)
    raw = line.encode() + b"\r\n"
    cut = raw.index("é".encode()) + 1
    events, _, incs, _ = _run(FakeSocket([raw[:cut], raw[cut:]]))
    assert len(events) == 1
    assert "phd2_error" not in incs


def test_malformed_line_does_not_drop_following_lines(capsys):
    good = json.dumps({"Event": "GuideStep"}).encode()
    events, _, incs, _ = _run(FakeSocket([b"{bad\r\n" + good + b"\r\n"]))
    assert events == [{"Event": "GuideStep"}]
    assert incs.count("phd2_error") == 1
    out = capsys.readouterr().out
    assert "JSONDecodeError" in out
    assert "{bad" in out


def test_handler_error_does_not_drop_connection():
    _, responses, incs, _ = _run(
        FakeSocket([b"5\r\n" + b'{"jsonrpc":"2.0","id":1,"result":1}\r\n'])
    )
    assert responses == [{"jsonrpc": "2.0", "id": 1, "result": 1}]
    assert incs.count("phd2_error") == 1


def test_callbacks_cleared_on_connect():
    state = PHD2State()
    state.jrpc_callbacks[5] = lambda _d: None
    _run(FakeSocket([]), state)
    assert state.jrpc_callbacks == {}


def test_connection_refused_is_quiet_on_every_platform(capsys):
    err = ConnectionRefusedError(111, "refused")
    _run(FakeSocket([], connect_error=err))
    out = capsys.readouterr().out
    assert "Retrying silently" in out
    assert "socket.error" not in out


def test_negative_rms_samples_rejected(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["phd2-exporter", "--rms_samples", "-1"])
    with pytest.raises(SystemExit) as exc:
        main_mod.parse_args()
    assert exc.value.code == 2
    assert "rms_samples" in capsys.readouterr().err


def test_parse_args_values(monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["phd2-exporter", "--rms_samples", "20", "--port", "1234"]
    )
    args = main_mod.parse_args()
    assert args["rms_samples"] == 20
    assert args["port"] == 1234


def test_main_wires_config(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["phd2-exporter", "--rms_samples", "7"])
    state = PHD2State()
    with (
        patch.object(main_mod, "get_state", return_value=state),
        patch.object(main_mod.metrics_utility, "metrics") as metrics,
        patch.object(main_mod, "run_exporter_loop") as loop,
    ):
        assert main_mod.main() == 0
    metrics.assert_called_once_with(9753)
    loop.assert_called_once_with("127.0.0.1", 4400)
    assert state.phd_rms_samples == 7


def test_oversize_line_tail_is_discarded_not_parsed():
    good = json.dumps({"Event": "GuideStep"}).encode()
    # cap hit on the first chunk; the rest of that line, with the terminator
    # split across chunks, must be skipped, then parsing resumes
    chunks = [b"x" * 40, b"y" * 10 + b"\r", b"\n" + good + b"\r\n"]
    with patch.object(main_mod, "MAX_LINE_BYTES", 30):
        events, _, incs, _ = _run(FakeSocket(chunks))
    assert events == [{"Event": "GuideStep"}]
    assert incs.count("phd2_error") == 1
