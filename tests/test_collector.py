import time

from mission_control.checks import FAIL, OK, WARN, Result, _unix
from mission_control.collector import Collector
from mission_control.store import Store

PROJECT = {"id": "p", "name": "Proj"}


def make(tmp_path):
    sent = []
    c = Collector({"projects": []}, Store(tmp_path / "t.db"), notify=lambda t: sent.append(t) or True)
    return c, sent


def test_one_blip_is_not_a_problem(tmp_path):
    c, sent = make(tmp_path)
    c.record(PROJECT, "p:x", "X", Result(FAIL, "down"), confirm=2)
    c.record(PROJECT, "p:x", "X", Result(OK, "up"), confirm=2)
    assert c.store.problems(0) == [] and sent == []


def test_fail_twice_opens_and_pings_once_then_resolves(tmp_path):
    c, sent = make(tmp_path)
    for _ in range(4):
        c.record(PROJECT, "p:x", "X", Result(FAIL, "down"), confirm=2)
    assert len(sent) == 1 and "down" in sent[0]
    c.record(PROJECT, "p:x", "X", Result(OK, "up"), confirm=2)
    assert len(sent) == 2 and sent[1].startswith("✅")
    assert c.store.problems(0)[0]["resolved"] is not None


def test_warning_is_quiet_until_it_becomes_a_failure(tmp_path):
    c, sent = make(tmp_path)
    for _ in range(3):
        c.record(PROJECT, "p:x", "X", Result(WARN, "slow"), confirm=2)
    assert sent == [] and c.store.problems(0)[0]["severity"] == WARN
    c.record(PROJECT, "p:x", "X", Result(FAIL, "down"), confirm=2)
    assert len(sent) == 1 and c.store.problems(0)[0]["severity"] == FAIL
    c.record(PROJECT, "p:x", "X", Result(OK, "up"), confirm=2)
    assert len(sent) == 2


def test_resolving_a_quiet_warning_sends_nothing(tmp_path):
    c, sent = make(tmp_path)
    for _ in range(2):
        c.record(PROJECT, "p:x", "X", Result(WARN, "slow"), confirm=2)
    c.record(PROJECT, "p:x", "X", Result(OK, "fine"), confirm=2)
    assert sent == []


def test_systemd_timestamp_parsing():
    ts = _unix("Sun 2026-12-06 12:30:03 CET")
    assert time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) == "2026-12-06 12:30:03"
    assert _unix("n/a") is None and _unix("") is None


def test_provider_forgets_checks_it_no_longer_reports(tmp_path):
    c, _ = make(tmp_path)
    proj = {"id": "p", "name": "Proj", "checks": [{"type": "http", "label": "Site"}]}
    for cid in ("p:Site", "p:Old check", "p:Kept"):
        c.store.save_result(cid, "p", cid, OK, "", {}, time.time())
    c._run_provider(proj, lambda ctx, project: ([], [("Kept", Result(OK, "fine"))]))
    assert {r["check_id"] for r in c.store.results()} == {"p:Site", "p:Kept", "p:data"}
