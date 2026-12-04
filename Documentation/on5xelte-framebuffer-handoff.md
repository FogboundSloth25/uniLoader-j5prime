# Firmware framebuffer handoff audit

The physical `3b9a0e2` green **MMU ENABLED** checkpoint intentionally stops after
`__enable_mmu`. Its unconditional renderer branch ends in WFE/backward branch;
normal DT/device initialization is not reached. That physical checkpoint is
accepted separately from later console or userspace execution.

## Reproduced later failure

Actions run **47293570475**, source `6fad54d`, exercised actual validloader and the
retained Linux v7.4-rc5 Image with only the diagnostic branch replaced by NOP.
The enabled simplefb consumer failed with **No memory resource / -EINVAL** despite
correct geometry and a successfully reserved no-map region. UART-only controls
had not exercised this consumer previously.

The cause is missing `/chosen/ranges`. In Linux
`fe6ff8d5d675c01793b9f051d16055dd4aa75244`, `drivers/of/address.c:of_translate_one`
rejects absent ranges on ARM64. An empty property enables identity translation.
`of_address_count` otherwise reports no translated resources, so the chosen
platform device exists without IORESOURCE_MEM and simplefb fails before mapping
or registration. The original phone DT has this same missing property; a later
phone probe failure is source-predicted, not a measurement past its early hold.

`devices/on5xelte/smoke.dts` now adds only empty `ranges;` to chosen. Address,
format, stride, geometry, no-map extent and all other DT properties are retained.
Existing checkpoint artifacts freeze their original DT and are not retroactively
fixed by changing this source: future candidates must compile or explicitly
select the corrected DT and verify its embedded properties.

## Matched software controls

Actions **47294781389**, source `36003d4`, passed all three:

| QEMU fixture | Actual result |
| --- | --- |
| Consumer disabled, ranges present | No bound framebuffer, zero buffer unchanged; original test init reached |
| Consumer enabled, ranges absent | Reproduces No memory resource/-EINVAL, no binding or pixels; original test init reached |
| Consumer enabled, empty ranges present | simplefb bound, 720x1280x32/stride2880, framebuffer VT bound, tty0 writes changed4257 bytes; original test init reached |

All cases share the exact retained kernel with the same one-instruction NOP and
one observer initramfs. No kernel rebuild is performed. The observer preserves
all original initramfs records, adds `/audit-init`, measures platform binding,
VT and console state, hides the VT cursor, and handshakes around one tty0 line.
QMP saves framebuffer bytes before and after that line **before** original /init
is released. The pixel change occupies x[0,319),y[2,12); the RAM-derived preview
shows `VALIDLOADER FRAMEBUFFER HANDOFF VERIFIED`.

The rig uses actual validloader raw binaries with production link/header/cache
settings, but substitutes QEMU virt/Cortex-A53/GICv2/PL011/PSCI/RAM and compatible
DT cell encoding. It does not emulate Samsung SBOOT/TrustZone/DECON/panel. Late
PTEs are not walked in this fixture. Physical continued scanout, later phone
kernel initialization and SSH remain unqualified.

`CONFIG_FB_DEVICE=n` removes fbdev char, graphics-class and proc interfaces;
internal fbcon remains usable. Do not require `/dev/fb0`, graphics/fb0 or /proc/fb
for this kernel. The original Alpine-based `/init` is a RAM-only marker script
with a holding loop, not normal service startup; networking/SSH are not enabled.
