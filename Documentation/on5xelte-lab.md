# validloader Hardware Lab and automatic USB SSH

This runtime replaces the one-shot RAM SSH test init. The existing accepted
kernel, four CPU configuration, firmware memory reservations and framebuffer
handoff remain unchanged in this stage. No storage, charging, clock, suspend
or voltage policy is introduced. TWRP remains a separate recovery OS with ADB;
our Linux USB SSH service does not run inside TWRP or Download Mode.

## Unattended USB lifecycle

PID1 starts independent USB and UI supervisors on every Linux boot. Dropbear
runs indefinitely with key-only login and both source-address/interface binding.
No 90-second observer window controls network availability. A daemon exit is
restarted with bounded exponential backoff. The first initialized-randomness
Ed25519 host key is reused across service restarts within that boot. Configfs
provisioning is idempotent for our own qualified gadget: a bound UDC is checked
and retained, not detached/rebound merely to restart SSH. USB disconnect/replug
does not tear down this gadget or remove its phone-side address.

Host keys still change after reboot: the device has no writable persistent
filesystem, and no private key is embedded or copied into the image. The host
helper refreshes strict trust from the public key in the independently qualified
physical USB descriptor. It accepts the old rollback product and the new
`SM-G570F validloader USB SSH` product; VID/PID remain laboratory identifiers,
not a newly assigned commercial VID/PID.

`on5xelte-usb-ssh-host.py --configure --network-manager
--preserve-existing-ipv4 --persistent-network-profile --connect`, with the
existing explicit physical USB path, private client key and private state
directory, installs `validloader-usb-on5xelte`. This dedicated NetworkManager
profile matches only the qualified ECM host MAC, autoconnects with
172.31.57.1/30 and adds no default route or DNS. Existing profiles are retained.
An existing profile under that name must match the complete expected contract;
it is never silently replaced. The key and per-port trust remain private.

The connect helper authenticates and confirms the direct source-bound route
before opening an interactive shell. Cable removal terminates an existing TCP
session; reconnecting restores availability, not an already closed SSH shell.
Acceptance requires real cable re-enumeration and a new successful SSH session,
in addition to CI daemon-restart/software checks.

## On-device UI

A static ARM64 program renders directly to the qualified 720x1280, 32-bit
true-color fb0 with its real stride and channel offsets. Unsupported layouts
fail without taking console ownership. KD_GRAPHICS prevents fbcon from painting
over the UI; normal exit and the owning supervisor restore KD_TEXT. SSH runs
independently, so the UI can be stopped or changed through it.

Pages:

- SYSTEM: live online CPUs, MemTotal/MemAvailable, USB service and discovered inputs.
- BUTTONS: Volume Up/Down, mechanical HOME and Power capability/state, real
  press/release counts and separate repeats. Missing providers say UNAVAILABLE.
- TOUCH: actual direct-touch devices, slot/tracking IDs, raw and normalized
  coordinates, contacts, crosshairs and a touched-cell grid. No fake touches.
- DISPLAY: static RGB bars, gray ramp and checkerboard, without brightness changes.
- EVENTS: timestamps and recent input/kernel button diagnostics.

Use bottom tabs when touch is available. Hold both volume keys for one second
to move to the next page; both releases are required before another switch.
Over SSH: `validloader-lab --page buttons` (also system/touch/display/events).
This navigation does not consume the EV_KEY events, change their codes or add
power actions. No EVIOCGRAB is used. Only the exact board-button identities and
direct-touch capabilities are read; ordinary keyboard text is not logged.

The evdev decoder processes Type-B slots only on SYN_REPORT, discards a lost
packet through the next SYN_REPORT and re-queries keys/MT slots before resuming.
Initial/resynchronized state is labelled STATE and does not count as an edge.
Movement logging is throttled; down/up events are retained. RAM event logs are
rotated at 1 MiB. Controller absence is visible; this UI does not supply the
not-yet-integrated Exynos7570 I2C/TOUCH-pinctrl/RMI4 driver path.

The requested built-in kernel board-button printk logger is a separate compiled
kernel change still pending; the UI event log does not claim to implement it.

## Checks and boundaries

Native decoder fixtures cover duplicate edges, repeats, loss/resync, two slots,
slot bounds, coordinate clamping and button navigation. The actual renderer
produces clearly labelled previews with unavailable hardware. ARM64 static ELF
and the same fixtures run under Cortex-A53 user QEMU in Actions. The actual-loader
SSH fixture additionally kills only the owned Dropbear parent and requires
supervised restart under the same boot UUID and strict host key.

The existing authenticated/missing-key/negative-auth/PTY/transfer/reconnect/
second-interface controls remain. QEMU substitutes virtio for physical USB and
cannot qualify Samsung IRQs, PHY, physical touchscreen or panel scanout. Before a
notified BOOT-only test, preserve matching recovery/current BOOT and rollback
checksums. Do not alter USERDATA, RECOVERY, PIT, bootloader or EFS.

## fbdev interface correction

The first physical runtime boot retained working USB SSH but the UI reported
`lab fb: No such file or directory`. The exact resolved kernel config had
`# CONFIG_FB_DEVICE is not set`: framebuffer-console registration does not
provide the userspace fbdev character device. Enable CONFIG_FB_DEVICE explicitly
and rebuild the Image through Actions. The actual-loader SSH fixture now also
requires the real /dev/fb0, graphics sysfs node and successful fbdev ioctl probe.
No /dev/mem fallback or invented character-device node is used. Physical UI
acceptance remains separate from the successful first USB boot.
