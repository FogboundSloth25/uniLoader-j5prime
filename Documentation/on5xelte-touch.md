# SM-G570F touchscreen integration

Target: torvalds/linux v7.4-rc5 fe6ff8d5d675c01793b9f051d16055dd4aa75244, existing validloader + Alpine RAM init + supervised USB/UI.

The selected rev04 stock DT and recovery driver identify Synaptics RMI4 on legacy S3C I2C MMIO 0x13840000, address0x4b, SPI425. ATTN is gpc3-2 level-low in TOUCH pinctrl0x139d0000 (instance7, SPI440). Common GPIO/pinctrl providers and CMU_PERI clock data are already carried by the port; touch.dtsi enables their exact dependencies. The sibling Melfas CE pin and separate touchkey device are not reused.

The existing upstream RMI4 core discovers F01/F11/F12 and their register descriptors. Coordinates, slot count and object layout come from the controller rather than guessed constants. The UI consumes real direct-touch evdev capabilities, MT slots and frame boundaries; it displays contacts/coordinates, fills a grid, logs down/move/up and supports bottom-page taps.

## Explicit powered handoff

The selected OEM touchscreen power callback deliberately returns without regulator operations, and its board node supplies no vdd/vio regulator. This port therefore uses an experimental board-specific compatible, samsung,on5xelte-rmi4 followed by syna,rmi4-i2c, which explicitly retains firmware power instead of resolving missing rails to dummy regulators. Generic RMI4 devices retain their existing two-supply behavior. Contradictory supply properties fail probe for this board. No voltage, reset-GPIO or regulator identity is guessed. Normal RMI page selection, F01 software reset with the OEM150ms delay and discovered input configuration still occur. This is not a claim of power ownership, cold-start or suspend/resume qualification.

CONFIG_RMI4_F34/F54/F55 stay disabled: no firmware updater, manufacturing tests, calibration extraction or raw factory interface is included. HOME/PMIC power and CPU DVFS are separate stages.

## Falsifier and acceptance

Before any device trial: exact-source patch applicability; each requested Kconfig symbol exists and resolves as requested; compile touched I2C/RMI objects before full Image in Actions; binding and actual embedded-DTB checks; preserve loader/SMP/earlyfb/fbdev/USB strict-auth/restart regressions. QEMU exercises generic ARM64 software and does not emulate this phone's touch hardware.

The cheapest hardware falsifier is normal driver probe and its actual input/IRQ surfaces. Require successful paged transport/PDT/F01, input function bind, sane capability bounds and ATTN delivery; a registered I2C client alone is not a pass. Then physically test corners/center, drag, two contacts with independent lifts, idle without phantom touches and operation after closing/reopening the UI. Keep raw evidence private and do not classify fixtures as physical acceptance.

Deploy only the touch stage (volume+USB+touch), BOOT partition only, after notification and fresh device/rollback guards. Retain the physically accepted a493b23 UI/USB image. Actual hardware qualification is pending until recorded separately.

## F12 multi-contact format correction

The first physical touch build bound F01/F12 and delivered working single-finger UI events, but the operator confirmed broken multitouch. Four out-of-range second-contact coordinates were captured without SYN_DROPPED. The OEM header disables REPORT_2D_Z outside factory builds and programs Control28=0xdf (seven-byte contacts), whereas the upstream parser uses eight-byte objects.

The board-specific correction discovers Control28 through its descriptor, requires a one-byte control, sets0xff and verifies readback before parsing the Data descriptor. It reapplies the normal input format in the function config path after resets. It requires Data1 size=contact_count×8 and logs the actual format/ranges. Generic RMI devices are untouched. This configures normal input reporting, not a firmware update or factory calibration. Hardware verification must demonstrate multiple independent contacts, sane coordinates and lifts; single-finger success alone remains partial acceptance.
