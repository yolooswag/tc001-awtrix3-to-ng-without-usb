# Ulanzi TC001: AWTRIX 3 → AWTRIX NG without opening the clock

How an Ulanzi TC001 (ESP32, 4 MB flash, CH340 USB-serial) was moved from AWTRIX 3 0.98 to
[AWTRIX NG](https://blueforcer.github.io/awtrix-ng/) 1.3.0, when the normal routes failed, and how the
Home Assistant automations were ported. Done 2026-12-20. Nothing here is a generic tool: read it as a
worked example and check every address and offset against your own clock.

> [!WARNING]
> **You can brick the clock.** This is a record of what worked on one device, not a tool or a guide with guarantees. It
> is provided as is, without any support or warranty (see `LICENSE`). If you follow it you do so at your own risk. It is
> not affiliated with Ulanzi or with the AWTRIX authors.

## Read this before you touch anything

**Using an AI agent?** Tell it to read [`AGENT.md`](AGENT.md) first. It sets hard rules (dump first, stop at the first
anomaly, the agent never runs the real install), the ordered safety gates with their pass conditions, what to redo if your
clock is not the same one, and what to do when something fails. `tools/stage.py` runs the gated steps.

**Try this first.** One TC001 owner reported that esptool worked on their clock after they
[held the reset button, ran `esptool write-flash`, then released the button](https://github.com/Blueforcer/awtrix3/issues/791#issuecomment-3940728088)
(AWTRIX 3 binaries in that report). **It did not work on the clock used here**: with that exact sequence (see
`tools/flash_usb_attempt.py`), esptool and the NG web flasher only got "Failed to connect" and the clock beeped. It may still
work on yours, and it is far less risky than anything below, so try it before the stager. Use the stager only if a normal
USB flash does not work for you.

**Is your clock the same?** Everything here was checked on one Ulanzi TC001: ESP32, 4 MB flash, CH340 USB-serial, AWTRIX 3
0.98. A different flash size, board revision or partition table makes every offset in this repository wrong. Dump the
flash first, read its partition table, and compare it with the "old layout" below. If it differs, stop.

**The point of no return.** During the copy (about 20 s) the clock has no working bootloader. A power cut, a USB glitch or a
reset in that window **bricks it**, and the only recovery is to open the clock and short GPIO0 to enter the ROM download mode.
The stager's recovery hotspot only helps while the bootloader is intact. No test in this repository removes that risk.

Before you run the real `install`:

1. **Dump the whole flash and keep the file** (`dump`). It is your only way back. It contains your Wi-Fi password: never
   publish it, never commit it.
2. **Use the right image.** For a 4 MB clock that is `usb-awtrix-ng-4mb.bin`, never the 8 MB or 16 MB variants. Check its
   checksums offline with `esptool image-info`.
3. **Rehearse first.** Run `rehearse` and the QEMU test (`tools/qemu_test.py`). The QEMU test also proves that a corrupted
   image is refused. Do not skip it because the code looks simple.
4. **Check the parked image three times.** `crc 250000 <len>` must give the same value every time and must equal the CRC32
   you compute on the PC. On the author's clock the first attempt gave a different CRC and the stager refused to install, which is
   what it is for. If the CRC is not stable, do not install.
5. **Run `install ... DRY` and wait for `INSTALL-DRY-OK`** before `install ... YES`. Never replace the checks to force it.
6. **Power.** Use a stable USB port and power supply, a PC that cannot sleep or hibernate, and nothing else running on the
   machine. On a laptop, plug it in.
7. **One serial session.** Opening or closing the COM port on Windows toggles DTR/RTS and resets the chip. A rehearsal was
   corrupted that way. Close every program that uses the port, then run the install from **one process that keeps the port
   open** until NG has booted. Do not unplug, re-open the terminal or let anything touch the port meanwhile.
8. **Do not interrupt it**, even if the output looks stuck. Wait for the reset and the NG boot log.

Other things to know:

- The ROM SPI-flash routines hang on this chip. The copy engine uses driver operations and runs from IRAM with the
  watchdogs disabled. **Do not reuse it on another board** without redoing the QEMU and rehearsal steps there.
- The stager opens a Wi-Fi hotspot (`TC001-RECOVERY`, password `12345678`) so anyone nearby could upload firmware to it. It
  only exists until NG replaces it; do not leave a clock in that state.
- Going back to AWTRIX 3 is **not tested**.
- The Home Assistant script is an example for the author's instance (ids, user, prefix). Always run it as a dry run first.

## Status and limits

What is proven, and what is not. Read it before you rely on anything here.

| Part | State |
|---|---|
| The install itself (stager, copy engine) | Done **once**, on **one** clock (Ulanzi TC001, ESP32, 4 MB, AWTRIX Light 0.98 to NG 1.3.0). It worked. That is the only real-hardware evidence. |
| Other clocks, flash sizes, chips | **Untested.** 8/16 MB variants, ESP32-S2/S3/C3 and the TC002 are not supported. Offsets are for the 4 MB stock layout only. |
| Windows | Only platform used. Linux and macOS behave differently on the serial port (DTR/RTS) and are untested. |
| `tools/stage.py` (gated runner) | Written **after** the real install. Tested offline with a fake port and end to end against the stager in QEMU. **Never run on a real clock.** USB timing (CH340), real copy duration and the check for NG's boot line after `go` are unverified. |
| QEMU tests | Show the logic and the final flash content (identical to the official image, corrupted image refused). They do **not** show real timing, real USB, Wi-Fi or NG's boot: NG reboot-loops in QEMU. |
| Going back to AWTRIX 3 | **Untested.** |
| The simple routes (hold reset while esptool starts, NG web flasher) | Failed on this clock. They may work on yours; try them first. |
| Home Assistant script | An example for one instance (ids, user, prefix). Dry run first. |
| AWTRIX 3 settings and icons | **Lost** during the install (the parking area overwrites the old SPIFFS). Back them up yourself; nothing here automates it. |

Not affiliated with Ulanzi or the AWTRIX authors. No support, no warranty (MIT, see `LICENSE`). If your clock is bricked, that is on
you. Open an issue only to improve the documentation.

## Why the normal routes failed

| Route | Result |
|---|---|
| USB flash (esptool, esp-web-tools in Chrome/Firefox) | `No serial data received`, the clock only beeps. On this board DTR does not reach GPIO0, so the ROM download mode is unreachable. Classic ESP32 has no software "reboot into download mode". |
| OTA of the NG image through AWTRIX 3's `/update` | `Not Enough Space`. AWTRIX 3 uses the Arduino `default.csv` layout (2 app slots of 1.25 MB, `0x140000`). The NG image needs about 1.58 MB. |
| Opening the clock to short GPIO0 | Not wanted by the owner. |

What still worked: the running app's UART (460800 baud) and OTA of a **small** firmware into a slot.

## The idea

Upload a custom "stager" firmware through the old `/update` page. It is small enough for the old slot.
It receives the NG USB image over serial into a parking area at `0x250000`, then, from RAM, copies the
image over the bootloader, partition table, otadata and app region, and resets. NG then boots on its own
partition table (2 × 1728 KB slots), so future updates work over Wi-Fi.

```
old layout (Arduino default.csv)          NG layout
0x001000 bootloader                       0x001000 bootloader (replaced)
0x008000 partition table                  0x008000 partition table (replaced)
0x00E000 otadata                          0x00E000 otadata (replaced)
0x010000 app0  1.25 MB  (stager runs)     0x010000 app0 1728 KB  <- NG lands here
0x150000 app1  1.25 MB                    0x1C0000 app1 1728 KB
0x250000 parking (0x1A0000 max)           0x370000 spiffs 512 KB
0x290000 spiffs 1.4 MB                    0x3F0000 coredump
```

The image is `usb-awtrix-ng-4mb.bin` from the NG release `usb-awtrix-ng.zip`: a full flash image starting
at `0x1000` (bootloader, table, otadata, app). Sector 0 is never touched.

## Hard facts found on the way

- **The ROM SPI-flash routines hang on this chip.** `esp_rom_spiflash_unlock()` and
  `esp_rom_spiflash_erase_sector()` never return when called with caches and interrupts off. The
  chip-driver operations `esp_flash_default_chip->chip_drv->{read,erase_sector,write}` work. The copy
  engine uses only those. Debug markers were sent with `esp_rom_uart_tx_one_char` (`A`, `B`, ...).
- **The engine must run entirely from IRAM** with `spi_flash_disable_interrupts_caches_and_other_cpu()`
  and the three watchdogs (TIMG0, TIMG1, RTC) disabled by register writes. Globals it touches are in DRAM.
  The disassembly was checked: it only calls IRAM functions and driver functions.
- **Opening or closing the COM port on Windows toggles DTR/RTS and resets the chip.** A rehearsal was
  once corrupted this way. Use one process that keeps the port open from the start of the copy until
  the new firmware has booted.
- **Every OTA upload goes to the inactive slot**, so the stager alternates between app0 and app1. The
  rehearsal command computes the real running size and refuses to overwrite it.
- NG talks at 115200 on UART0, the stager at 460800.

## Safety work before the real install

1. **Full flash dump** of the stock 4 MB over serial (`dump` command of the stager) for reference.
2. **Image validation offline**: `python tools/stage.py verify <image>` (`esptool image-info` on the bootloader and the app: checksums and SHA-256),
   flash parameters identical to the stock bootloader (DIO, 4 MB, 40 MHz), partition table MD5 entry.
3. **QEMU** (Espressif fork, `qemu-system-xtensa -machine esp32`): `tools/qemu_test.py` builds a virtual
   4 MB flash like the clock's (stock bootloader and table, stager in app0, NG parked), runs the real
   `install` command, and compares the result byte for byte with the official image. A second run with
   the last sector corrupted must be refused with `ERR crc mismatch` and write nothing.
4. **Rehearsals on the real clock** with the same engine (`rehearse` command): 240 KB in 6 s, then
   2 × 1 MB in 26 s, copied from the parking area into free flash, CRC compared, chip resets itself.
5. `install` refuses unless: length is a multiple of 4096 and at most `0x1A0000`, the CRC of the parked
   image matches, and the header checks pass (bootloader `0xE9` at `0x1000`, table magic `AA 50` at
   `0x8000`, app `0xE9` at `0x10000`). Copy order: app, otadata, table, bootloader last. Each 4 KB sector
   is read back and compared, with up to 4 retries (a driver error also forces a retry).
6. **A first real attempt aborted correctly**: the CRC of the parked image came back different from the
   expected one (and different again on a second run), although every 64 KB chunk checked out. The
   cause was not proven; the CRC loop was changed to retry flash reads and yield every 64 KB, and the CRC
   was then read three times in a row on the final firmware before installing. The abort showed that the
   pre-install CRC gate does its job.

Residual risk that no test removes: the clock is not bootable during the ~20 s copy, so a power cut then
bricks it (recovery needs opening it). The stager also has a recovery access point `TC001-RECOVERY`
(`http://192.168.4.1/`) to upload any firmware, usable as long as the bootloader is intact.

## The stager

`stager/src/main.cpp`, PlatformIO (`platform = espressif32@6.3.0`, board `esp32dev`, Arduino).

```
pio run -e inspector     # for the clock
pio run -e qemu          # -DNO_WIFI, for tools/qemu_test.py
```

Serial commands (460800 baud, newline terminated): `info`, `dump`, `reboot`, `put <len>`,
`crc <hexaddr> <len>`, `rehearse <hexdst> <len> [repeat]`, `install <len> <crchex> DRY|YES`.
`tools/tool.py` (`TC001_PORT` env var for the port) sends commands and does `put <image>`.

## Procedure that worked

1. Back up AWTRIX 3 (settings, icons) and the Home Assistant automations.
2. Download the NG release `usb-awtrix-ng.zip`; take `usb-awtrix-ng-4mb.bin`.
3. Build the stager, upload `firmware.bin` through the clock's `/update` page, wait for the reboot.
   The clock is then dark; its Wi-Fi is the access point `TC001-RECOVERY`.
4. Over serial: `dump` (keep it), `put` the NG image, `crc 250000 <len>` must equal the PC's zlib CRC32
   (repeat it), `install <len> <crc> DRY` must answer `INSTALL-DRY-OK`.
5. Power on a stable supply and USB, close every program using the port, then in **one process**
   that keeps the port open: `install <len> <crc> YES`, wait for `COPY-START`, the markers
   `AB1234r0000=...Z`, the reset, then read NG's boot log at 115200:
   `boot: AWTRIX NG 1.3.0 on ESP32`, `wifi: no connection, provisioning AP "awtrixng-xxxxxx"`.
   After the reset the port may stay silent until the next RTS reset; pulse RTS once to read the log.
6. Join that hotspot (`http://192.168.4.1`), enter the Wi-Fi.
7. Configure NG over its API (`PUT /api/v1/system`): `mqttEnabled`, `mqttHost`, `mqttPort`,
   `mqttPrefix` = the old prefix so the Home Assistant topics stay valid, `haDiscovery: true`; reboot.
   MQTT host/port were recovered from the old settings found in the flash dump.
8. Upload icons: `POST /api/v1/files?dir=/ICONS` (multipart field `file`, name `<id>.gif`).
9. Set the app order: `PUT /api/v1/apps/order` with `{"order":[...],"disabled":[]}`.
10. Port Home Assistant (below), then remove the old device's retained MQTT discovery topics
    (`homeassistant/<component>/<uid>/<id>/config`, publish an empty retained payload; save them
    first) so no ghost entities remain.

## Home Assistant: what changes between AWTRIX 3 and NG

| AWTRIX 3 | NG |
|---|---|
| `<prefix>/custom/<name>` | `<prefix>/cmd/apps/pushed/<name>` |
| `"duration": 7` (s) | `"durationMs": 7000` |
| `rainbow: true` | `"textColor": "palette", "palette": "Rainbow"` |
| `textOffset`, `progressC` | `textOffsetX`, `progressColor` |
| `pushIcon`, `textCase` | no equivalent: remove (strict validation, else HTTP 422) |
| indicator topic with an RGB array | `<prefix>/cmd/indicators/N` with `{"color":"#RRGGBB"}`; `{}` resets |
| app order set through the push messages | `<prefix>/cmd/apps/order` |

`homeassistant/ha_migrate_ng.py` is the script used (dry run by default, `--apply` writes, backs up each
automation first, logs in with the HA auth flow from a password file you delete afterwards). The
automation ids in it belong to the author's instance.

Two real bugs were also fixed in the author's tempo automations (wrong RGB for "Tomorrow White/Red",
and a date template that never matched in "Switch Off EDF Tempo Indicator").

Check: trigger the real automations with conditions
(`automation.trigger` with `skip_condition: false`) and read the `light.<device>_indicator_N` states.

## Going back to AWTRIX 3

Not tested. NG's slots hold an AWTRIX 3 image, but AWTRIX 3 expects its own partition table. The same
stager trick with a full AWTRIX 3 flash image (for example the dump from step 4) should work; redo the QEMU
and rehearsal steps first.

## Security

- The flash dump contains the Wi-Fi password: never publish it. `firmware/` is git-ignored.
- Do not paste Home Assistant or clock credentials in chats. Rotate them if you did.
- The `esp_rom_*` hang and the register-level watchdog code are specific to this chip and ROM; do not
  reuse the engine on another board without redoing the QEMU and rehearsal steps.

## Layout

```
LICENSE        MIT
stager/        PlatformIO project (firmware that does the copy)
AGENT.md       rules and gates for an AI agent (and a checklist for humans)
tools/         stage.py (gated runner), tool.py (serial helper), qemu_test.py (virtual install),
               test_stage.py (offline tests), qemu_stage_test.py (stage.py against the stager in QEMU),
               flash_usb_attempt.py (the route that failed)
homeassistant/ ha_migrate_ng.py (automation port, example)
```

Not in the repo (git-ignored): `firmware/` (NG zip, AWTRIX 3 bin, your dump), `qemu/` (Espressif QEMU build).
