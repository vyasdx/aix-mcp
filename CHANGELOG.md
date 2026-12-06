# Changelog

## Unreleased

- **HMC tools (EXPERIMENTAL, branch hmc-synthetic, not on main).** For estates that IBM PAO
  cannot serve. HMC evidence is `<hmc>_hmc_<UTC>.hk` (own extension, so the AIX tools never
  read it as a host) with records S (frame, firmware installed/activated/accepted), R (LPAR),
  W (serviceable event), Z (current SRC), mirroring list-only HMC commands. Three tools:
  `hmc_frames` (with findings `hmc_frame_state`, `hmc_firmware_not_accepted`,
  `hmc_firmware_behind`, `hmc_open_serviceable_event`, `hmc_lpar_state`), `hmc_lpars` (joined
  to aix-mcp hosts on frame serial + partition id) and `hmc_serviceable_events`. New skill
  aix-hmc-check. The layout is [ASSUMED] until tested on a real HMC; the demo estate writes a
  synthetic HMC (hmc-01, synthetic SRCs) consistent with its AIX hosts. No HMC collector yet.
- **Network state (collector 0.5).** The host collector runs `entstat -d` on each available
  `entN` and `netstat -in` (both added to its allowlist). New records `E` (adapter: link or LAN
  state, speed, transmit/receive errors and drops, CRC, No Resource, hypervisor send/receive
  failures, VLAN, SEA state, elapsed) and `I` (interface: MTU, addresses, packets, errors). New
  tool `aix_network(host)` (14 tools) and findings `net_link_down`, `net_crc_errors`,
  `net_adapter_errors`, `net_no_resource`, `net_hypervisor_failures`, `net_half_duplex`,
  `net_interface_errors`. Tested on AIX 7.3 TL4 and 7.2 TL5 (PowerVS). The demo estate has a
  host-01 adapter short of receive buffers, CRC errors on vios-01 and an SEA PRIMARY/BACKUP
  pair. Note: re-running `install_dispatch.ksh` rewrites `authorized_keys` with one key; to
  update only the collector, copy it to `/opt/aixmcp/libexec/`.
- **Network history.** The daily performance summary now has `busiest_adapters`: per `entN`
  KB/s in, out and total (avg, p95, max), received frames dropped per second, and an estimated
  daily total, from the recording's `LAN` section. New finding `perf_net_recv_drops` (at least
  100 dropped in a day; medium from 10 000). `aix_perf_top` ranks `net_kb_p95` and
  `net_drops_day`. Link state, speed and error counters are not in the recording; a live
  `entstat` check is planned. The demo estate has a host-01 adapter that drops frames.
- **AIX 7.2 installer fix.** `install_dispatch.ksh` hung on AIX 7.2 TL5: its ksh93
  (Version M 93t+ 2009-05-01) spins forever on `whence -q`. It now uses `whence` with output
  discarded.
- **Daily inventory.** New tool `aix_inventory` (13 tools now) and command
  `aix-mcp inventory [DIR|--demo] [--since-hours 24] [--changed-only] [--json] [-o FILE]`. One
  row per host: frame serial and model, frame name (optional `frame_names.csv` with
  `serial,name` in the evidence directory), partition, AIX/VIOS level, system firmware, the VIOS
  that map an NPIV or vSCSI adapter to a client (VIOS: client count), entitlement, virtual CPUs,
  memory, paging space used (daily maximum), disks and disk GB. Each changed configuration item
  has before and after; the CSV has `changed` (yes, no, unknown) and `changes`. Hosts with no
  older run are unknown, never unchanged; clients mapped on a VIOS without evidence of their own
  are listed in `mapped_without_evidence`. The aix-daily-changes skill uses it for inventory
  questions.
- **VIOS patch readiness.** `aix-vios-check` has a new Step 7: a go/no-go for "can this VIOS
  be patched or rebooted". It traces each client's disks to the partner VIOS by slot, marks
  a client whose only Enabled path goes through this VIOS as an outage, and lists what must be
  checked by hand (SEA, NIB, rootvg mirrors, viosbr backup, target level).
- **Demo estate generator.** `examples/make_demo_estate.py OUT_DIR` writes five synthetic
  hosts on two frames (three LPARs and a VIOS pair) with today's timestamps, 7 days of
  history and daily performance data, so `aix_changes` and `aix_perf_*` have something to
  show. Scenarios: path and FC failures, LPM with a firmware change, CPU at the virtual CPU
  ceiling, an entitlement change, a full filesystem, a new disk, firmware not accepted,
  an NPIV client not logged in and a VIOS pair on different levels. Real hosts can be
  collected into the same folder.
- **Firmware and microcode inventory.** Collector 0.4 runs `lsmcode -c` (system firmware,
  both sides and the booted one) and `lsmcode -A` (device microcode; skipped with `-q`). Both
  only list levels; tested on an AIX 7.3 TL4 LPAR (0.4 s each). `aix_list_hosts` and
  `aix_lpar_identity` show `firmware`; `aix_host_storage` has a `microcode` section;
  `aix_changes` reports `firmware` (system firmware) and `microcode` (per device) changes in
  the new `firmware` category; the finding `firmware_not_accepted` (low) flags a temporary
  side that differs from the permanent side. `ioslevel` is now collected near the top of the
  file, so a header-only read of an older VIOS run sees it.
- **What changed.** `aix-mcp collect` keeps older runs in `<host>/history/` for `--keep-days`
  (default 14; one run per day after 24 hours) and prunes performance files after the same
  time. The new tool `aix_changes` compares each host's newest collection with that history:
  frame moves (LPM or remote restart), partition id, AIX and VIOS level, disks and filesystems
  added, removed or resized, adapters, and entitlement, virtual CPUs and memory from the daily
  performance history. Hosts with no history are listed as unknown, never as unchanged. The
  differences are computed in code; the server never walks the history folders except to
  answer this tool.
- Skill `aix-daily-changes`: morning inventory and change report. Skills now name roles
  (system administrator, senior administrator, owning team) instead of support tiers.
- Fixed the JFS2 note in `aix-filesystem-full`: JFS2 can shrink online since AIX 5.3, and an
  extended mirrored LV keeps its copies; a new LV is the one to check.
- **Skills checked against the Redbooks.** About 440 statements were compared with the source
  passages, and page-level citations were added.
  - Corrected: `vmstat` disk wait is `b`, not `r`; `fc_err_recov` default on NPIV clients;
    SEA sharing mode and optional control channel; CAA repository loss (Event vs Assert mode);
    NIM SPOT/mksysb levels; JFS2 inode behaviour; AIX `find -size` and `du -x`; `svmon`
    `sortentity`; vSCSI slot matching.
  - Never-run lists now cover `emgr -C`, `bootlist -i`/`-f`, `fcstat -z`/`-d`,
    `entstat -reset`/`-r`, `errlog -rm`, `iostat -z`, vendor multipath change forms,
    `clmgr verify` in any form, `migwpar` and 12 Storage Scale commands.
  - Unconfirmed statements are marked *(verify)*.
- **Hung and slow hosts.** `aix-mcp collect` stops asking a host after its first timeout or
  SSH failure, has a total time budget per host (`--host-budget`, 300 s), backs off hosts that
  keep failing (10 min doubling to 4 h; a single-host run never backs off), takes a lock so
  scheduled runs never overlap, and writes evidence files atomically.
- **Absolute paths and timeouts on the host.** Collector 0.3 and dispatcher 0.3 call every
  query command by its absolute path, check it exists first (missing means NA, not an error),
  and the dispatcher kills `ls`, `cp` and `topasout` when they pass their time limit.
- **Logs.** `_logs/collect.jsonl` records every run (who, from where, which hosts, what was
  stored, what failed); `_state/collect_state.json` keeps per-host history.
- **Two status views, kept separate.** Collection status (did we get good data: red, amber,
  green) and host health (what the data says: red, amber, unknown, green), each with reasons.
  `aix-mcp status --view`, and the new tools `aix_collection_status` and `aix_host_health`.
  A host without fresh evidence has health `unknown`, never green. Refreshed after every
  collection into `_status/` and logged in `_logs/status.jsonl`.
- **Audit identity.** Every MCP audit line now carries the OS user (or `AIX_MCP_USER`),
  machine, process and the AI client name; `serve --audit-log` accepts `{user}` and
  `{machine}` so each person writes their own file on a central share.
- Skills: evidence collected before the problem started "predates the problem" and is never
  read as healthy.
- Six read-only skills (Agent Skills format) in `skills/`: `aix-health-check`,
  `aix-storage-paths`, `aix-vios-check`, `aix-performance-triage`, `aix-filesystem-full`,
  `aix-cluster-checks`. They guide first checks and correlation with the aix-mcp tools, give
  exact read-only commands for areas the tools do not collect yet, and list what must never
  be run. `tests/test_skills.py` checks front matter, tool and finding names, and links.

## 0.2.0 (first PyPI release)

- On PyPI as `aix-mcp`, and listed in the official MCP registry as `io.github.vyasdx/aix-mcp`.
- `aix-mcp serve --demo` and `aix-mcp findings --demo` use bundled synthetic evidence, so the
  server can be tried without an AIX host.
- `aix-mcp collectors DIR` copies the AIX-side scripts (collector, dispatcher, installer) out of
  the installed package.
- Live collection over SSH:
  - `collectors/dispatch` is a forced-command entry point with the verbs `version`, `storage`,
    `storage quick`, `perf list` and `perf day YYMMDD`. Anything else is refused and logged to
    syslog.
  - `collectors/install_dispatch.ksh` creates a key-only non-root user, a `restrict` + `from=`
    key, and one exact sudo rule (checked by `visudo`). `-r` removes it all.
  - `aix-mcp collect` pulls in parallel with OpenSSH, using BatchMode and strict host keys. It
    fetches perf days incrementally and writes a run report.
- Performance history:
  - It reads the AIX persistent local recording (`/var/perf/daily`, converted with
    `topasout -a`) and nmon files.
  - New tools: `aix_perf_summary`, `aix_perf_top` and `aix_perf_findings`.
- Collector 0.2:
  - New `-k` option prints the records to stdout and keeps the last 10 runs.
  - The test hooks are ignored when the collector runs elevated.
  - It no longer inherits the caller's PATH.

## 0.1.0.dev0

- Tools are renamed with an `aix_` prefix: `aix_list_hosts`, `aix_findings`, `aix_path_health`,
  `aix_missing_checks`, `aix_lpar_identity`, `aix_host_storage`.
- Every tool has a typed output schema, `schema_version` and `evidence_age_hours`.
- `limit` (default 100, max 1000) and an opaque `next_cursor`. The cursor is bound to the query
  and the evidence snapshot.
- `aix_findings` gains a `finding_id` filter.
- One JSON audit line per call goes to stderr, and to the file set in `AIX_MCP_AUDIT_LOG`. It
  includes the W3C `traceparent` from the request's `_meta`.
- First public version: the storage, multipath, FC and VIOS collector, plus the evidence-mode MCP
  server.
