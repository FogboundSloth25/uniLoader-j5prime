# SM-G570F eMMC FMP initialization experiment

This is a conservative read-path candidate, not accepted storage support and
not a speed result. Keep the existing one-bit legacy SDR/20 MHz ceiling.

## Evidence and authority

* Mainline kernel source is pinned to
  `fe6ff8d5d675c01793b9f051d16055dd4aa75244`.
* OEM source is pinned to `awab228/OmerKernel`
  `7f38891b4b11370a58c58df8ab9e2f2e08f834d8`. Its
  `include/linux/smc.h` defines FMP call `0xc2001810`, SECURITY `8`,
  EMMC0 FMP base `0x13541000`, DESC_OFF `0`, DESC_ON `1`.
* In the OEM MMC driver, descriptor format and structure size share the same
  encryption Kconfig condition: DESC_ON corresponds to the extended 128-byte
  descriptor; the no-crypto branch uses DESC_OFF and an ordinary 32-byte one.
  Mainline's ordinary 64-address-bit IDMAC descriptor is 32 bytes.
* The installed working recovery binary was independently checked against the
  retained RECOVERY image. Its cfg_smu instruction stream selects DESC_ON and
  writes the OEM `0xf1` MPSCTRL0 bypass mask. No live secure state was read from
  this disassembly; it establishes code and ABI, not successful execution.
* OEM debugfs `regs` prints register offsets as constants in this pinned
  source, not actual register values. Do not use it as live SMU evidence.
  `/dev/mem` is unavailable in this recovery; direct MMIO was not attempted.
* Prior candidate `f5862dc` preserved firmware SMU state: card enumeration
  worked, sector reads failed. Candidate `9229c1d` programmed `0x61` without a
  descriptor-format handshake: card initialization timed out. The proposed
  NAND read-only interpretation of that mask is withdrawn.

## Single initialization-policy hypothesis

Configure the firmware for the same ordinary descriptor contract that mainline
actually uses, then apply the OEM full bypass mask. This is a coherent SMU/FMP
initialization change; no timing, voltage, width, pin or clock change is bundled.
A failed firmware call stops probe before SMU writes. Permission readback must
match the requested low byte; errors propagate from init/runtime resume.
Only SECURITY/format selection is called: no key-store/set/clear operation.
Other Exynos variants retain their original no-firmware-call `0x71` path.

The mask is NOT a read-only protection mechanism. CI cannot prove firmware
semantics, real MMIO effects, DMA, media integrity or physical throughput.
Read-only experiment policy is enforced separately. The autonomous writer's
existing health refusal is unchanged; no storage filesystems are mounted.

## Falsifier and acceptance order

1. Exact candidate kernel notes and physical SSH session must match first.
2. Require firmware format success, SMU readback, MMC enumeration and named
   BOOT geometry. Missing evidence is failure, not skip.
3. Read-only direct/buffered/direct full BOOT captures must agree, and the
   candidate prefix must match. Stop at the first card/read failure; preserve
   full dmesg. No repeat flash or blind retry on transport uncertainty.
4. Only then consider width/timing in separate controlled experiments.
   HS400 in OEM logs is a reference, not a mainline performance claim.

The actual setup function is tested natively, with ASan/UBSan and on ARM64 under
QEMU using explicit firmware/OF/MMIO mocks. Negative cases cover rejected
firmware, bad layout and mismatched readback; source gates check error propagation.
All full kernel builds and QEMU executions remain GitHub Actions work.

## Subsequent physical outcome

The FMP-only experiment enumerated the card but failed default-clock sector
reads. A runtime clock reduction enabled three matching complete BOOT reads.
A subsequent same-clock command contrast isolated the timeout encoding; see
`on5xelte-emmc-timeout.md`. Neither this FMP setup nor the reduced-clock test
establishes full-speed or write support.
