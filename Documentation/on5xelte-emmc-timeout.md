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
decoders agree for the two selected encodings. The existing Exynos extended decoder provides the card-wait component.
A 7570-only wrapper adds the payload/framing wire clocks for the whole transfer
to the software watchdog; this does not relax the hardware inactivity timer.
The existing extended-timeout error quirk handles missing DTO after data errors.

Other Exynos and ARTPEC8 callback selections remain unchanged. Bus width,
frequency ceiling, pinctrl, voltage and FMP policy are unchanged in this step.

## Mandatory checks

The timer fixture executes the actual setter and getter C with explicit MMIO
mocks. An independent arithmetic oracle checks rounding, base/max encodings,
zero/divider boundaries, saturation and the clock-dependent regression. Native,
ASan/UBSan and ARM64 Cortex-A53 QEMU-user checks run in CI, before Image build.
All previous binding, actual-loader, authentication, touch and SMU gates remain.

A later large-block read on the old kernel returned success after retrying
software watchdog timeouts. That throughput result was rejected. The common
watchdog can expire before the minimum wire time of a large one-bit transfer;
the timer-only candidate was therefore held before any device write. The
fixture now also executes the actual common watchdog-arm function and proves
that its 7570 deadline includes the card wait and the complete framed payload.
The mandatory physical check includes large direct reads and rejects new MMC
warnings even if the block layer eventually reports success.

A new physical boot must enumerate named BOOT at the default clock and pass
three full direct/buffered/direct reads with identical hashes and no new MMC
errors. The earlier runtime clock workaround does not count as that acceptance.
Only after this passes should width and high-speed modes be qualified separately.

Pinned OEM/mainline file identities are in `storage-source-lock.json`.
Private physical captures stay outside the repository.

## Physical one-bit acceptance and next width experiment

Source 5d1fe6b was flashed once to BOOT on the SM-G570F. At an ordinary boot,
the card and all partitions enumerated without a manual clock override. Three
complete 32 MiB BOOT reads (4 KiB direct, 4 KiB buffered, 1 MiB direct) matched
each other and the installed image prefix, with no MMC errors. One subsequent
on-phone O_DIRECT read to /dev/null took 24.81 s (1.290 MiB/s). Cached ios was
legacy one-bit, 20 MHz requested and 10.918 MHz actual. This is a BOOT-window
read result; it does not qualify writes, the entire card, endurance or full speed.

The next candidate changes only the data pin list to the stock DATA0..7 route
and bus-width to eight. The 20 MHz ceiling, legacy timing, pulls, drive, rails,
FMP and both timeout fixes remain unchanged. CI reuses the independently hashed
compiled Image only after patch/config equality; phone DTs and schemas are
validated anew. Physical acceptance requires eight-bit negotiation at the same
clock, unchanged kernel notes, repeated small/large direct and buffered BOOT
hashes, and no MMC warning even if the read returns success. High-speed and
tuning are separate later experiments. Worn-card automatic writes stay refused.

## Eight-bit acceptance and separate high-speed SDR trial

Source 4e8e061 selected eight-bit legacy mode on the phone. The same three full
BOOT captures agreed without MMC errors. On-phone direct reading took 3.29 s
for 32 MiB (9.726 MiB/s), versus 24.81 s for the one-bit baseline. The driver
clock-programming log and CMU tree retain the same clock. The cached actual_clock
field disappeared after a width-only setup_bus call; pinned common code resets
it before a conditional clock update. This reporting limitation is recorded,
not treated as a zero-frequency or electrical measurement.

The next DT-only trial adds cap-mmc-highspeed and raises max-frequency to 52 MHz.
The privately captured card type includes HS52; the pinned core selects MMC HS
timing from that intersection. Width, pins, SDR sample0/drive2/div3, rails, FMP,
Image and timeout fixes stay unchanged. Acceptance requires MMC HS timing, eight
bits, an increased programmed clock, exact repeated BOOT hashes and no MMC
errors, followed by a local direct-read measurement. No DDR/HS200/HS400 capability
is enabled. Writes and worn-media endurance remain unqualified.


## HS SDR acceptance and HS200 candidate

Source5d8a43b passed physical MMC HS SDR8-bit qualification: requested52MHz,
last programmed43.671875MHz, three matching full32MiB BOOT reads at4KiB
direct/buffered and1MiB direct IO, no MMC errors. A phone-local32MiB direct
read took0.84s (about38.1MiB/s). This is one BOOT window, not full-card cold
NAND, endurance, write bandwidth or HS200 qualification.

The next coherent change is7570 HS200 only. Exact pinned OEM source uses
sample0/drive3/div3 and preserves tuned_sample during HS200 set_ios. The
7570-specific path follows that policy and clears OEM ULP bits30/19 plus
fine-drive bits23:22 and fine-sample bit6 only for HS200; non-HS200 policy delegates to the unchanged generic
set_ios. The existing eight-phase CMD21 algorithm selects the sample and
reports its actual candidate mask and CLKSEL. An empty mask remains-EIO.
Missing or invalid HS200 timing rejects probe before registration.

The board DT advertises only HS2001.8V,8bits,max200MHz. Existing clock tree
predicts174.6875MHz, to be verified on hardware. No HS400 or DDR52 capability
is advertised. Exact OEM regulator-framework evidence reported VQEMMC
enabled at1.8V. This bring-up retains that firmware-powered rail; it does not
program the PMIC or claim an external voltage measurement. Cached MMC ios
alone is not evidence of the physical voltage.

Actual extracted C fixtures cover missing/malformed timing, wrong divider,
all tuning masks/start phases, empty windows, wrong opcode and phase
retention. Native/sanitizers/ARM64-in-QEMU run in CI before a fresh Image
build. These are explicit OF/MMIO/clock/command mocks, not a phone hardware
model. Physical acceptance additionally requires exact running Image,
HS2008bit mode, real CMD21 mask and sample, increased clock, matching BOOT
captures and no new MMC errors. No automatic Linux BOOT writer is enabled.

Predecessor c969 was withheld before any phone write: its timing mask omitted
the OEM fine-drive field bits23:22. The corrected fixture explicitly starts
with nonzero fine-drive bits and requires zero after HS200 setup; it rejects
the predecessor actual C and passes the corrected code.
