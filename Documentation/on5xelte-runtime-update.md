# on5xelte runtime identity and autonomous update path

The board identity is `validloader-j5prime`, with SoC label `Samsung Exynos 7570`.
The initramfs retains every original Alpine CPIO record. Its separate identity
files are applied by PID1 before USB SSH starts. The hardware lab reads hostname
from the kernel and SoC from the board identity file; it does not falsify CPU IDs.

## Restart handoff

`restart-source-lock.json` pins the exact upstream API and same-variant OEM
sources. Samsung `sec_reboot` sets PMU INFORM2 to SEC_POWER_RESET, INFORM3 to the
selected normal/recovery/download reason, then the Exynos handler writes SWRESET.
The board handler preserves this order, aborts on regmap errors and is restricted
to on5xelte. Power-off, charger policy and physical keys are outside this change.
The explicit `validloader-reboot` command requires the board handler to be bound.

The callback fixture executes the actual callback and mode parser with regmap
and delay mocks. It tests modes, order and early failure; ARM64 and sanitizers
run in Actions. This is not PMU emulation. Physical normal, recovery and download
transitions must be observed before recording them as usable control channels.

## BOOT update

`scripts/on5xelte-linux-boot-update.py` uses the existing strict USB SSH connection
array. Inspect is read-only. Apply requires a target/hash/size-verified candidate,
a known current BOOT and a physical storage-read qualification tied to the exact
running kernel notes hash. It identifies one named BOOT partition on the expected
Exynos eMMC controller and checks the previously qualified PIT geometry.

Before writing, it saves a complete BOOT backup on the host, matches the known
current image, checks the boot UUID again and verifies the staged candidate.
A lock and host-side write intent precede the single BOOT write. After fsync and
cache flush, a full direct readback must match both the candidate and the original
trailing bytes. An uncertain write is never retried or followed by a reboot.
No other partition, partition map or bootloader write is implemented.

The host fixtures exercise the actual updater state machine with mock SSH plus
real POSIX mount guards. They include missing storage, wrong board/geometry,
missing qualification, old-image mismatch, disconnect and corrupt readback.
They do not qualify the eMMC hardware or make a single-partition write atomic
against loss of power. Recovery and host rollback must remain available.

The current RAM-only kernel has BLOCK and MMC disabled. The updater consequently
refuses the live handset without writing. Next storage gate: exact-board eMMC
clocks/pins/timings, conservative read-only bring-up, repeated buffered/direct
comparison with preserved BOOT and partition geometry, then a BOOT-only trial.
Storage health reporting and the actual read method must be qualified first.

## GPU

The OEM names the Mali block at 0x11400000; the same-SoC mainline port describes
Mali-T720. Mesa documents Panfrost support for T720. This supports choosing
Panfrost for investigation, not claiming that acceleration works on this board.
The active minimal clock/display configuration has no qualified G3D power/clock
ownership or DRM render node. Preserve firmware scanout while establishing GPU
probe, memory mappings and actual rendering; native KMS/display takeover is a
separate gate. Do not raise frequency or voltage without verified protections.

Primary API coverage: https://docs.mesa3d.org/drivers/panfrost.html
Exact kernel/OEM/source acquisition records remain in the local research ledger.
