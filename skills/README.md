# aix-mcp skills: AIX admin playbooks for AI assistants

The aix-mcp tools say **what** can be asked. These skills say **how an experienced AIX admin
works**: what to check first, how to read the answer, how serious it is, who owns it, and what
must never be run. Every skill is **read-only**: checking and correlation for system administrators, nothing that changes the system.

Each skill is a folder with a `SKILL.md` (the [Agent Skills](https://agentskills.io) format) and
optional `references/` files that the AI opens only when it needs them.

| Skill | Use it for |
|---|---|
| [aix-health-check](aix-health-check/SKILL.md) | Entry point: "is this host healthy", morning check, estate summary, routing, escalation note. References: error log, rootvg, boot list, dump, services, software, time; the never-run list; the hand-off template |
| [aix-storage-paths](aix-storage-paths/SKILL.md) | MPIO path state, Failed/Missing paths, FC adapters, hcheck/reserve/fc_err_recov/dyntrk, pre-VIOS-maintenance checks |
| [aix-vios-check](aix-vios-check/SKILL.md) | VIOS: NPIV login state, fabric readiness, vSCSI maps, client ↔ VIOS ↔ port correlation, dual-VIOS, SEA failover |
| [aix-performance-triage](aix-performance-triage/SKILL.md) | "Server is slow", CPU vs entitlement and VP ceiling, run queue, memory and paging, disk busy, right-sizing |
| [aix-filesystem-full](aix-filesystem-full/SKILL.md) | Full or filling filesystems, inodes, deleted-but-open files, VG headroom, owner |
| [aix-daily-changes](aix-daily-changes/SKILL.md) | Morning inventory and change report: frame moves (LPM), AIX/VIOS level changes, TL/SP spread, disks and filesystems added, removed or resized, entitlement, virtual CPU and memory changes |
| [aix-cluster-checks](aix-cluster-checks/SKILL.md) | PowerHA SystemMirror, IBM Storage Scale (GPFS), NIM and WPAR status checks with exact read-only commands |

## Rules every skill follows

1. Read-only. Use aix-mcp tools first. Never run, suggest or compose a state-changing command.
2. Commands for a human come only from the skill's own lists, copied exactly. Items marked
   *(verify)* have not been confirmed on a lab system yet, and the AI must say so.
3. Always state the evidence age. Missing data is "unknown", never "healthy". Evidence collected
   before the problem started "predates the problem": ask for a fresh pull of that host.
4. Severity uses aix-mcp's scale (`info`, `low`, `medium`, `high`) plus **page now** for
   outage-class conditions.
5. Escalate with evidence, using one hand-off format.

## Sources

Written from IBM Redbooks, paraphrased, never copied: SG24-8062 PowerVM Best Practices,
SG24-7940 PowerVM Introduction and Configuration, SG24-7590 PowerVM Managing and Monitoring,
SG24-8453 AIX Enhancements and Modernization, SG24-7739 PowerHA SystemMirror for AIX Cookbook,
SG24-7296 NIM from A to Z, GC28-3197 Spectrum Scale 5.1.1 Command and Programming Reference,
SG24-8254 IBM Spectrum Scale, REDP-5254 Implementing IBM Spectrum Scale. Where the books are
silent, IBM's own product documentation is cited as "IBM docs". Thresholds marked
*(site rule)* come from field practice, not from IBM. aix-mcp is not affiliated with IBM.

**Checked against the books (December 2026).** Every technical statement in every skill was
compared with the source passages, about 440 claims in all. Citations now give the PDF page,
for example "(SG24-7590 p.85)". The check corrected the statements the books contradict or
qualify:
- the `vmstat` wait queue is `b`, not the run queue `r`;
- a JFS (not JFS2) shrink limit;
- `fc_err_recov` defaults on virtual FC;
- SEA sharing mode;
- the CAA repository-loss behaviour;
- AIX `find` and `du` syntax.

It also added state-changing command forms to the never-run lists, including `emgr -C`,
`bootlist -i`, `fcstat -z`, `entstat -reset`, `errlog -rm`, vendor multipath `set`/`restore`
and 12 Storage Scale commands. A statement neither the books nor IBM docs confirm is marked
*(verify)*.

## Try them

**Claude Code.** Copy the skill folders into your skills directory, then connect aix-mcp:

```sh
# macOS / Linux
mkdir -p ~/.claude/skills && cp -r skills/aix-* ~/.claude/skills/
# Windows (PowerShell)
#   Copy-Item -Recurse skills\aix-* $HOME\.claude\skills\
claude mcp add aix -- uvx aix-mcp serve --demo     # synthetic hosts, no AIX needed
```

`uvx` needs [uv](https://docs.astral.sh/uv/getting-started/installation/) (Windows:
`winget install astral-sh.uv`). Without uv: `pip install aix-mcp`, then
`claude mcp add aix -- aix-mcp serve --demo`. Start a new Claude Code session after adding the
server so it connects.

Then ask, for example:
- "Morning check on the AIX estate."
- "host-01 is slow today. What is going on?"
- "Which disks are running on fewer paths than they should, and which VIOS is involved?"
- "Is vios-01 healthy? Are all NPIV clients logged in?"
- "/var is full on host-01. What do I do?"
- "Give me the read-only commands to check a PowerHA cluster and tell me what to look for."
- "What changed across the estate since yesterday? Did any LPAR move frames?"

**Claude apps.** Zip each skill folder (the zip must contain the folder with `SKILL.md`) and
upload it under Settings → Capabilities → Skills, with aix-mcp connected as an MCP server.

**What good looks like:** the AI picks the right skill, calls aix-mcp tools before asking for
commands, quotes the evidence age, ranks by severity, names an owner, and never offers a
command that changes the system. Please report anything else as an issue.

## Lab verification

**Checked on AIX 7.3 TL4 (7300-04-02, PowerVS, NPIV storage) in November 2026:** `errpt -d`/`-N`
and the detail fields; `sysdumpdev -l`/`-e`/`-L` output; `lsvg` quorum display (enabled form);
`bootlist -m normal -o` (one line per path); `lppchk -v` (silent, rc 0 when healthy); `instfix -i`,
`emgr -l`; time sync on 7.3 TL4 (`xntpd`, no `chronyd`); `lspath` (`-w` needed for `-AHE` with
NPIV), `lsmpio -l`/`-are`, the `-S`/`-d`/`-z`/`-o`/`-q` flag meanings; `fcstat` on a virtual FC
client (link counters `-1`); `fuser -d` for deleted-open files (no `lsof` in base AIX);
`lparstat -i`/`-m`/`-c`, `vmstat -v`, `svmon -G`, `lsps -a`/`-s`, `mpstat -s`, `iostat -D`,
`smtctl`; WPAR flags and state letters from `man lswpar`.

**Confirmed from the books, not yet run in the lab:** VIOS `lsmap -npiv`/`-all`, `lsnports`,
`chkdev -dev -verbose`, `viostat -extdisk` and SEA `entstat` output (SG24-7940, SG24-7590);
`lsvg` quorum off shows `QUORUM: 1 (Disabled)` (SG24-7739 p.624); `mmhealth` runs on AIX but
monitors only the GPFS component there (IBM docs); `lsmpio -af` (IBM docs).

**Still marked *(verify)*, help wanted from anyone with these systems:**
- PowerHA 7.3 differences from 7.2.7 (state names, `clRGinfo` flags, `clmgr query` classes).
- NIM state strings on AIX 7.2/7.3, real WPAR output layout.
- VIOS output on a real dual-VIOS system (no VIOS access on PowerVS).
- Each skill's remaining *(verify)* items (34 in all).
