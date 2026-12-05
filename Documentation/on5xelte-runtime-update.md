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
All three have now been observed on this handset, with exact running-kernel
notes checks and a recovery BOOT prefix readback. The recovery wait expired
before later stable ADB observation; its transition latency remains unqualified.

## BOOT update

`scripts/on5xelte-linux-boot-update.py` uses the existing strict USB SSH connection
array. Inspect is read-only. Apply requires a target/hash/size-verified candidate,
a known current BOOT and a physical storage-read qualification tied to the exact
running kernel notes hash. It identifies one named BOOT partition on the expected
Exynos eMMC controller and checks the previously qualified PIT geometry.

Before writing, it durably saves a complete BOOT backup on the host, matches
the known current image and stages a hash-checked candidate and worker in RAM.
An identical candidate is a no-op. Host write intent precedes the sole launch.
The worker runs under nohup in its own session with independent standard I/O;
a mkdir claim refuses duplicate launches. It repeats device, boot UUID, geometry,
mount and candidate guards before writing. After fsync/cache flush, its full
direct readback must match both the candidate and unchanged trailing bytes.
An atomic receipt is published only after those checks. The host independently
reads the whole BOOT again and compares it with that receipt and its own inputs.

A lost launch reply or unavailable SSH is PENDING, not success. The tool can
resume only read-only observation using `--observe --state-dir <saved-job>`;
it never resends the launch or write. A failed/missing receipt retains the lock
and recovery evidence. The remote lock stays until reboot even after success,
preventing another update in that boot. No reboot is implicit. No other partition,
partition map or bootloader write is implemented. This does not make a single
BOOT partition atomic against loss of power.

Automatic writes also require both card lifetime estimates in the defined,
non-exceeded range and normal pre-EOL status. Unknown/unavailable or beyond-rated
estimates refuse before staging; the detached worker repeats that check immediately
before the write. Read-only observation of an existing job stays available when
health changes. No health override is implemented. Card health is a cached EXT_CSD
report, not a physical lifetime prediction; a normal pre-EOL value does not clear
an independently exhausted lifetime estimate. Physical deployment of a new image
on a handset beyond the policy requires a separate informed operator decision.

The host fixtures exercise the actual updater state machine with mock SSH and
execute the actual POSIX worker against regular files. They cover mount/identity/
qualification refusals, full backup/tail verification, a lost launch reply,
missing receipts, duplicate claims and damaged staging/readback. A real child
session completes after its parent session receives SIGHUP. Only the device
guard/path and cache-flush boundary are substituted in these file fixtures;
they do not qualify eMMC hardware. Recovery and host rollback remain required.

The accepted restart/touch image has BLOCK and MMC disabled, so the updater
refuses that handset session without writing. The new, separate `storage` DT
stage adds the exact-board eMMC controller and FSYS pinctrl from the retained
stock DT. `storage-source-lock.json` records the source contracts. The profile
omits the shared Exynos forced DDR/8-bit capabilities and requests one-bit
legacy SDR at at most 20 MHz. OEM timing fields are translated by their actual
bit definitions; no guessed rail or voltage-switch operation is added.

The initial firmware-policy retention profile enumerated the expected card but
sector reads failed; the OEM recovery path still reads the exact installed BOOT.
The next single-variable hypothesis restores the existing Exynos SMU initializer
while omitting its non-secure write permission bit for the 7570 compatible.
It requests reads only; hardware acceptance and the cause of the earlier errors
remain unqualified. The actual configuration function is exercised with MMIO/OF
mocks on native/ARM64 and under sanitizers before Image compilation. This proves
requested bits/order and unchanged behavior for other compatibles, not hardware.

The first physical gate remains card identity/capacity, BOOT geometry and repeated
full buffered/direct reads compared with the preserved current image. No filesystem
mounts or storage writes are introduced by the initramfs. Card health interfaces
must be read and their availability recorded; missing health data is unknown.
The DT/source gates and generic-board QEMU cannot qualify the Exynos storage
hardware. An SSH-independent write worker and a distinct, verified BOOT trial
remain prerequisites before declaring autonomous Linux updates operational.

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
