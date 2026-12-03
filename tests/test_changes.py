"""History rotation, retention and change detection (aix_changes)."""

import shutil
from datetime import datetime, timezone
from pathlib import Path

from aix_mcp.changes import host_changes
from aix_mcp.collect import prune_perf, rotate
from aix_mcp.records import parse_file, parse_text, read_header

DATA = Path(__file__).parent / "data"
CUR = DATA / "host-01_storage_20261120T101500Z.kh"
OLD = DATA / "history" / "host-01_storage_20261119T101500Z.kh"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


def _run(hdir: Path, ts: str) -> Path:
    p = hdir / f"host-01_storage_{ts}.kh"
    p.write_text(CUR.read_text(encoding="utf-8").replace("20261120T101500Z", ts),
                 encoding="utf-8")
    return p


def test_rotate_keeps_newest_and_thins_history(tmp_path):
    for ts in ("20261101T000000Z",                      # older than 14 days: deleted
               "20261117T080000Z", "20261117T200000Z",  # older than 24 h: newest of day kept
               "20261120T000000Z", "20261120T060000Z",  # last 24 h: all kept
               "20261120T101500Z"):                     # newest: stays current
        _run(tmp_path, ts)
    res = rotate(tmp_path, keep_days=14, now=NOW)
    assert [p.name for p in tmp_path.glob("*.kh")] == ["host-01_storage_20261120T101500Z.kh"]
    kept = sorted(p.name[16:32] for p in (tmp_path / "history").glob("*.kh"))
    assert kept == ["20261117T200000Z", "20261120T000000Z", "20261120T060000Z"]
    assert res == {"moved_to_history": 5, "history_removed": 2}
    # keep_days=0 keeps everything
    _run(tmp_path, "20261001T000000Z")
    assert rotate(tmp_path, keep_days=0, now=NOW)["history_removed"] == 0


def test_prune_perf(tmp_path):
    for d in ("261101", "261110", "261120"):
        (tmp_path / f"host-01_{d}.nmon.csv").write_text("x")
    assert prune_perf(tmp_path, 14, now=NOW) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "host-01_261110.nmon.csv", "host-01_261120.nmon.csv"]


def test_read_header_is_enough_for_identity():
    assert read_header(OLD).identity() == parse_file(OLD).identity()


def _changes(cur, history, since=24, perf=()):
    return host_changes(cur, history, list(perf), since, read_header, parse_file)


def test_changes_against_history():
    r = _changes(parse_file(CUR), [("20261119T101500Z", OLD)])
    assert r["baseline_at"] == "20261119T101500Z" and not r["partial_window"]
    got = {(c["change"], c["subject"]): (c["before"], c["after"]) for c in r["changes"]}
    assert got == {
        ("frame_move", "partition"): ("9105-42A 02SYN0002", "9105-42A 02SYN0001"),
        ("oslevel", "oslevel"): ("7300-03-02-2520", "7300-04-01-2546"),
        ("disk_resized", "disk hdisk1"): (51200, 102400),
        ("filesystem_resized", "filesystem /data01"): (81920, 102400),
    }


def test_move_and_move_back_inside_window(tmp_path):
    """Two LPM moves inside the window: the net difference is zero, both moves still show."""
    away = tmp_path / "host-01_storage_20261120T020000Z.kh"
    away.write_text(CUR.read_text(encoding="utf-8").replace("02SYN0001", "02SYN0009")
                    .replace("20261120T101500Z", "20261120T020000Z"), encoding="utf-8")
    base = tmp_path / "host-01_storage_20261119T090000Z.kh"
    base.write_text(CUR.read_text(encoding="utf-8").replace("20261120T101500Z", "20261119T090000Z"),
                    encoding="utf-8")
    r = _changes(parse_file(CUR), [("20261119T090000Z", base), ("20261120T020000Z", away)])
    moves = [(c["before"].split()[1], c["after"].split()[1]) for c in r["changes"]
             if c["change"] == "frame_move"]
    assert moves == [("02SYN0001", "02SYN0009"), ("02SYN0009", "02SYN0001")]


def test_no_history_is_unknown_and_short_history_is_partial():
    assert _changes(parse_file(CUR), [])["baseline_at"] is None
    r = _changes(parse_file(CUR), [("20261119T101500Z", OLD)], since=48)  # history is only 24 h
    assert r["partial_window"] and r["baseline_at"] == "20261119T101500Z"


def test_disks_match_by_pvid_then_name():
    text = CUR.read_text(encoding="utf-8")
    renamed = parse_text(text.replace("D|hdisk1|", "D|hdisk7|")
                         .replace("20261120T101500Z", "20261121T101500Z"))
    base = parse_file(CUR)
    from aix_mcp.changes import capacity_changes
    assert capacity_changes(base, renamed) == []  # same PVID, new name: not a new disk
    gone = parse_text("\n".join(ln for ln in text.splitlines() if not ln.startswith("D|hdisk2|")))
    assert [(c["change"], c["subject"]) for c in capacity_changes(base, gone)] == [
        ("disk_removed", "disk hdisk2")]


def test_perf_changes_day_over_day():
    days = [{"date": "2026-11-18", "entitled": 1.0, "virtual_cpus": 2, "memory_mb": 16384},
            {"date": "2026-11-19", "entitled": 1.0, "virtual_cpus": 2, "memory_mb": 16384},
            {"date": "2026-11-20", "entitled": 1.5, "virtual_cpus": 3, "memory_mb": 16384}]
    r = _changes(parse_file(CUR), [], perf=days)
    assert [(c["change"], c["before"], c["after"]) for c in r["changes"]] == [
        ("entitled", 1.0, 1.5), ("virtual_cpus", 2, 3)]


def test_loader_ignores_history(tmp_path):
    from aix_mcp.records import history_index, load_dir
    shutil.copy(CUR, tmp_path)
    (tmp_path / "history").mkdir()
    shutil.copy(OLD, tmp_path / "history")
    assert load_dir(tmp_path)["host-01"].collected_at == "20261120T101500Z"
    assert [ts for ts, _ in history_index(tmp_path)["host-01"]] == ["20261119T101500Z"]


FW = ("H|firmware_permanent|FW1110.20 (NL1110_080)\nH|firmware_temporary|FW1110.20 (NL1110_080)\n"
      "H|firmware_booted|temporary\nH|firmware|FW1110.20 (NL1110_080)\n")


def _with(text: str, extra: str, source: str):
    head, _, rest = text.partition("H|commands_not_found|")
    return parse_text(head + extra + "H|commands_not_found|" + rest, source=source)


def test_firmware_and_microcode_changes():
    base_txt = CUR.read_text(encoding="utf-8").replace("20261120T101500Z", "20261119T101500Z")
    base = _with(base_txt, FW + "U|fcs9|7710322577107501.03150150505\n", "base")
    cur = _with(CUR.read_text(encoding="utf-8"),
                FW.replace("FW1110.20 (NL1110_080)", "FW1110.30 (NL1110_090)")
                + "U|fcs9|7710322577107501.03150150506\n", "cur")
    assert cur.identity()["firmware"] == "FW1110.30 (NL1110_090)"
    r = host_changes(cur, [("20261119T101500Z", OLD)], [], 24, read_header, lambda p: base)
    fw = [c for c in r["changes"] if c["category"] == "firmware"]
    assert {c["change"] for c in fw} == {"firmware", "microcode"}
    sysfw = next(c for c in fw if c["change"] == "firmware")
    assert sysfw["before"] == "FW1110.20 (NL1110_080)" and "update on this frame" in sysfw["summary"]
    mc = next(c for c in fw if c["change"] == "microcode")
    assert mc["subject"] == "fcs9" and mc["after"].endswith("506")


def test_firmware_not_accepted_finding():
    from aix_mcp.findings import firmware_findings
    col = _with(CUR.read_text(encoding="utf-8"),
                FW.replace("H|firmware_temporary|FW1110.20 (NL1110_080)",
                           "H|firmware_temporary|FW1110.30 (NL1110_090)"), "x")
    f = firmware_findings(col)
    assert [x["id"] for x in f] == ["firmware_not_accepted"] and f[0]["severity"] == "low"
    assert firmware_findings(_with(CUR.read_text(encoding="utf-8"), FW, "y")) == []
    assert firmware_findings(parse_file(CUR)) == []   # collector before 0.4: no firmware lines
