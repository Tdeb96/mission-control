"""Acknowledging a warning: quiet while it says the same thing; back when it changes, worsens or clears."""
from mission_control.checks import FAIL, OK, WARN, Result
from mission_control.collector import Collector, ack_signature
from mission_control.store import Store

PROJECT = {"id": "trading", "name": "Memebox", "checks": []}


def make(tmp_path):
    sent = []
    c = Collector({"projects": [PROJECT], "groups": []}, Store(tmp_path / "t.db"), notify=lambda t: sent.append(t) or True)
    return c, sent


def test_signature_ignores_numbers():
    assert ack_signature("csv import 7 days ago") == ack_signature("csv import 8 days ago")
    assert ack_signature("2 critical — Regime alarm") != ack_signature("2 critical — Parity problem")


def test_ack_holds_until_change_worse_or_clear(tmp_path):
    c, sent = make(tmp_path)
    warn = Result(WARN, "2 critical, 1 warnings — Regime alarm")
    for _ in range(2):
        c.record(PROJECT, "trading:alerts", "Alerts", warn, confirm=2)
    assert c.store.open_problem("trading:alerts")
    c.acknowledge("trading:alerts")
    assert not c.store.open_problem("trading:alerts")
    c.record(PROJECT, "trading:alerts", "Alerts", Result(WARN, "3 critical, 1 warnings — Regime alarm"), confirm=2)
    assert not c.store.open_problem("trading:alerts")            # same alarm, other count: still quiet
    c.record(PROJECT, "trading:alerts", "Alerts", Result(WARN, "1 critical — Parity problem came back"), confirm=1)
    assert c.store.open_problem("trading:alerts")                # a different alarm: back
    c.acknowledge("trading:alerts")
    c.record(PROJECT, "trading:alerts", "Alerts", Result(FAIL, "1 critical — Parity problem came back"), confirm=1)
    assert c.store.open_problem("trading:alerts") and sent        # worse: back, and alerted
    c.acknowledge("trading:alerts")
    c.record(PROJECT, "trading:alerts", "Alerts", Result(OK, "fine"), confirm=1)
    assert "trading:alerts" not in c.acks()                      # cleared: the acknowledgement ends
