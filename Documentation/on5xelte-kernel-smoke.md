# ON5XELTE first-kernel experiment

## Accepted starting point

The standalone diagnostic at loader revision `33e1109` booted on the operator's
SM-G570F. A physical photograph shows board initialization, framebuffer output
and the final diagnostic-ready marker. The phone subsequently returned to its
matching TWRP. Every candidate boot-image byte was read back from the BOOT
partition prefix and matched. This establishes the diagnostic loader path;
it does not establish Linux entry, USB networking or Alpine boot on the phone.
Private photographs and partition captures are not repository inputs.

## Hypothesis and falsifier

A minimal ARM64 kernel can first reach an Alpine initramfs using the stock-derived
CPU/GIC/timer definitions and the inherited framebuffer, without probing storage
or board-specific power/peripheral hardware. The eventual physical acceptance
marker is `ON5XELTE ALPINE INIT REACHED`; loader text alone does not satisfy it.
The first phone trial remains bounded to one minute, then recovery re-entry.

The current workflow is the **separable QEMU gate only**. It compiles a pinned
official mainline `v7.4-rc5` kernel tree and boots the actual Alpine initramfs on
QEMU virt/Cortex-A53 with PL011. A missing-init negative control must panic and
must not emit the acceptance marker. The candidate must reach its init marker,
report the selected Alpine release/kernel identity and hold without panic.
Both commands, raw logs, configuration, compiler version and payload hashes are
retained. No Samsung bootloader, phone DT, framebuffer, PHY or USB is emulated.

This kernel/initramfs artifact is **not flashable**. The separate kernel-loader
workflow consumes a successful, checksummed kernel run, exercises relocation,
initrd DT patching and kernel entry through uniLoader on QEMU, then compiles the
phone loader with `devices/on5xelte/smoke.dts`. That DT contains only generic boot
primitives and the accepted firmware framebuffer, with the observed conservative
RAM limit and all stock declared carveouts retained. Native peripheral/provider
nodes are absent. Embedded bytes, runtime footprint and payload bounds are checked.
The first phone trial (`47e6427`) reached the handoff guard with EL1,
SCTLR `0x30c5183e` (M=0, C=1), CNTFRQ=0, then explicitly refused the jump.
Linux did not execute. The old rule that C=1 itself violated the boot protocol
is withdrawn: the versioned protocol requires MMU off and a clean Image at PoC.
The repaired path still refuses MMU-on entry or a changed framebuffer
address/format. On its Cortex-A53 targets it masks DAIF, disables C, cleans and
invalidates all data/unified levels by set/way, then cleans the copied Image,
initramfs and writable DT ranges to PoC by VA and invalidates the instruction
cache. It checks M=0,C=0 before branching; the other SCTLR bits are preserved.
The QEMU gate reproduces the old refusal under an explicit C=1 fixture and
requires the repair to reach the actual kernel/Alpine init under the same
fixture, in addition to normal entry. Test-only flags are forbidden in the
phone configuration. QEMU cannot validate physical Exynos cache coherency.
The physical display hypothesis remains untested for the Linux consumer.
The isolated repair run `47137497063` passed the normal handoff, legacy C=1
refusal and repaired C=1 handoff with the unchanged 7.2.11 payload. The separate
official 7.4-rc5 kernel/initramfs run `47137084616` passed its missing-init
negative control and actual Alpine init test. The default loader workflow now
pins that successful 7.4-rc5 input and repeats all handoff cases. Neither result
is a phone kernel boot. No old-kernel execution on the phone was observed;
the next hardware observation first distinguishes cache preparation from kernel
entry using their separate markers, then checks the requested new kernel.
Private packaging with `scripts/package-on5xelte-kernel-smoke.py` remains required;
neither raw-loader artifact is a Samsung BOOT image.
Do not reuse the J4 board DTS or enable its eMMC root, panel, PMIC or modem.
The smoke configuration omits block storage, networking, frequency scaling,
suspend and watchdog. SSH started from init is the subsequent network stage;
it is intentionally not claimed by this kernel/initramfs gate.

## Source-family ledger

### Observation after CACHE READY

The operator's next hardware run (`196f9f3`, official 7.4-rc5) stopped producing
visible output after `ARM64 CACHE READY`. This proves the loader checked M=0,C=0;
it does not prove Image entry, a kernel panic or a CPU hang. USB is absent by
design in this smoke payload. The phone returned to matching TWRP after the
earlier trial; the new trial's recovery return/readback remains separate evidence.

The next experiment changes only loader observation. Kernel Image/initramfs,
phone DT, placement, timer configuration and cache preparation stay unchanged.
An opt-in EL1 vector logger captures ESR/ELR/FAR/SPSR onto the loader's own stack,
prints them and holds; copied payloads/FDT magic, MPIDR and bounded CNTVCT reads
are checked/reported before the final branch. `BRANCH NEXT` is explicitly still
a loader marker. This does not supply a first-instruction Linux breadcrumb.

Falsifiers: copied-byte mismatch stops before entry; completed moving CNTVCT
reads disprove an inaccessible/stopped virtual counter at this boundary, not
timer-IRQ failure. A reported EL1 exception supplies its actual syndrome/PC.
Silence after BRANCH NEXT is still ambiguous: physical loader vectors/code and
framebuffer are not in the kernel's initial mapping, so the observer is only
reliable before MMU-on. Higher-EL traps, reset/deadlock and later console setup
remain outside its coverage. If inconclusive, a separate actual-primary_entry
framebuffer stamp is the next experiment rather than a speculative timer fix.

QEMU must still reach the actual unmodified 7.4-rc5/Alpine init on normal and C1
entries. A separately labelled fixture changes only the first Image instruction
to `BRK #0x531`; it must be caught with ESR `f2000531` and ELR `50000000`, with
no init marker. CI restores the original Image and verifies embedded bytes before
building the phone candidate. The BRK fixture is never a phone payload.

Source refresh: exact `fe6ff8d5` head.S and pi/map_kernel.c retain inherited EL1
vectors until `__primary_switched`; EFI earlycon rejects absent EFI screen-info,
and simplefb initializes later. Stock/OEM CPU affinities/PSCI agree with the smoke
DT. OEM `7f38891` uses DT26MHz before CNTFRQ and splits clocksource/clockevent
between architected timer and MCT; that difference is not yet a demonstrated
failure. Lore's 2026-11-20 early FDT mapping barrier discussion is relevant, but
the candidate already contains the discussed DSB/ISB, so no barrier fix is added.
The prior mobile/distribution/AOSP/boot-model ledger remains applicable; no
peripheral/clock/voltage change is justified by the observed last loader line.

Consulted sources are pinned below; queries establish only their stated scope.
Access failures remain gaps, not negative support verdicts.

| Family / question | Consulted source | Finding / boundary |
| --- | --- | --- |
| Existing port inventory | This fork at `33e110999206b8673db0b3decab11b25f09875fe` | Working diagnostic; embedded ARM64 payload, DT and ramdisk support already exist. No accepted Linux phone boot. |
| Stock board authority / OEM | Hash-verified private stock BOOT and live recovery DT; earlier OEM register source `awab228/OmerKernel@7f38891b4b11370a58c58df8ab9e2f2e08f834d8` | CPU/GIC/SMC PSCI/timer and memory reservations available. Runtime lower-bank limit is more conservative than the stock file. An exact GPL release match to the installed stock kernel remains a gap. No J4 board wiring is assumed. |
| Samsung/Linaro mainline collaboration | Upstream `MAINTAINERS`; Samsung SoC tree; `torvalds/linux@d06ce6f1eb5eeffd4ebcfde345dc34a98131d106` | Samsung SoC maintainer/list/Patchwork route identified. Inspected upstream Exynos DT inventory has no 7570 target; this is not whole-ecosystem absence. |
| Maintainer mirror | `krzk/linux@6628e7d4c6b25c8d18f1345e3a20d21829aae7e4` | Inspected DTS/clock directories provide no 7570 target. Mirror is not the official maintainer tree. Current linux-next access failed; old mirror next snapshot rejected as current evidence. |
| Lore / Patchwork | Lore exact `exynos7570`, `on5xelte`, `j4lte`, model-name queries; Patchwork project 81 scoped queries | The 7570 hits concern U-Boot DW-MMC testing on Exynos850 E850-96, not a Linux 7570 board port. No applicable board-enable result in those exact queries. |
| External same-SoC work | `manoedinata/debian_rootfs_j4lte@c764cbc1427564cdef191af139ab49bdf2c5474c`; `.gitmodules`, mainline tools and TODO | Supplies source/config/packing leads. Author reports unexplained corruption during large mainline package installs; this is not storage qualification. |
| Previous kernel candidate | `manoedinata/linux@d3ea45613b621fe94bf77735ad3ccfeec168954c` | Mainline-based 7.2.11 tree used for the initial QEMU gate and isolated handoff-repair gate. Its Exynos7570 peripheral additions are not enabled by the generic smoke configuration. |
| Selected kernel candidate | `torvalds/linux@fe6ff8d5d675c01793b9f051d16055dd4aa75244`, annotated tag `v7.4-rc5` object `c8cbaa094f4f7cc4e4d5a1e3ea7be5dfb362dcbb` | Official upstream release candidate, 2026-11-29. CI checks the tag object, peeled commit, requested/resolved configuration and actual kernelrelease. The minimal generic boot configuration, phone DT and Alpine input stay fixed. No claim of upstream Exynos7570 peripheral support. |
| Older sibling kernel | `manoedinata/linux@6199cc3646932d51f8a386f3c5c2bff270828468` | 6.12.112-based source corroborates generic boot definitions; not the current build input. Complete patch inventory was not established from a truncated compare API. |
| Kernel/tooling docs | Selected tree `Documentation/arch/arm64/booting.rst`, Kconfig, boot Makefile; simple-framebuffer source/binding | ARM64 entry, placement and framebuffer contracts inspected. Each requested Kconfig symbol must exist and resolve before compilation. |
| AOSP / Android image format | Existing private stock header validation and previously inspected device image tools at `asarr22/android_device_samsung_on5xelte@6546618ffec76a1c6e204cf7c97c556292d89798` | Legacy Samsung image/DTBH contract already validated by actual diagnostic boot/readback. Kernel-stage packaging is not yet performed. |
| postmarketOS / Nura | pmaports `04a0b9c09c8ed5ae5ad9abe30a0f65f16f3197eb`; J4 wiki oldid111390; SoC wiki oldid98965 | Inspected J4 package is downstream 3.18.140, not the selected mainline candidate. Exact ON5XELTE package/title/MR queries found no result within inspected scope. Wiki mainline=no does not disprove the external tree. |
| Halium / UBports / Mobian | GitHub code queries `exynos7570 org:Halium`, `org:ubports`, `org:mobian1` | No match returned in these scoped queries; not proof no external adaptations exist. No applicable recipe adopted. |
| General distributions | GitHub code queries `on5xelte repo:mobile-nixos/mobile-nixos`, `exynos7570 repo:NixOS/nixpkgs` | No exact match returned; no independent boot recipe found in this coverage. |
| Alpine userspace | Official aarch64 stable release index; aports `a348eb207a68a234146d0c9b302f80495b99bc5c`; initramfs documentation | Minirootfs release/file/hash pinned in CI. Dropbear init service source inspected for later stage. One Dropbear APKBUILD fetch timed out; SSH wiki URL returned 404, so those are not evidence. |
| Apple / firmware-boot / Windows Phone | Boot-model applicability assessment | Not applicable: demonstrated retail Samsung Android boot-image/TWRP path, not iBoot, UEFI/ACPI or Windows Phone chain. |
| Component documents | Exact-kernel ARM GIC, ARM64 boot protocol and simple-framebuffer implementation/binding; stock DT | Sufficient source authority for this generic boot/QEMU experiment. Full handset schematics and unprobed peripherals remain outside this experiment; no guessed regulator/clock/panel writes are introduced. |
| Handoff repair / requested next kernel | `torvalds/linux@fe6ff8d5d675c01793b9f051d16055dd4aa75244` (`v7.4-rc5`), `Documentation/arch/arm64/booting.rst`, `arch/arm64/kernel/head.S`; `u-boot/u-boot@ece349ade2973e220f524ce59e59711cc919263f`, `arch/arm/cpu/armv8/cache.S`, `cache_v8.c` | ARM64 PoC/MMU/interrupt contract and Cortex-A53 cache maintenance sequence. Existing board-source ledger is retained; no peripheral changes. Fix is first exercised with the existing kernel input, then the kernel upgrade is a separate change. Official tag and kernel.org release index agree on 7.4-rc5, dated 2026-11-29 (checked 2026-12-03); this is a release candidate. |

The official Alpine archive URL and immutable hashes are recorded in the build
script/manifest. No private stock image, serial, calibration or SSH private key
may enter source, workflow inputs or public artifacts.
