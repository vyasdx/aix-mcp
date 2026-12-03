"""Command line: ``aix-mcp serve``, ``collect``, ``status``, ``inventory``, ``findings``,
``parse``, ``collectors``."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .bundled import copy_collectors, demo_dir
from .findings import all_findings
from .records import load_dir, parse_file, to_dict


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="aix-mcp", description=__doc__)
    p.add_argument("--version", action="version", version=f"aix-mcp {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the MCP server over stdio")
    s.add_argument("--evidence-dir", help="directory of *.kh files (or AIX_MCP_EVIDENCE_DIR)")
    s.add_argument("--audit-log", help="audit file (JSON lines); may contain {user} and "
                   "{machine}, e.g. /central/logs/audit/{user}.jsonl (or AIX_MCP_AUDIT_LOG)")
    s.add_argument("--stale-hours", type=float, help="evidence older than this is red in "
                   "aix_estate_status (default 24; 0 = off; or AIX_MCP_STALE_HOURS)")
    s.add_argument("--demo", action="store_true",
                   help="serve the bundled synthetic evidence (no AIX needed)")

    pr = sub.add_parser("parse", help="print one .kh file as JSON")
    pr.add_argument("file")

    fi = sub.add_parser("findings", help="print findings for every host in a directory")
    fi.add_argument("directory", nargs="?")
    fi.add_argument("--demo", action="store_true", help="use the bundled synthetic evidence")
    fi.add_argument("--min-enabled-paths", type=int, default=2)

    co = sub.add_parser("collect", help="pull evidence from hosts over SSH (forced-command dispatcher)")
    co.add_argument("targets", nargs="+", help="host names/addresses, or files with one per line")
    co.add_argument("--evidence-dir", required=True)
    co.add_argument("--user", default="aixmcp")
    co.add_argument("--key", help="private key of the collection user")
    co.add_argument("--known-hosts", help="known_hosts file (host keys must already be in it)")
    co.add_argument("--port", type=int)
    co.add_argument("--parallel", type=int, default=16)
    co.add_argument("--timeout", type=int, default=180, help="seconds per request")
    co.add_argument("--connect-timeout", type=int, default=10, help="seconds to connect")
    co.add_argument("--host-budget", type=int, default=300,
                    help="seconds for all requests to one host; the host is then left alone")
    co.add_argument("--no-backoff", action="store_true",
                    help="retry failing hosts every run (default: back off 10 min to 4 h; "
                         "a single-host run never backs off)")
    co.add_argument("--quick", action="store_true", help="storage quick (no disk size, no fcstat)")
    co.add_argument("--perf-days", type=int, default=7, help="days of performance history (0: none)")
    co.add_argument("--no-storage", action="store_true")
    co.add_argument("--keep-days", type=int, default=14,
                    help="days of older runs kept in <host>/history for aix_changes, and of "
                         "performance files (default 14; 0 keeps everything)")

    st = sub.add_parser("status", help="collection status and host health of every host")
    st.add_argument("directory", nargs="?")
    st.add_argument("--demo", action="store_true", help="use the bundled synthetic evidence")
    st.add_argument("--json", action="store_true", help="JSON instead of text")
    st.add_argument("--view", choices=["collection", "health", "both"], default="both",
                    help="collection: did we get good data; health: what the data says")
    st.add_argument("--stale-hours", type=float, default=24.0, help="older evidence is red (0: off)")
    st.add_argument("--red-severity", choices=["high", "medium", "none"], default="high",
                    help="findings at or above this make a host red (none: never)")
    st.add_argument("--write", action="store_true",
                    help="also store it in <directory>/_status and log it in _logs/status.jsonl")

    iv = sub.add_parser("inventory", help="one row per host with what changed (CSV or JSON)")
    iv.add_argument("directory", nargs="?")
    iv.add_argument("--demo", action="store_true", help="use the bundled synthetic evidence")
    iv.add_argument("--since-hours", type=float, default=24,
                    help="compare with the run this many hours earlier (default 24)")
    iv.add_argument("--changed-only", action="store_true", help="only hosts with a change")
    iv.add_argument("--json", action="store_true", help="JSON instead of CSV")
    iv.add_argument("-o", "--output", help="write to this file instead of stdout")

    cl = sub.add_parser("collectors", help="copy the AIX-side scripts (collector, dispatch, installer)")
    cl.add_argument("dest", help="directory to copy them into")

    a = p.parse_args(argv)
    if a.cmd == "serve":
        from .server import main_serve  # imports the MCP SDK only when serving
        stale = a.stale_hours if a.stale_hours is not None else (0.0 if a.demo else None)
        main_serve(str(demo_dir()) if a.demo else a.evidence_dir, a.audit_log, stale)
    elif a.cmd == "collect":
        from pathlib import Path

        from .collect import CollectLocked, SshConfig, collect, read_targets
        cfg = SshConfig(user=a.user, key=a.key, known_hosts=a.known_hosts, port=a.port,
                        verb_timeout=a.timeout, connect_timeout=a.connect_timeout,
                        host_budget=a.host_budget)
        try:
            results = collect(cfg, read_targets(a.targets), Path(a.evidence_dir), a.parallel,
                              a.quick, a.perf_days, not a.no_storage,
                              backoff=False if a.no_backoff else None,
                              keep_days=a.keep_days)
        except CollectLocked as e:
            print(f"not started: {e}", file=sys.stderr)
            return 3
        for r in results:
            print(f"{r['status']:<8} {r['target']:<24} host={r['host'] or '-':<16} "
                  f"storage={r['storage'] or '-'} perf_days={len(r['perf_days'])} {r.get('secs', '-')}s")
            for e in r["errors"]:
                print(f"         {e}")
            if r.get("stopped"):
                print(f"         {r['stopped']}")
        for which in ("collection", "health"):
            txt = Path(a.evidence_dir) / "_status" / f"{which}_latest.txt"
            if txt.is_file():
                print(txt.read_text(encoding="utf-8").splitlines()[0])
        return 0 if all(r["status"] == "ok" for r in results) else 1
    elif a.cmd == "status":
        from pathlib import Path

        from .status import build, format_text, write_status
        if bool(a.demo) == bool(a.directory):
            p.error("status: give a directory or --demo")
        directory = Path(demo_dir() if a.demo else a.directory)
        stale = 0.0 if a.demo else a.stale_hours
        if a.write and not a.demo:
            rows = write_status(directory, stale, a.red_severity)
        else:
            rows = build(directory, stale, a.red_severity)
        views = ["collection", "health"] if a.view == "both" else [a.view]
        if a.json:
            json.dump(rows, sys.stdout, indent=2)
            print()
        else:
            print("\n".join(format_text(rows, v) for v in views), end="")
        worst = {r[v]["status"] for r in rows for v in views}
        return 2 if "red" in worst else 1 if worst & {"amber", "unknown"} else 0
    elif a.cmd == "inventory":
        from pathlib import Path

        from .inventory import build_inventory, frame_names, to_csv
        from .server import Evidence
        if bool(a.demo) == bool(a.directory):
            p.error("inventory: give a directory or --demo")
        ev = Evidence(demo_dir() if a.demo else a.directory)
        rows = build_inventory(ev.hosts(), ev.history, lambda f: ev.older_run(f, True),
                               ev.perf_days(None, 92), a.since_hours, frame_names(ev.directory))
        if a.changed_only:
            rows = [r for r in rows if r["changes"]]
        text = json.dumps(rows, indent=2, default=str) + "\n" if a.json else to_csv(rows)
        if a.output:
            Path(a.output).write_text(text, encoding="utf-8", newline="")
        else:
            sys.stdout.write(text)
    elif a.cmd == "parse":
        json.dump(to_dict(parse_file(a.file)), sys.stdout, indent=2)
        print()
    elif a.cmd == "collectors":
        for f in copy_collectors(a.dest):
            print(f)
        print("Copy these to each AIX host; see docs/live-collection.md.", file=sys.stderr)
    elif a.cmd == "findings":
        if bool(a.demo) == bool(a.directory):
            p.error("findings: give a directory or --demo")
        directory = str(demo_dir()) if a.demo else a.directory
        out = [f for col in load_dir(directory).values()
               for f in all_findings(col, a.min_enabled_paths)]
        json.dump(out, sys.stdout, indent=2)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
