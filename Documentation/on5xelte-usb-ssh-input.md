# SM-G570F USB SSH and physical keys

Experimental follow-on to the physically accepted four-core early-framebuffer
build642170e. Kernel: torvalds/linux v7.4-rc5,
fe6ff8d5d675c01793b9f051d16055dd4aa75244. All Image builds and QEMU executions
run in GitHub Actions. This document describes gates, not hardware success.

## Accepted starting point

The exact phone reached Alpine /verbose-init with four native Tux,
CPU_ONLINE=0-3 and four processor records. Its return to on5xelte TWRP3.7.0_9-0
and12169232-byte BOOT prefix02d75ed7dd8d84b752ea912c96496d80ea410d3be1977b41711537e55f963432
were verified. Keep that image as rollback. USERDATA, RECOVERY, PIT, bootloader
and device-unique partitions are outside the write scope.

## Source and hardware contracts

- source-lock.json pins the same-SoC community origins and exact upstream base.
  Current upstream DWC3/7870 PHY code is retained;7570 MIF/FSYS/PERI clock data
  and matched IDs are carried from99365ca3. Its real20MHz WPLL and60MHz UTMI
  clock are distinct from the26MHz oscillator. No WLBT driver/firmware runs.
- USB DWC3 is at0x13600000/SPI230, PHY0x135c0000, PMU0x11c80000.
  The PMU is a generic7570+syscon provider, without an unverified Exynos7
  power-policy fallback. PHY isolation uses the existing7870 BIT1 path.
- USB supply handles explicitly model **firmware-retained, uncontrollable**
  sources. They specify no voltage, GPIO, clock or power-domain operation.
  They do not identify a PMIC output or measure3.3V/1V. Failure of inherited
  power invalidates this temporary contract. No VBUS sourcing is enabled.
- Volume up is GPA0-7/KEY_VOLUMEUP115; volume down GPA2-3/KEY_VOLUMEDOWN114.
  Exact stock and captured runtime DT agree. Both are active-low,10ms debounce;
  EINT function15/pull3/drive0 are retained. GPIO flag0xf is translated to
  GPIO_ACTIVE_LOW, rather than copied as unrelated modern flags.
- Volume up uses SPI7. Volume down uses EINT19 through multiplexed SPI16.
  Pinctrl alias0 must select the actual7570 ALIVE table; MIF is alias4.
- Power is S2MPU06 over SPEEDY0x10510000. GPA0-5/SPI5 is the **shared PMIC IRQ**,
  never a GPIO KEY_POWER. PWRONR/INT1bit1 emits pressed1; PWRONF/bit0 released0,
  correcting the J4 consumer against exact-board OEM code. STATUS1bit0 is read
  with error checking at input open. No automatic shutdown/suspend policy runs.
- The PMIC slice registers no regulator/charger/fuel-gauge/RTC child. Shared
  read-to-clear acknowledgements remain necessary to release its IRQ. These
  reads and IRQ mask writes are actual side effects; they are not DVFS or
  charger-policy enablement. Short press/release only for initial qualification. Exhausted SPEEDY retries
  disable only this PMIC parent IRQ once until reboot, including generic
  regmap status-read failures; pre-hook return values alone are ignored by
  the pinned framework. No generic IRQ-framework behavior is changed.

The entire original verified2020MiB RAM-bank map and every firmware/no-map
exclusion remain. Reserved firmware memory is not free RAM to reclaim.

## SSH runtime contract

The original517CPIO records remain byte-identical. Three authenticated,
SHA256-locked Alpine3.24/aarch64 APK runtime payloads provide Dropbear2026.91-r0,
utmps-libs0.1.3.3-r0 and skalibs-libs2.15.0.0-r0; original musl/zlib remain.
This explicit RAM-test overlay does not update the original APK database.
No package-manager operations or persistent mounts run on the phone.

A key-neutral CI phone template refuses the server. Private packaging appends
only /root/.ssh mode0700 and one authorized Ed25519 public key mode0600/UID0.
Client private keys remain on the task host. The server creates a fresh Ed25519
host key in /run using initialized randomness, with no fallback private key.
Dropbear disables passwords and forwarding, and binds both172.31.57.2:22 and
SO_BINDTODEVICE vldusb0. Only one DWC3 UDC with the qualified OF translation to0x13600000 may be bound.

The Linux host test uses a single ECM function, locally administered test MACs
02:76:6c:64:00:01(device)/02:76:6c:64:00:02(host), and Linux gadget test VID/PID
1d6b:0104. These are laboratory identifiers, not a production assignment.
The runtime host public key appears on the console and in USB iSerial before
first enumeration. Host trust is anchored to the already identified physical
USB port/device session, then strict SSH host-key checking. Arbitrary network
keyscan output is never accepted as identity proof. Keys change after reboot.

The host helper correlates physical USB path, VID/PID/product, netdev ancestry,
cdc_ether driver and MAC before optionally adding only172.31.57.1/30. It rejects
route conflicts and USB-session drift. No default route, DNS, NAT, forwarding,
unrelated interface or global SSH trust is changed. Retain the recorded prior
interface state for cleanup; disconnecting the gadget removes its netdev.

## CI and physical acceptance

CI checks symbol existence/resolved values, pristine patch application, changed
binding schemas and touched provider objects before full Image compilation.
The prior actual-loader earlycon/NC/PTE/handoff/1-and4nativeTux/scroll/cache/
exception controls are rerun against the changed kernel. A separate actual-loader
fixture exercises the real SSH service and rootfs with an explicit virtio-net
substitution for unmodeled Exynos USB hardware. It requires real authentication,
wrong-key rejection, no offered password methods, wrong-host-key rejection,
PTY,64KiB transfers in both directions, repeated connections with one boot_id,
qualified second-interface isolation and fail-closed missing authorization. Ephemeral CI private
keys and post-key-generation guest RAM must never be exported.

Three standalone phone DTs are validated and packaged as key-neutral templates:

1. USB ECM+SSH only; input provider code compiled but no input DT nodes.
2. Same Image/rootfs plus exact volume input nodes.
3. Same Image/rootfs plus SPEEDY/S2MPU06 power input nodes.

One physical variable per BOOT write. Before each: matching recovery/current
BOOT prefix, candidate/rollback checksums, explicit notification, adb reboot
download, fresh same-port USB identity and accepted PIT geometry/hash, then
one BOOT-only upload. Never retry an uncertain write blindly.

Physical USB acceptance is bidirectional traffic and authenticated SSH on the
actual phone, with kernel/CPU/memory identity. Each real button must then show
only its own EV_KEY115/114/116 press1/release0 and SYN_REPORT, no stuck state,
IRQ storm or spurious shutdown. Registration/DT compilation is insufficient.
Record matching recovery return/readback after each tested candidate.

## CPU frequency remains a distinct work item

Four-core SMP is physically proven. CPU DVFS is not. No CPUCL0 or7570 TMU
provider exists in the selected upstream/same-SoC pin. Stock uses ECT/ASV and
shared BUCK1 for CPU/MIF/INT/DISP/CAM. Do not paste guessed OPP voltages, use a
sibling PMIC or label a nominal PLL calculation as measured CPU execution rate.
Even divider-only changes affect bus/debug/counter descendants and lack safe
ratio/ownership proof. Preserve firmware rates until the real clock, shared
rail votes and calibrated thermal/protection path are implemented and qualified.

## Continuation after the first runtime failure

CI47354265437 at8f8ec985 compiled the touched objects and Image and passed all
eight inherited controls. Verified artifact15851846500 is111133392bytes,
SHA2562b9bce33d690888a139e94e3978a444a137499aba173c80a91f849abe0832d50;
its Image is4c5402021ee05c254e6e70ae8bf973e43156ccb2d9358fa4b4be0a7c14faecbe.
The first SSH fixture passed authentication/negative-auth checks and then failed
PTY output. The continuation holds its PTY input open instead of inheriting CI
EOF, retaining the same required /dev/pts assertion. This is a falsifiable test
stimulus repair, not yet a claim that PTY works.

Binding examples also contained genuine diagnostics despite make returning0:
the PMIC example had wrong parent address cells, and the SPEEDY example carried
an unrelated regulator child with no IRQ. A separate YAML-only patch corrects
the examples; diagnostics now fail closed. No compiled C/header/Kconfig changed.
The default continuation verifies the pinned ZIP/Image/config/patches and source
boundaries, inherits completed compile/eight-control gates, and runs the
remaining binding/SSH/phone-DT stages. Dispatch fresh_kernel=true only when the
compiled inputs change. Full raw inputs and the first failed logs remain retained.

CI47360517848 confirmed PTY and both64KiB transfer directions. Its next
assertion was an invalid local-loopback isolation hypothesis: a local process
reached the phone's own assigned address. This does not model another ingress.
The replacement fixture has two MAC-identified virtio NICs, a second link with
its own source subnet/return route, and a CI-only **unbound** server as positive
reachability control. Only after that server authenticates through the second
link may rejection of the device-bound server qualify isolation. No second
server or second physical interface is started by the phone image.

The corrected schema database from47360517848 is also retained and reused
when its binding patch matches. The standalone DT context contains only seven
source-hashed public header records, including the original input-header
symlink; it is not a substitute kernel build. The second-link control checks
its peer source address and that link's RX counter before interpreting a
negative probe. Only changed network-fixture/rootfs behavior is re-exercised.

The old recovery-specific13600000.dwc3 selection is withdrawn. Mainline names
its UDC from the controller platform node, so a usb@0 child need not retain
that suffix. The selector checks the actual snps,dwc3 node,7570 wrapper,
address/size cells, reg/ranges translating to0x13600000, and dwc3 driver. The
compiled config has OF_KOBJ=y. Offline fixtures derived from the compiled phone
DT exercise both names and reject wrong addresses, types, drivers and ambiguous
controllers. This validates identification software, not physical USB operation.

The minimal baseline had SYSCTL disabled, so /proc/sys/kernel/random/boot_id
was absent. SYSCTL is now explicitly required. Initial SSH commands fail on a
missing UUID, validate its format, and record every reconnect outcome before
asserting the same kernel boot UUID. Configuration changes require a fresh
Image and all loader/SMP controls; use the workflow fresh_kernel input or an
explicit [fresh-kernel] commit marker. Runtime-only changes retain cache mode.

Phone DT preprocessing uses Kbuild's -undef -D__DTS__ convention. Without
-undef the compiler's linux macro changed linux,code into1,code; strict schema
validation rejected that volume-key DT before any hardware write. All three
DT variants now pass the pinned schema locally. Continuations preserve old
partial phone outputs separately and may recover the identical binding
database from a second digest-pinned archive without rebuilding the Image.


## Physical ECM ifname failure

The phone reached /usb-ssh-init with CPU_ONLINE=0-3 and four processor records,
then selected the OF-qualified13600000.usb UDC and printed Invalid argument.
Inspection of the exact kernel's u_ether.c/gether_set_ifname proves the runtime
literal vldusb0 is invalid here: configfs requires exactly one %d template.
Write vldusb%d before binding; retain the post-bind vldusb0/sysfs checks.
Each configfs write now emits attribute-specific before/success/failure markers,
including UDC bind. The source-hashed native predicate test rejects the old
literal and invalid templates, while a /dev/full shell test verifies the
attribute-specific failure path. Neither test emulates configfs or USB hardware.
The virtio SSH fixture remains an explicit physical USB substitution. A new
ECM enumeration, traffic and SSH test on the handset is still required.

## First physical ECM SSH acceptance: b98882b

On December4,2026 the USB-only image from successful CI47391727264 was
uploaded to BOOT once after matching TWRP/current BOOT and a fresh exact PIT
check. The handset enumerated1d6b:0104 on its established physical connector.
The real gadget reported UDC13600000.usb configured and ifname vldusb0.
The runtime script hash matched the packaged source. Real key-authenticated
SSH, PTY,64KiB transfers in both directions and three independent reconnects
with one boot UUID passed; CPU_ONLINE=0-3 and four processor records remained.
No panic/Oops/BUG/WARNING:CPU signature was observed in captured kernel logs.
This does not qualify input, suspend, USB role switching or rail ownership.
The vbus/vbus-boost dummy-supply warnings remain an explicit limitation.

Host NetworkManager auto-applied an existing pmOS USB profile with a separate
172.16.42.2/16 address. Keep it: optional --preserve-existing-ipv4 allows only
nonoverlapping preexisting addresses. --configure --network-manager uses a
**temporary active-device** address addition instead of sudo and retains the
original profile. Save original interface/routes before changing anything and
observe asynchronous address/route application before SSH; never repeat a
write because an immediate route lookup races NetworkManager. No default
route, DNS, VPN rule, NAT, forwarding or persistent connection profile changes
are required. Phone-only /30 configuration remains scoped to the qualified
USB interface. Return to recovery and post-flash raw BOOT readback are still
pending; Linux is intentionally left running with SSH available.
