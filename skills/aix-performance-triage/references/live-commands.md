# Live read-only commands for a human (performance)

Use when the problem is happening now and the daily history does not show it yet. Use an
interval and a count; never start interactive or recording tools. Root is not needed for most
of these on AIX *(verify for your RBAC setup)*.

## CPU

| Command | Read |
|---|---|
| `lparstat -i` | `Type` (shared/dedicated, SMT), `Mode` (capped/uncapped), `Entitled Capacity`, `Online Virtual CPUs`, `Variable Capacity Weight`, `Active CPUs in Pool`, online vs desired values |
| `lparstat 2 10` | `%user %sys %wait %idle physc %entc lbusy app vcsw phint`; header has `smt lcpu ent` (SG24-7590 p.86). `app` appears only when *Allow performance information collection* is enabled on the HMC |
| `vmstat 2 10` | `kthr r b`, `cpu us sy id wa pc ec` |
| `mpstat -s 2 5` | Use of each SMT thread: one busy thread means a single-threaded workload |
| `sar -P ALL -f /var/adm/sa/saDD` | Past day per CPU, only if sar collection is enabled |
| `ps -eo pid,user,pcpu,pmem,etime,comm,args \| sort -rnk 3 \| head -30` | Top CPU processes |
| `smtctl` (no flags) | SMT mode (any flag changes it) |

Read: capped at %entc ~100 = ceiling; uncapped physc = online VPs = VP ceiling; `app` near 0 =
pool exhausted, no `app` column = pool headroom unknown (not 0); `lbusy` near 100 = could use
more VPs (SG24-7590 p.85); `%nsp` is speed vs nominal (above 100 = running faster, below 100 =
power management lowered it) (SG24-7590 p.86); `r` persistently above logical CPUs = queueing
for CPU; high `wa` with high `b` = look at disk (`r` counts runnable threads only, I/O-blocked
threads are in `b`; SG24-7590 p.85).

## Memory and paging

| Command | Read |
|---|---|
| `vmstat 2 15` | `avm` (4 KB pages; ÷ 256 = MB), `fre`, `pi`, `po`, `fr`, `sr` |
| `vmstat -v` | `numperm`, `minperm`, `maxperm`, `computational pages %`, `pinned pages`, and the "blocked with no pbuf/psbuf/fsbuf" counters (take two samples) |
| `svmon -G -O unit=MB` | `size inuse free pin virtual available`; paging space `size inuse` |
| `svmon -P -O unit=MB,sortentity=pgsp \| head -40` | Processes using the most paging space (`sortentity` sorts processes; `sortseg` only sorts segments inside each process). Run as root: other users see only their own processes |
| `ps -eo pid,user,vsz,rss,comm,args \| sort -rnk 3 \| head -30` | Largest processes |
| `lsps -a` | Each paging space: size, `%Used`, active, auto |
| `lparstat -i \| grep -i memory` | Online vs desired memory, memory mode (dedicated, AMS, AME) |
| `lparstat -m 1 1` | Active Memory Sharing (AMS) only: I/O memory entitlement; `iomaf` (failed I/O memory allocations) should be 0 (SG24-7590 p.154) |
| `lparstat -c 1 1` | AME only: `%xcpu`, `xphysc` (CPU spent compressing), `dxm` (expansion deficit). Errors out when AME is off |

Read: `pi`/`po` above 0 sustained = paging; `avm` above real memory causes paging. SG24-8062
p.120 suggests 95% of real memory as the `avm` threshold on the VIOS; on client LPARs use it as
a guide only. `virtual` near or above `size` in svmon = same signal.

## Disk

| Command | Read |
|---|---|
| `iostat 2 10` | `% tm_act`, `Kbps`, `tps` per disk |
| `iostat -D 2 5` | read/write `avgserv`, `maxserv`, `timeouts`, `fails`; queue `avgtime`, `avgwqsz`, `avgsqsz`, `sqfull` |
| `lsattr -El hdiskN -a queue_depth -a max_transfer` | Queue settings |
| `fcstat fcsN` (no flags) | Adapter resource counters (0 healthy) (SG24-8062 p.119) |
| `lspv`, `lsvg -l <vg>` | Which VG and filesystem sit on a hot disk |

Never add flags to `fcstat` here: `-z` resets the counters you are watching, and `-d` opens the
adapter in diagnostic mode.

## Recordings that already exist (read only, do not start new ones)

- AIX persistent recording: `/var/perf/daily/<host>_YYMMDD.topas` (what aix-mcp reads). The
  directory is the default from AIX 7.1. Older or upgraded systems may use `/etc/perf/daily`, and
  the VIOS uses `/home/ios/perf/topas` (SG24-8062 p.121). Check `grep xmdaily /etc/inittab`.
- sar files: `/var/adm/sa/saDD` if sa1/sa2 are enabled in adm's crontab (SG24-7590 p.88).
