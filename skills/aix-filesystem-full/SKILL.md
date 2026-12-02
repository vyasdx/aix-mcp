---
name: aix-filesystem-full
description: Read-only investigation of a full or filling AIX filesystem (JFS2 or GPFS mount) with aix-mcp. Use for filesystem usage alerts, "df shows 100%", ENOSPC errors, inode exhaustion, "df says full but du does not", which filesystems are above a threshold across the estate, and whether the volume group has room to extend. Finds the cause and the owner; never deletes, compresses or extends anything.
---

# AIX filesystem full (read-only)

## Ground rules

Read-only. Never suggest `rm`, `mv`, truncation, `compress`/`gzip`, `chfs` (any form),
`defragfs`, `fuser -k` or `fuser -K <signal>`, `kill`, or restarting an application as a first-check action. Cleanup follows
an approved runbook for a **named** directory, done by its owner; extensions are senior administrator changes with
approval. State `evidence_age_hours`: a filesystem can fill in minutes, so old evidence may be
wrong in either direction. If the problem started after `collected_at`, the evidence predates it: say so, never call it healthy, and ask for `aix-mcp collect <host>` (rule 4 in **aix-health-check**).

## Step 1: how full, where, since when

1. `aix_findings(finding_id="filesystem_used", used_pct=90)` for the estate, or with `host=`.
   aix-mcp rates ≥ 90% as `medium` and ≥ 98% as `high`.
2. `aix_host_storage(host, sections=["filesystems","mounts"])`: size, free, used %, and the mount
   class (local, NFS, GPFS, ...). Remote mounts (NFS, CIFS) are full on the **server**, not here.
3. Same filesystem alerted before? Check earlier tickets: more than 3 alerts in 30 days *(site
   rule)* is a capacity design problem, not a routine ticket.

## Step 2: how serious

- **Page now:** `/`, `/var`, `/tmp` or `/usr` at or near 100% (logins, logging, patching and
  dumps depend on them); a database or application data filesystem at 100% with errors.
- **High:** any production filesystem ≥ 98%, or growing fast *(site rule)*.
- **Medium:** 90% to 97% and stable *(site rule)*.
- A GPFS (Storage Scale) mount: capacity is a cluster matter. Use **aix-cluster-checks**
  (Storage Scale) and do not run `mmdf` casually; it is I/O heavy.

## Step 3: find the cause (human runs these, read-only)

Run on the alerted filesystem only, never on `/` as a whole:

| Command | Purpose |
|---|---|
| `df -g <fs>` | Usage in GB |
| `df -i <fs>` | Inode use. On JFS, `%Iused` near 100 with free blocks is inode exhaustion. JFS2 allocates inodes dynamically, limited by disk space (IBM docs); see Step 4 |
| `lsfs -q <fs>` | The LV (Name column) and, for JFS2, `VIX:` (variable inode extents) |
| `lslv <lv>` | `VOLUME GROUP` and `COPIES` of the filesystem's LV |
| `lsvg <vg>` and `lsvg -p <vg>` | `FREE PPs` for the VG and per disk: is there room to extend at all? |
| `du -sgx <fs>/* 2>/dev/null \| sort -rn \| head -20` | Which top-level directory grew (`-x` skips filesystems mounted below). Then drill down one level at a time |
| `find <fs> -xdev -size +1024000 -mtime -1 2>/dev/null` | Files over 500 MB written in the last day. AIX `find -size` counts 512-byte blocks, or bytes with `c`; it has no `M` suffix (IBM docs). `-xdev` stays on this filesystem |
| `fuser -c <fs>` | Processes using the filesystem (read-only form) |
| `fuser -dV <fs>` | Open files that were **deleted**, with inode and size: the "df full, du not" cause (IBM docs). Base AIX, no lsof needed |
| `lsof +L1` | Same idea, only if lsof is installed (it is not in base AIX) *(verify)* |
| `errpt \| head -50` | JFS2 or disk errors around the alert |

`du` and `find` read every file under the path: on very large trees they add load. Scope them
to the alerted directory and stop if the host is already slow.

## Step 4: classify

| Pattern | Meaning | Owner |
|---|---|---|
| Growth in a known log or temp directory with a cleanup runbook | Routine | Runbook owner runs the approved cleanup |
| `df` full but `du` adds up to much less | A deleted file still held open by a process: space returns only when the process closes it or restarts | Application owner restarts with approval. The checking administrator cannot act |
| Inodes or inode extents unavailable, blocks free | JFS: inode exhaustion, many small files. JFS2: free space too fragmented for a new 16 KB inode extent unless VIX is on (IBM docs); defragfs or VIX are changes. GPFS: the inode limit is reached (`mmlsfileset`, `mmdf -F`); raising it is a change | Application owner; senior administrator for any change |
| VG has free PPs for the extension × the LV's `COPIES` (`lslv`), on separate disks when the LV is mirrored with strict allocation (`lsvg -p`) | Extension possible | Senior administrator change with approval |
| VG has no free PPs | Needs storage | Storage request, senior administrator |
| Repeat alerts | Capacity design | Problem record, capacity planning |

**A full `/var` has side effects** (seen on an AIX 7.3 lab LPAR): the error log records
`J2_FS_FULL`, and the AIX performance recorder (`topasrec`, started once at boot from the
`xmdaily` inittab entry, action `once` per IBM docs) stops writing to its recording directory
*(verify)* and does **not** restart until the next reboot. That directory is the `-o` path shown by
`lsitab xmdaily` (`/var/perf/daily` on the lab LPAR; an IBM support page shows `/etc/perf/daily`). Check with `ps -ef | grep [t]opasrec` and `ls -lt <that directory> | head -3`. After
`/var` is fixed, a senior administrator restarts it with the exact command line from `lsitab xmdaily`. Until then
aix-mcp's performance history has a gap.

JFS2 notes: JFS2 can grow online and, since AIX 5.3 (AIX 5L V5.3 Differences Guide, SG24-7463)
*(verify)*, shrink online with `chfs` (SG24-8453 p.66); it is JFS that cannot shrink. Both are
changes, and a filesystem that got smaller was changed on purpose. Extending a mirrored LV extends every copy,
but a *new* LV in a mirrored VG has one copy unless it was created with more, so check
`lsvg -l` (PPs = 2 × LPs) after a new LV is added. Reclaiming thin-provisioned space and
defragmenting are changes.

## Step 5: report

Use the hand-off template from **aix-health-check**. Include: filesystem, %used and %Iused,
growth source if found, VG free PPs, any held-open deleted file and its process, the owner, and
"no files were touched".
