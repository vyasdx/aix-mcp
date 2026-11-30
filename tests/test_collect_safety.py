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
    assert by["down.example"]["status"] == "red"
    assert by["down.example"]["reasons"][0].startswith("collection failed")
    assert by["host-01"]["status"] == "red"          # high finding: disk with no working path
    text = (tmp_path / "_status" / "status_latest.txt").read_text()
    assert text.startswith("AIX estate status") and "RED 2" in text
    log = [json.loads(x) for x in (tmp_path / "_logs" / "status.jsonl").read_text().splitlines()]
    assert log[-1]["red"] == 2 and "down.example" in log[-1]["red_hosts"]
