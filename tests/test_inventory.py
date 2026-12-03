"""Daily inventory (aix_inventory, `aix-mcp inventory`) on the synthetic demo estate."""

import csv
import importlib.util
import io
from datetime import datetime, timezone
from pathlib import Path

from aix_mcp.cli import main
from aix_mcp.inventory import (
    build_inventory,
    frame_names,
    mapped_without_evidence,
    to_csv,
)
from aix_mcp.server import Evidence

GEN = Path(__file__).parents[1] / "examples" / "make_demo_estate.py"


def _estate(tmp_path: Path) -> Path:
    spec = importlib.util.spec_from_file_location("make_demo_estate", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.build(tmp_path, 7, datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc))
    return tmp_path


def _rows(d: Path, since: float = 24):
    ev = Evidence(d)
    return ev, build_inventory(ev.hosts(), ev.history, lambda p: ev.older_run(p, True),
                               ev.perf_days(None, 92), since, frame_names(d))


def test_inventory_rows_and_changes(tmp_path):
    d = _estate(tmp_path)
    (d / "frame_names.csv").write_text("# serial,name\n02SYN0001,frame-a\n", encoding="utf-8")
    ev, rows = _rows(d)
    by = {r["host"]: r for r in rows}
    assert list(by) == ["host-01", "host-02", "host-03", "vios-01", "vios-02"]

    h1 = by["host-01"]
    assert h1["frame_name"] == "frame-a" and h1["vios"] == "vios-01, vios-02"
    got = {c["field"]: (c["before"], c["after"]) for c in h1["changes"]}
    assert got["machine_serial"] == ("02SYN0002", "02SYN0001")
    assert set(got) >= {"oslevel", "firmware"}
    assert "vios" not in got  # the old frame's VIOS are not in the evidence: unknown

    assert {c["field"]: (c["before"], c["after"]) for c in by["host-02"]["changes"]} == {
        "entitled": (0.75, 1.0)}
    assert {c["field"] for c in by["host-03"]["changes"]} == {"disks", "disk_gb"}
    assert by["host-03"]["vios"] is None  # no VIOS evidence for its frame

    assert by["vios-01"]["vios_clients"] == 3 and not by["vios-01"]["changes"]
    assert by["host-01"]["paging_used_pct_max"] is not None
    assert mapped_without_evidence(ev.hosts()) == ["host-07"]

    table = list(csv.DictReader(io.StringIO(to_csv(rows))))
    assert [r["changed"] for r in table] == ["yes", "yes", "yes", "no", "no"]
    assert "machine_serial: 02SYN0002 -> 02SYN0001" in table[0]["changes"]


def test_inventory_without_history_is_unknown(tmp_path):
    d = _estate(tmp_path)
    for h in ("vios-02",):
        for f in (d / h / "history").glob("*.kh"):
            f.unlink()
    _, rows = _rows(d)
    v2 = next(r for r in rows if r["host"] == "vios-02")
    assert v2["baseline_at"] is None and v2["changes"] == []
    assert next(r for r in csv.DictReader(io.StringIO(to_csv(rows)))
                if r["host"] == "vios-02")["changed"] == "unknown"


def test_inventory_cli(tmp_path, capsys):
    d = _estate(tmp_path / "ev")
    out = tmp_path / "inv.csv"
    assert main(["inventory", str(d), "--changed-only", "-o", str(out)]) == 0
    hosts = [r["host"] for r in csv.DictReader(out.open(encoding="utf-8"))]
    assert hosts == ["host-01", "host-02", "host-03"]
