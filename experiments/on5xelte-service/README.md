# on5xelte service environment

Implementation stages B/C from the accepted Normal/Flash/PFM plan. The accepted
HS200, USB and touch drivers are unchanged. A separate workflow builds a fresh
service kernel and tests the actual loader and userspace on generic AArch64.
All QEMU execution and full Linux Image builds belong to GitHub Actions.

The centered splash is shared by the real bare loader and userspace. The service
kernel removes framebuffer earlycon, fbcon and Tux. The framebuffer device stays
available for menu, Flash and explicitly opened hardware diagnostics.

PFM/Flash are not advertised as operational until their authenticated backend and
hardware qualification exist. The initial menu must refuse unavailable actions
without a disk write or reboot loop. Current USERDATA is neither mounted nor
modified by this first prototype.

KEXEC_FILE can initially prove a second Image/initramfs with the running DTB.
It does not prove the final Nura-supplied DTB contract. ARM64 legacy KEXEC requires
PM_SLEEP_SMP; that change is not silently enabled with this quiet profile.

## Physical keys and startup (service profile)

The final service DT includes both the existing input-only S2MPU06/SPEEDY
power-key driver and native gpio-keys Home (GPA0.4, KEY_HOMEPAGE172,
active-low, 10ms debounce). Volume Up/Down remain GPA0.7/GPA2.3.
PMIC GPA0.5 is an aggregate interrupt, never a GPIO power button.
No regulator/charger programming or automatic shutdown action is added.

The service snapshots held keys before menu decisions; it has no fixed
1.5-second splash wait. `/run/validloader/service-status` records monotonic
service/menu times and input capability mask (Up=1, Down=2, Power=4, Home=8).
Input edges remain in the bounded RAM log. Hardware press/release and complete
power-on latency must be measured on the phone; synthetic tests do not prove them.

Quiet loader builds disable ARM64_HANDOFF_TRACE (diagnostic full-payload
comparisons) while keeping the established cache handoff. The splash renderer
clears once. The compiled Linux Image and accepted HS200 drivers are reused
only after archive inventory, patch/config identity and provenance checks.
Changed userspace, final DT and bare loader are rebuilt and revalidated in CI.
