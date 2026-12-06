# Roadmap

Priorities follow user feedback. Open an issue to argue for a change.

## v0.1: evidence mode (now)

- [x] Storage, multipath, FC and VIOS mapping collector, with watchdog and budget
- [x] Synthetic fixture tests for VIOS, PowerPath and SDDPCM
- [x] MCP server over stdio with six read-only tools (thirteen in 0.2.1 with aix_inventory; fourteen with aix_network)
- [x] Typed output schemas, paging cursors, evidence age and a per-call audit log with `traceparent`
- [ ] First external testers on AIX 7.2 and 7.3 and on VIOS 3.1 and 4.1

## v0.2: live collection over SSH

- [x] Forced-command dispatcher (`dispatch`) with a fixed set of verbs, lab-tested against injection and forwarding
- [x] Installer: key-only non-root user, `restrict` + `from=` key, one exact sudo rule checked by `visudo`
- [ ] RBAC alternative to sudo (lab test pending)
- [ ] An Ansible role that deploys the dispatcher, keys and collectors
- [x] `aix-mcp collect`: parallel pull with per-request timeouts, strict host keys, incremental perf days
- [x] Performance history from the AIX persistent recording (`topasout -a`), with summaries, rankings and findings

## More collectors

- [ ] VG and LV capacity, stale partitions and quorum
- [ ] `errpt` summary (counts by class and label, no free text by default)
- [ ] Paging, memory and CPU entitlement snapshot
- [ ] Fileset consistency (`lppchk -v`) and interim fixes (`emgr -l`)

## Transport and release

- [ ] Streamable HTTP at `/mcp` with authentication, for shared deployments
- [x] PyPI release through trusted publishing; listed in the official MCP registry
- [ ] Signed collector bundle (checksum file and signature)

## Fresh evidence when an incident starts

Scheduled collection (for example storage every 15 min, performance nightly) cannot show a
problem that began after the last run.

- [x] Engineer refreshes one host: `aix-mcp collect <host>` (about 3 s), then asks again
- [x] Skills compare the problem start time with `collected_at` and never call older evidence healthy
- [ ] Alert-driven refresh: the monitoring alert starts an AAP job or webhook that runs
      `aix-mcp collect <host>` (integration recipe, no server change)
- [ ] `aix_request_refresh(host)`: the server writes a request to a queue folder; the collector
      polls it (about every 30 s) and pulls only that host. Rate-limited per host and audited.
      The server still holds no SSH key

## Scale (0.2.1)

- [ ] Collector writes a snapshot index; the server swaps it in atomically instead of rescanning
      every file (1500-host benchmark: 25.6 s cold load, 0.78 s scan per call today)
- [ ] One SSH session per host per run (fewer logins)

## Change history (0.2.1)

- [x] Older runs kept in `<host>/history/` for `--keep-days` (7 or 14 is typical), thinned to one
      per day after 24 hours; performance files kept as long
- [x] `aix_changes`: frame moves (LPM), partition id, AIX/VIOS level, disks, filesystems,
      adapters, entitlement, virtual CPUs and memory; hosts without history reported as unknown
- [x] Skill `aix-daily-changes`: morning inventory and change report
- [ ] Interim fixes and APARs (`emgr -l`, `instfix -i`) in the collector, so patches show as changes
- [ ] Errors-log entries for partition migration, to confirm a frame move was LPM

## Operations (0.2.1)

- [x] Fail-fast, per-host budget, back-off and run lock in `aix-mcp collect`
- [x] Absolute command paths, existence checks and dispatcher timeouts on the host
- [x] Collection log, per-host state, and two separate status views: collection status and host health (`aix-mcp status`, `aix_collection_status`, `aix_host_health`)
- [x] Audit lines carry user, machine and AI client
- [ ] Accepted-exceptions list (for example a read-only install-image filesystem that is always full)
- [ ] `collection_failed` as a finding in `aix_findings`, not only in the status
