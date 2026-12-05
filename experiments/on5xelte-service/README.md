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
