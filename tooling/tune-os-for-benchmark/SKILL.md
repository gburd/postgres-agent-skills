---
name: tune-os-for-benchmark
description: >
  Configure an operating system so a benchmark run is accurate and
  reproducible, on any OS: Linux, the BSDs (FreeBSD/OpenBSD/NetBSD), illumos
  (OmniOS/SmartOS), and Windows. Covers CPU frequency scaling, governors and
  EPP, per-core idle states, SMT, transparent and explicit hugepages, NUMA
  placement, drive flush latency, interrupt and
  thread affinity, filesystem and mount choice, disabling background jitter
  (auto-update, indexing, telemetry), and verifying the machine is actually
  quiesced. Use after choosing a host/instance and before the first measured
  run; pair with `benchmark` and `choose-instance`.
license: CC0-1.0
metadata:
  author: ddx
  version: "0.2.0"
---

# Tune the OS for an accurate benchmark

An untuned machine lies: frequency scaling ramps mid-run, a core wakes slowly
from a deep idle state, a background updater fires at run 3, NUMA balancing
migrates your pages. Quiesce and pin the machine first, record what
you changed, and **revert it after** so the box is not left in a benchmark-only
state. The principles are universal; the commands differ per OS.

## The universal checklist

1. **Pin CPU frequency** — disable scaling/boost variability so clock is
   constant across runs, and set the hardware's energy/performance hint
   (Intel EPP) to performance as well as the governor. Read both back:
   leaving EPP at its default once produced a 2x error in a published
   comparison.
2. **Limit idle states, per core** — drop the deep states machine-wide, and
   disable idle entirely only on the cores the measured workload is pinned
   to. Disabling idle on every core (or booting `idle=poll`) costs clock
   headroom and can make results worse, not steadier.
3. **Control hugepages** — explicit hugepages (2 MB, not 1 GB) for the
   workload's large allocations, reserved per NUMA node; leave *transparent*
   hugepages at `madvise` rather than `never` unless a run shows compaction
   stalls.
4. **Decide SMT per platform** — sibling threads share a core's caches, so
   SMT can help or hurt depending on the CPU and workload. Measure with it on
   and off, and record which you used.
5. **Make NUMA placement deterministic** — disable automatic NUMA balancing and
   pin memory+CPU to one node (or deliberately interleave), and put IO-bound
   work on the node that owns the storage controller, so placement does not
   vary run-to-run.
6. **Affinity** — pin the workload threads (and, where it matters, device
   interrupts) to specific cores so the scheduler does not reshuffle under you.
7. **Pick and mount the filesystem deliberately** — the FS and its mount
   options materially change IO results; choose one and record it. Trim
   between write-heavy runs and keep the device mostly empty; measure its
   flush latency before trusting any durable-write number.
8. **Kill background jitter** — stop auto-update, package indexing, search
   indexing, telemetry, cron/scheduled maintenance for the duration.
9. **Verify quiescence** — confirm load is near zero, no timer or cron job is
   due inside the run window, swap is idle, and topology is what you expect
   before the first measured run.

## Linux

```bash
# 1. Governor and EPP: performance, no scaling; turbo off for a flat clock.
sudo cpupower frequency-set -g performance
for f in /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference; do
  echo performance | sudo tee "$f" > /dev/null; done
grep -L '^performance$' /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference  # must print nothing
echo 1 | sudo tee /sys/devices/system/cpu/intel_pstate/no_turbo   # Intel; AMD: echo 0 > .../cpufreq/boost

# 2. Idle states: deep states off everywhere, all states off on the pinned CPUs.
sudo cpupower idle-set -D 5               # disable states with exit latency above 5 us
sudo cpupower -c 10,11 idle-set -D 0      # only the CPUs the workload runs on
cat /sys/devices/system/cpu/cpuidle/current_governor   # record it (menu/teo/ladder)

# 3. Hugepages: 2 MB, per node; THP stays madvise.
echo 1 | sudo tee /proc/sys/vm/compact_memory
echo 4096 | sudo tee /sys/devices/system/node/node0/hugepages/hugepages-2048kB/nr_hugepages
cat /sys/devices/system/node/node0/hugepages/hugepages-2048kB/nr_hugepages  # check it was granted
cat /sys/kernel/mm/transparent_hugepage/enabled        # expect [madvise]

# 4. SMT off at runtime (and back on afterwards): no reboot needed.
echo off | sudo tee /sys/devices/system/cpu/smt/control

# 5. NUMA: stop automatic balancing; inspect topology and device locality.
sudo sysctl -w kernel.numa_balancing=0
numactl -H; lscpu
cat /sys/class/nvme/nvme*/device/numa_node             # node that owns each NVMe
# run pinned, e.g.:  numactl --cpunodebind=0 --membind=0 ./workload

# 6. IRQs and housekeeping onto CPUs the workload does not use; for
#    tail-latency work, isolcpus/nohz_full on the kernel cmdline; disable the
#    watchdog (kernel.nmi_watchdog=0). On systemd hosts:
#    systemctl set-property --runtime system.slice AllowedCPUs=<other cpus>

# 7. Drive state and flush latency (write-heavy work).
sudo fstrim -v /path/to/fs
fio --directory /path/to/fs --runtime 3 --time_based --overwrite 1 --size=8MB \
    --buffered 0 --bs=4096 --rw=write --name dsync --wait_for_previous --sync=dsync \
    --name fdatasync --wait_for_previous --fdatasync=1 --name nondurable --wait_for_previous

# 8. Quiesce background work for the duration (revert after!):
systemctl list-timers --all; systemctl --user list-timers --all   # nothing due in the window
sudo systemctl stop apt-daily.timer apt-daily-upgrade.timer unattended-upgrades 2>/dev/null || true
sudo systemctl stop plocate-updatedb.timer man-db.timer fstrim.timer 2>/dev/null || true
sync; grep Dirty: /proc/meminfo                          # let a fresh build's dirty pages drain
vmstat 1 5                                               # si/so must stay 0 during runs
```

Filesystem (Linux): `xfs` and `ext4` are the predictable defaults for database
/ IO benchmarks; `btrfs`/`zfs` add CoW/compression that you must account for
(disable compression + atime, know that CoW changes write patterns). Mount with
`noatime`; for a pure throughput test on disposable data people sometimes add
`nobarrier`/`nodelalloc` — only with eyes open, it trades durability for
numbers. Record FS + mount options.

## FreeBSD / OpenBSD / NetBSD

```sh
# CPU (FreeBSD): stop powerd so nothing rescales the clock, then fix it.
sudo service powerd stop
sysctl dev.cpu.0.freq_levels                 # available levels
sudo sysctl dev.cpu.0.freq=<level>           # pick one below turbo and record it
# Intel Speed Shift (hwpstate_intel(4)): 0 = performance ... 100 = efficiency.
for n in $(jot $(sysctl -n hw.ncpu) 0); do sudo sysctl dev.hwpstate_intel.$n.epp=0; done
# Idle states: acpi(4). Lowest Cx used for idling; C1 = HLT, the shallowest.
sysctl dev.cpu.0.cx_supported                # states and exit latency (us)
sudo sysctl dev.cpu.0.cx_lowest=C1           # per CPU; repeat for the pinned CPUs
# SMT: smp(4) loader tunable, needs a reboot.  /boot/loader.conf:
#   machdep.hyperthreading_allowed=0
# NUMA (FreeBSD): inspect + pin CPUs and the memory domain (cpuset(1)).
cpuset -g                                    # topology
cpuset -l 0-7 -n prefer:0 ./workload         # policies: first-touch, round-robin, prefer, interleave
# Quiesce: stop periodic(8) jobs for the duration (daily/weekly/security).
```

OpenBSD and NetBSD have no NUMA placement controls and fewer clock knobs
(`apm`/`apmd` and `hw.setperf` on OpenBSD, `estd` on NetBSD); record what the
platform let you fix and what it did not.

Filesystem (BSD): **ZFS** is the common choice — for benchmarking set a matched
`recordsize` to the workload's IO size, `atime=off`, and decide on
`compression` deliberately (off for a raw-IO measurement; record it either
way). UFS is the lower-overhead alternative when you want to measure the
device, not the FS. Note ZFS's ARC will cache aggressively — size the dataset
past ARC or cap `vfs.zfs.arc_max` to measure the IO path.

## illumos (OmniOS / SmartOS / OpenIndiana)

```sh
# CPU power management: power.conf(5), applied with pmconfig(8).
#   cpupm disable              # no P-state changes
#   cpu_deep_idle disable      # no ACPI C-states beyond C1
pfexec pmconfig
# SMT off at runtime: psradm(8). Re-enabling a disabled CPU needs -F.
pfexec psradm -aS
# Keep the workload's CPUs free of interrupts, or bind and fence them.
pfexec psradm -i 4 5               # no-intr: runs threads, takes no device interrupts
pfexec psrset -c 4 5 6 7           # processor set; only bound threads run there
pfexec psrset -e <setid> <cmd>     # run bound to it
# NUMA: lgroups. Home lgroup and affinities per process: plgrp(1).
lgrpinfo                           # topology
plgrp -H 1 <pid>                   # set the home lgroup
# Observe with the DTrace/kstat toolbox rather than perf.
```

Filesystem (illumos): **ZFS** is native and the default; same discipline as BSD
ZFS — matched `recordsize`, `atime=off`, deliberate `compression`, and account
for the ARC (cap it or exceed it). This is the platform ZFS was built for;
tune `zfs_arc_max` via `/etc/system` and reboot for a clean cap.

## Windows

```powershell
# 1. Power plan: High performance (or Ultimate), no throttling.
powercfg /setactive SCHEME_MIN      # High performance
powercfg /change monitor-timeout-ac 0

# 3-4. Affinity: pin the process to specific cores.
Start-Process .\workload.exe -ProcessorAffinity 0xFF   # cores 0-7 bitmask
# or: an existing process -> (Get-Process workload).ProcessorAffinity = 0xFF

# 6. Quiesce: pause Windows Update, Search indexing, Defender real-time for
#    the duration (and RE-ENABLE after).
Stop-Service wuauserv, WSearch -Force
Set-MpPreference -DisableRealtimeMonitoring $true     # revert afterwards
```

Filesystem (Windows): **NTFS** is standard; **ReFS** for very large volumes
(integrity-stream/CoW changes write behaviour — account for it). Disable
8.3-name creation and last-access updates for IO tests
(`fsutil behavior set disable8dot3 1`, `... disablelastaccess 1`), and know
whether BitLocker is in the path (it adds crypto overhead to every IO).

## Verify before you measure

```text
load is ~0 before each run (uptime / top / Task Manager)
topology matches expectation (numactl -H / cpuset -g / lgrpinfo / Get-ComputerInfo)
governor/power plan is the performance one, and EPP (where present) reads back as performance
idle states are limited as intended on the pinned CPUs
explicit hugepages are allocated on the right node; THP is madvise (or what you chose, recorded)
SMT state is the one you meant to measure
the filesystem and mount options are what you intend, and recorded
no auto-update / indexing / telemetry / cron will fire during the window
```

## Afterwards

Revert everything you changed (re-enable updates, Defender, indexing, restore
the default governor/power plan). Record the exact tuning applied in the
results so the run is reproducible — an unrecorded tweak is an unreproducible
result. Hand the tuned, quiesced host to the `benchmark` skill.
