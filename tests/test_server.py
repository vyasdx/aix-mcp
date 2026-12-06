"""End-to-end: start the server over stdio with the MCP client and call every tool."""

import json
import os
import sys
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

DATA = Path(__file__).parent / "data"
TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
TOOLS = {"aix_list_hosts", "aix_lpar_identity", "aix_findings", "aix_path_health",
         "aix_missing_checks", "aix_host_storage", "aix_perf_summary", "aix_perf_top",
         "aix_perf_findings", "aix_collection_status", "aix_host_health", "aix_changes",
         "aix_inventory", "aix_network", "hmc_frames", "hmc_lpars", "hmc_serviceable_events"}


def _sc(result):
    assert not result.isError, result.content
    assert result.structuredContent is not None
    return result.structuredContent


@pytest.mark.anyio
async def test_tools_over_stdio(tmp_path):
    audit = tmp_path / "logs" / "tester.jsonl"
    env = dict(os.environ, AIX_MCP_AUDIT_LOG=str(tmp_path / "logs" / "{user}.jsonl"),
               AIX_MCP_USER="tester")
    params = StdioServerParameters(command=sys.executable,
                                   args=["-m", "aix_mcp", "serve", "--evidence-dir", str(DATA)],
                                   env=env)
    with open(tmp_path / "stderr.txt", "w") as err:
        async with stdio_client(params, errlog=err) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name: t for t in (await s.list_tools()).tools}
            assert set(tools) == TOOLS
            for t in tools.values():
                assert t.annotations.readOnlyHint is True
                assert t.outputSchema and t.outputSchema.get("type") == "object", t.name

            hosts = _sc(await s.call_tool("aix_list_hosts", {}))
            assert hosts["schema_version"] == "1"
            assert [h["host"] for h in hosts["items"]] == ["host-01", "vios-01"]
            assert hosts["items"][0]["evidence_age_hours"] > 0

            high = _sc(await s.call_tool("aix_findings", {"min_severity": "high"},
                                         meta={"traceparent": TRACE}))
            assert [(f["host"], f["subject"]) for f in high["items"]] == [("host-01", "hdisk1")]

            only = _sc(await s.call_tool("aix_findings", {"finding_id": "vfchost_not_logged_in"}))
            assert [f["subject"] for f in only["items"]] == ["vfchost2"]

            paths = _sc(await s.call_tool("aix_path_health", {}))
            assert {p["disk"] for p in paths["items"]} == {"hdisk1", "hdisk2"}

            # paging: walk all findings one by one and compare with a single call
            full = _sc(await s.call_tool("aix_findings", {"min_severity": "info"}))
            seen, cursor = [], None
            while True:
                args = {"min_severity": "info", "limit": 1}
                if cursor:
                    args["cursor"] = cursor
                page = _sc(await s.call_tool("aix_findings", args))
                assert page["total"] == full["total"] and page["returned"] == 1
                seen += page["items"]
                cursor = page["next_cursor"]
                if not cursor:
                    break
            assert seen == full["items"]

            # a cursor is bound to its arguments
            first = _sc(await s.call_tool("aix_findings", {"min_severity": "info", "limit": 1}))
            wrong = await s.call_tool("aix_findings", {"min_severity": "low", "limit": 1,
                                                       "cursor": first["next_cursor"]})
            assert wrong.isError

            missing = _sc(await s.call_tool("aix_missing_checks", {"host": "host-01"}))
            assert missing["items"][0]["command"] == "bootinfo -s hdisk2"

            part = _sc(await s.call_tool("aix_host_storage", {"host": "vios-01",
                                                              "sections": ["npiv_maps"]}))
            assert set(part["sections"]) == {"npiv_maps"}

            ident = _sc(await s.call_tool("aix_lpar_identity", {"host": "host-01"}))
            assert (ident["machine_serial"], ident["partition_id"]) == ("02SYN0001", 5)

            perf = _sc(await s.call_tool("aix_perf_summary", {"host": "host-01"}))
            assert perf["items"][0]["date"] == "2026-11-20"
            assert perf["items"][0]["physc"]["max"] == 1.95
            top = _sc(await s.call_tool("aix_perf_top", {"metric": "pct_time_over_entitlement"}))
            assert top["metric"] == "pct_time_over_entitlement"
            assert [(r["host"], r["value"]) for r in top["items"]] == [("host-01", 75.0)]
            pf = _sc(await s.call_tool("aix_perf_findings", {"min_severity": "medium"}))
            assert {f["id"] for f in pf["items"]} == {
                "perf_vcpu_ceiling", "perf_run_queue", "perf_paging_space_io",
                "perf_computational_memory", "perf_paging_space_used", "perf_disk_busy"}
            assert _sc(await s.call_tool("aix_perf_findings", {"min_severity": "high"}))["total"] == 0
            assert (await s.call_tool("aix_perf_summary", {"host": "vios-01"})).isError
            assert (await s.call_tool("aix_perf_top", {"metric": "nonsense"})).isError

            # changes against the synthetic older run in tests/data/history
            ch = _sc(await s.call_tool("aix_changes", {}))
            assert [(i["host"], i["change"]) for i in ch["items"]] == [
                ("host-01", "frame_move"), ("host-01", "oslevel"),
                ("host-01", "disk_resized"), ("host-01", "filesystem_resized")]
            assert ch["items"][0]["baseline_at"] == "20261119T101500Z"
            assert (ch["hosts_changed"], ch["hosts_unchanged"]) == (1, 0)
            assert ch["hosts_without_history"] == ["vios-01"] and "unknown" in ch["note"]
            os_only = _sc(await s.call_tool("aix_changes", {"host": "host-01", "category": "os"}))
            assert [i["after"] for i in os_only["items"]] == ["7300-04-01-2546"]
            assert (await s.call_tool("aix_changes", {"since_hours": 0})).isError

            inv = _sc(await s.call_tool("aix_inventory", {}))
            assert [i["host"] for i in inv["items"]] == ["host-01", "vios-01"]
            assert {c["field"] for c in inv["items"][0]["changes"]} >= {"machine_serial", "oslevel"}
            assert inv["hosts_without_history"] == ["vios-01"] and inv["hosts_changed"] == 1
            only = _sc(await s.call_tool("aix_inventory", {"changed_only": True}))
            assert [i["host"] for i in only["items"]] == ["host-01"]

            # two separate views. The test evidence is days old: collection is red (stale)
            # and health is unknown, never green; the last known findings are still listed.
            col = _sc(await s.call_tool("aix_collection_status", {}))
            assert (col["red"], col["amber"], col["green"]) == (2, 0, 0)
            assert all(any("old (limit 24 h)" in r for r in i["reasons"]) for i in col["items"])
            hh = _sc(await s.call_tool("aix_host_health", {}))
            assert (hh["red"], hh["amber"], hh["unknown"], hh["green"]) == (0, 0, 2, 0)
            h1 = next(i for i in hh["items"] if i["host"] == "host-01")
            assert h1["high"] == 1 and h1["reasons"][0].endswith("health cannot be judged")
            assert any("(last known) 1 high: path_not_enabled hdisk1" in r for r in h1["reasons"])
            one = _sc(await s.call_tool("aix_host_health", {"host": "vios-01"}))
            assert one["total"] == 1 and one["unknown"] == 2
            assert _sc(await s.call_tool("aix_host_health", {"status": "green"}))["total"] == 0

            assert (await s.call_tool("aix_lpar_identity", {"host": "../etc"})).isError
            assert (await s.call_tool("aix_findings", {"limit": 5000})).isError
            assert (await s.call_tool("aix_findings", {"min_severity": "urgent"})).isError

    lines = [json.loads(x) for x in audit.read_text().splitlines()]
    assert all(x["event"] == "tool_call" for x in lines)
    traced = [x for x in lines if x["traceparent"] == TRACE]
    assert len(traced) == 1 and traced[0]["tool"] == "aix_findings"
    assert any(x["error"] for x in lines if x["tool"] == "aix_lpar_identity")
    # who asked: OS user (overridable), machine, process and the AI client from the handshake
    assert all(x["user"] == "tester" and x["machine"] and x["pid"] for x in lines)
    assert all(x["client"] for x in lines)


@pytest.fixture
def anyio_backend():
    return "asyncio"
