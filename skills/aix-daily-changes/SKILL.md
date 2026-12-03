---
name: aix-daily-changes
description: Read-only morning inventory and change report for an AIX estate with aix-mcp. Use for "what changed since yesterday", "daily inventory", "morning change report", "did any LPAR move frames", live partition mobility (LPM) or remote restart detection, a daily inventory table or CSV (frame, VIOS, CPU, memory, paging per host), AIX or VIOS level changes after patching, system firmware and adapter microcode levels, technology level (TL) and service pack (SP) spread, disks or filesystems added, removed or resized, and entitlement, virtual CPU or memory changes. Separates expected changes from ones that need checking, names an owner for each, and says which hosts have no history to compare.
---

# Daily inventory and change report (read-only)

aix-mcp keeps older collections in each host's `history/` folder (`aix-mcp collect
--keep-days`, usually 7 or 14). `aix_changes` compares the newest collection with them in code
and returns only what changed. This skill turns that into a morning report a system
administrator can act on. It never changes anything.

## Ground rules

1. **Read-only.** The never-run list in **aix-health-check** applies. A change that looks wrong is
   reported with its evidence; it is never undone from here.
2. **State the window.** Every change has `baseline_at` and `collected_at`: the two collections
   compared. The window is the `since_hours` *before each host's newest collection*, so quote
   `evidence_age_hours` too. If the newest collection is old, the report is about that time, not
   about this morning. If something happened after `collected_at`, the evidence predates it: say
   so and ask for a fresh pull (`aix-mcp collect <host>`).
3. **No history is not "no change".** Hosts in `hosts_without_history` have nothing to compare
   with. List them as *unknown*. Hosts in red collection status are also unknown for today.
4. **A change is a fact, not a fault.** Most changes are planned. Match each one to a change
   record before calling it unexpected; if you cannot see change records, say "check against the
   change calendar" instead of guessing.
5. History older than 24 hours keeps one collection per day, so short-lived changes on earlier
   days can be missed. Interim fixes (`emgr -l`) and APARs are not collected yet: say patch
   level is known only to TL and SP (`oslevel -s`, SG24-7296 p.498-499; it prints a fourth
   build-date field, e.g. 7100-01-01-1141, SG24-7940 p.195).

## Steps

1. `aix_collection_status()`: note red hosts (no fresh data).
2. `aix_changes(since_hours=24)` for the estate; follow `next_cursor` until done. For a weekly
   view use `since_hours=168`. Filter with `category` (`frame`, `os`, `firmware`, `disk`,
   `filesystem`, `adapter`, `cpu`, `memory`) when the question is narrow.
3. `aix_list_hosts()`: AIX level of every host, for the estate picture (count hosts per TL/SP;
   both VIOS of a pair on the same `ioslevel` *(site rule)*; in a shared storage pool cluster all
   nodes must be at the same level to use new functions, SG24-7590 p.354).
4. Classify each change with the table below, then check the follow-ups.
5. Write the report in the format at the end.

**Inventory table.** When the question asks for the inventory itself ("morning inventory",
"inventory with what changed", "give me a table or CSV"), call `aix_inventory(since_hours=24)`
(add `changed_only=true` for changes only). Show one row per host: host, frame serial (and frame
name when `frame_name` is set), LPAR id, serving VIOS, AIX or VIOS level, firmware, entitlement,
virtual CPUs, memory, paging used %. For a changed item write `new (was old)`. List
`hosts_without_history` as unknown and `mapped_without_evidence` as "mapped on a VIOS, no
evidence". For a CSV of a large estate, do not type the rows: give the command
`aix-mcp inventory <evidence-dir> -o inventory.csv` (it writes the same rows in code). AIX does
not know the HMC frame name: it comes from `frame_names.csv` (`serial,name`) in the evidence
directory, or from the HMC.

## Classify

| Change | Usually means | Severity | Owner |
|---|---|---|---|
| `frame_move` (LPM) | Planned: frame maintenance, firmware or VIOS updates, hardware refresh, balancing (SG24-8062 p.130). LPM covers planned outages only (SG24-7940 p.135) | **info** with a change record; **medium** without one; **high** with path or NPIV findings after the move | Power platform team |
| `frame_move` (remote restart) | The source server had an outage and the partition was restarted on another server (REDP-5649 p.163): it rebooted | **high** until the Power platform team explains it, even with a change record | Power platform team |
| `partition_id` | May change with a frame move: the destination ID is chosen at migration time (SG24-7590 p.611; SG24-7940 p.329-330). Alone: moved away and back between collections, or the partition was recreated | **low**; **medium** alone | Power platform team |
| `oslevel` / `ioslevel` | Update or patch applied (SG24-7590 p.421) | **info** if planned; **medium** if unplanned or one VIOS of a pair differs (usually an unfinished update) | AIX team / VIOS team |
| `firmware` (system) | A firmware update on the frame, or, together with `frame_move`, the new frame's own level | **info** if planned; **medium** if unplanned | Power platform team |
| `microcode` (adapter or disk) | Adapter or disk microcode updated | **info** if planned; **medium** if unplanned or only one adapter of a redundant pair changed *(site rule)* | Power platform team / storage team |
| `disk_added`, `disk_resized` (grew), `filesystem_added`, `filesystem_resized` (grew) | Capacity added | **info**; record it | Storage team / application owner |
| `disk_removed` | LUN unmapped or disk deleted | **high** if the summary says it was in a volume group, else **medium** | Storage team |
| `disk_vg` | Disk added to or taken out of a volume group | **low**; **medium** if taken out of rootvg | AIX team |
| `filesystem_removed`, filesystem shrank | Deliberate change (JFS2 can shrink with `chfs`, SG24-8453 p.66) | **medium** without a change record | Application owner |
| `adapter_added` / `adapter_removed` | DLPAR (SG24-8062 p.62) or a frame move: dedicated adapters are removed before LPM (SG24-8062 p.132), and virtual location codes contain the machine serial, so they differ on the new frame (SG24-7590 p.403) | **medium** if an FC adapter was removed (path redundancy) | VIOS team |
| `entitled`, `virtual_cpus`, `memory` | DLPAR, or a profile change followed by shutdown and activation; a profile edit alone, or a reboot, does not apply it, and an unsaved DLPAR change is lost at the next activation (SG24-8062 p.62; SG24-7590 p.541) | **info** if it grew; **medium** if it shrank on production | Capacity owner |

## Follow-ups that matter

- **After any frame move:** `aix_path_health(host)` should show every disk with its normal number
  of Enabled paths; on the VIOS of the new frame, NPIV clients logged in (**aix-vios-check**).
  After LPM the client logs in with the second WWPN of each virtual FC pair; lost paths right
  after a move often mean that WWPN was not zoned (SG24-7940 p.230-231; SG24-8062 p.132).
  Then `aix_perf_summary(host, days=3)`: the same entitlement (the destination profile matches
  the source, SG24-7940 p.663-665), and is the new frame's pool busy (SG24-7590 p.608-609)?
  (**aix-performance-triage**). A move with lost paths is a storage problem first.
- **After an OS or VIOS level change:** `aix_findings(host)` and `aix_missing_checks(host)`:
  an update can reset customized disk attributes (APAR IV45777: DS8K reserve_policy reverted to
  single_path). A VIOS upgrade with `viosupgrade` restores mappings but not customized files
  (ntp.conf, netsvc.conf), security settings or third-party software (SG24-8453 p.167). For VIOS,
  also `aix_path_health(host)` on each client: all paths Enabled (SG24-7590 p.429). IBM's dual
  VIOS procedure sets SEA ha_mode to standby and back to auto, then updates the other VIOS
  (SG24-7590 p.431): an SEA left at standby, or a pair on different levels, usually means an
  unfinished update.
- **Firmware:** `aix_list_hosts()` gives each host's running system firmware, so count hosts
  per level next to TL/SP. The finding `firmware_not_accepted` means the temporary side
  differs from the permanent side: an update was installed and not yet accepted *(verify)*.
  Accepting or rejecting it is an HMC change for the Power platform team, never done from
  here. Compare levels with IBM Fix Central by hand; aix-mcp does not know the latest level.
- **Estate TL/SP spread:** hosts more than one TL behind the most common level are candidates for
  the patch plan *(site rule)*. Report counts, not judgement on why.
- **Disk removed:** confirm with the storage team before anything else; `aix_findings(host)`
  shows whether the volume group lost a PV.

## Report format

```
AIX DAILY CHANGES   window: 24 h before each host's newest collection   generated: <time>
Coverage: <N> hosts compared, <n> changed, <n> unchanged, <n> unknown (no history or no fresh data)

NEEDS CHECKING (highest first)
  <severity>  <host>  <change summary>  seen <seen_at>  owner: <team>  reason: <why>
EXPECTED / RECORD ONLY
  <host>  <change summary>  seen <seen_at>
ESTATE LEVELS
  AIX <TL-SP>: <n> hosts ... ; VIOS pairs on different levels: <list or none>
  System firmware <level>: <n> hosts ... ; not accepted: <list or none>
UNKNOWN
  <hosts without history or fresh data, and why>
Not collected: interim fixes and APARs (TL/SP only).
```

## Example

> "What changed overnight?"
> 1. `aix_collection_status()`: 2 hosts red, so their changes are unknown.
> 2. `aix_changes(since_hours=24)`: host-01 moved from frame 02SYN0002 to 02SYN0001, AIX
>    7300-03-02 to 7300-04-01, hdisk1 and /data01 grew. Baseline 20261119T101500Z, collected
>    20261120T101500Z.
> 3. Frame move and update together look like a planned update with an evacuation: check the
>    change calendar. `aix_path_health("host-01")` shows hdisk1 with a Failed path, so the
>    move is **high** until the storage team confirms (route to **aix-storage-paths**).
> 4. Report with the format above; vios-01 listed under UNKNOWN (no history yet).
