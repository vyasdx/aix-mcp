"""Slow and hung hosts: timeouts, fail-fast, back-off, run lock, logs and status."""

import json
import sys
import time
from pathlib import Path

import pytest

from aix_mcp import collect as C
from aix_mcp.collect import CollectLocked, SshConfig, collect

FAKE = [sys.executable, str(Path(__file__).parent / "fake_ssh.py")]


def _log(ev):
    return [json.loads(x) for x in (ev / "_logs" / "collect.jsonl").read_text().splitlines()]


def test_hung_host_times_out_and_is_not_asked_again(tmp_path):
    cfg = SshConfig(ssh=FAKE, verb_timeout=2)
    t0 = time.monotonic()
    (r,) = collect(cfg, ["hang.example"], tmp_path)
    assert time.monotonic() - t0 < 20
    assert r["status"] == "failed" and "rc=124" in r["errors"][0]
    assert len(r["errors"]) == 1 and "no further requests" in r["stopped"]


def test_fail_fast_after_storage_hangs(tmp_path):
    cfg = SshConfig(ssh=FAKE, verb_timeout=2)
    (r,) = collect(cfg, ["slowstore.example"], tmp_path)
    assert r["host"] == "host-01" and r["status"] == "failed"
    assert r["errors"] == ["storage: rc=124 timeout after 2s"]   # perf was never asked
    assert r["perf_days"] == []


def test_host_budget_caps_total_time(tmp_path):
    cfg = SshConfig(ssh=FAKE, verb_timeout=30, host_budget=3)
    t0 = time.monotonic()
    (r,) = collect(cfg, ["slowstore.example"], tmp_path)
    assert time.monotonic() - t0 < 20 and r["status"] == "failed"


def test_backoff_skips_failing_host_in_scheduled_runs(tmp_path):
    cfg = SshConfig(ssh=FAKE, verb_timeout=5)
    first = collect(cfg, ["host-01.example", "down.example"], tmp_path, parallel=2)
    assert [r["status"] for r in first] == ["partial", "failed"]
    second = collect(cfg, ["host-01.example", "down.example"], tmp_path, parallel=2)
    assert [r["status"] for r in second] == ["partial", "skipped"]
    assert "backed off after 1 failed runs" in second[1]["stopped"]
    # an engineer refreshing that one host is never blocked by the back-off
    (manual,) = collect(cfg, ["down.example"], tmp_path)
    assert manual["status"] == "failed"
    state = C.load_state(tmp_path)
    assert state["down.example"]["fails"] == 2
    assert state["host-01.example"]["fails"] == 0 and state["host-01.example"]["last_ok"]


def test_lock_stops_overlapping_runs(tmp_path):
    cfg = SshConfig(ssh=FAKE, verb_timeout=5)
    with C._Lock(tmp_path, "other-run"):
        with pytest.raises(CollectLocked, match="in progress"):
            collect(cfg, ["host-01.example", "down.example"], tmp_path)
        (r,) = collect(cfg, ["host-01.example"], tmp_path)   # single-host refresh still works
        assert r["host"] == "host-01"
    assert not (tmp_path / "_state" / "collect.lock").exists()


def test_run_log_and_status(tmp_path):
    cfg = SshConfig(ssh=FAKE, verb_timeout=5)
    collect(cfg, ["host-01.example", "down.example"], tmp_path, parallel=2)
    rows = _log(tmp_path)
    run = rows[0]
    assert run["event"] == "collect_run" and "@" in run["by"]
    assert run["counts"] == {"ok": 0, "partial": 1, "failed": 1, "skipped": 0}
    hosts = {r["target"]: r for r in rows[1:]}
    assert hosts["host-01.example"]["storage"].endswith(".kh")
    assert hosts["down.example"]["status"] == "failed"

    status = json.loads((tmp_path / "_status" / "status_latest.json").read_text())
    by = {h["host"]: h for h in status["hosts"]}
    down, h1 = by["down.example"], by["host-01"]
    # unreachable host: a collection problem, and its health is unknown (not healthy)
    assert down["collection"]["status"] == "red"
    assert down["collection"]["reasons"][0].startswith("collection failed")
    assert down["health"]["status"] == "unknown"
    # host-01 was collected but its data is old (fixture) and partial: collection red,
    # health unknown with the last known high finding kept in the reasons
    assert h1["collection"]["status"] == "red"
    assert h1["health"]["status"] == "unknown" and h1["health"]["high"] == 1
    col = (tmp_path / "_status" / "collection_latest.txt").read_text()
    hea = (tmp_path / "_status" / "health_latest.txt").read_text()
    assert col.startswith("Collection status") and "RED 2" in col
    assert hea.startswith("Host health") and "UNKNOWN 2" in hea
    log = [json.loads(x) for x in (tmp_path / "_logs" / "status.jsonl").read_text().splitlines()]
    assert log[-1]["collection"]["red"] == 2 and "down.example" in log[-1]["collection_red"]
    assert set(log[-1]["health_unknown"]) == {"down.example", "host-01"}


def test_views_are_independent():
    """Collection problems never change health, and findings never change collection."""
    from datetime import datetime, timezone

    from aix_mcp.records import load_dir
    from aix_mcp.status import compute
    data = Path(__file__).parent / "data"
    hosts = load_dir(data)
    now = datetime.strptime(hosts["host-01"].collected_at, "%Y%m%dT%H%M%SZ").replace(
        tzinfo=timezone.utc)
    ok = {"x": {"host": "host-01", "last_status": "ok", "last_attempt": "t"}}
    failed = {"x": {"host": "host-01", "last_status": "failed", "fails": 1,
                    "last_attempt": "t", "last_error": "version: rc=124 timeout after 10s"}}
    a = {r["host"]: r for r in compute(hosts, {}, ok, now=now)}["host-01"]
    b = {r["host"]: r for r in compute(hosts, {}, failed, now=now)}["host-01"]
    assert a["health"]["status"] == b["health"]["status"] == "red"   # same findings
    assert b["collection"]["status"] == "red" and a["collection"]["status"] != "red"
    assert "latest collection failed" in b["health"]["reasons"][-1]
    # a fully collected host whose data shows a dead disk path: collection fine, health red
    vios = {r["host"]: r for r in compute(hosts, {}, {}, now=now)}["vios-01"]
    assert vios["collection"]["status"] in ("green", "amber")
    assert vios["health"]["status"] == "amber"
