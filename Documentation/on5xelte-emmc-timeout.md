# Exynos7570 eMMC extended timeout correction

This follows the FMP initialization experiment. The FMP-only candidate boots,
enumerates the card, but cannot read the partition table at its default legacy
clock. It is not accepted storage support or a full-speed result.

## Physical discriminator

On the same running kernel, lowering only the card clock allowed the partition
table to be read. Three complete BOOT reads (direct, buffered, direct) then
agreed and matched the installed candidate prefix. No storage filesystem was
mounted and no NAND data was written by these tests.

At the original clock, CMD17 was accepted with a ready/TRAN response, but the
data phase timed out. The card CSD yields a 150 ms read timeout. The generic
DesignWare encoder puts zero in bits 10:8 for the resulting counter, whereas
the OEM Exynos driver treats those bits as a separate extension field.

Before running the contrast, the predicted counts and results were recorded.
At the original clock, both a 200 ms timeout and a timeout only 100 ns above the
original request read the same BOOT sector correctly. The latter changes the
extension field from zero to one without a meaningful added latency allowance.
The observed clock ladder agrees with that field interpretation.

This establishes the timeout-encoding defect for the tested configuration;
it does not certify high-speed timing, rails, HS200/HS400 or write operation.
The worn-card automatic updater refusal remains in force.

## Minimal permanent change

Only the Exynos7570 compatible selects the new encoder. It uses extension one
for the base counter range, rounds upward to eight clocks, and saturates to the
existing maximum encoding outside that range. The OEM and mainline extended
decoders agree for the two selected encodings. The existing Exynos extended
getter provides the watchdog duration, and the existing extended-timeout error
quirk handles the controller's missing DTO on data errors.

Other Exynos and ARTPEC8 callback selections remain unchanged. Bus width,
frequency ceiling, pinctrl, voltage and FMP policy are unchanged in this step.

## Mandatory checks

The timer fixture executes the actual setter and getter C with explicit MMIO
mocks. An independent arithmetic oracle checks rounding, base/max encodings,
zero/divider boundaries, saturation and the clock-dependent regression. Native,
ASan/UBSan and ARM64 Cortex-A53 QEMU-user checks run in CI, before Image build.
All previous binding, actual-loader, authentication, touch and SMU gates remain.

A new physical boot must enumerate named BOOT at the default clock and pass
three full direct/buffered/direct reads with identical hashes and no new MMC
errors. The earlier runtime clock workaround does not count as that acceptance.
Only after this passes should width and high-speed modes be qualified separately.

Pinned OEM/mainline file identities are in `storage-source-lock.json`.
Private physical captures stay outside the repository.
