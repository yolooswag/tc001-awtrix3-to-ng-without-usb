"""Back up the TC001 flash, then flash AWTRIX NG, in ONE esptool session.

Start: hold the RESET button on the back of the clock, run this, release RESET
a second or two after it starts. The first step keeps the chip in the bootloader
(--after no-reset) so the second step connects without another reset.

Usage: python flash_ng.py [COMPORT]
"""
import os, subprocess, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware")
BACKUP = os.path.abspath(os.path.join(ROOT, "backup", "tc001-awtrix3-0.98-4mb.bin"))
IMAGE = os.path.abspath(os.path.join(ROOT, "v1.3.0", "usb-awtrix-ng-4mb.bin"))
FLASH_SIZE = 0x400000  # TC001: 4 MB

base = [sys.executable, "-m", "esptool", "--chip", "esp32", "--connect-attempts", "60"]
if len(sys.argv) > 1:
    base += ["--port", sys.argv[1]]

os.makedirs(os.path.dirname(BACKUP), exist_ok=True)
assert os.path.getsize(IMAGE) == 1647840, "unexpected image size"

print("== 1/2 backup stock flash (460800 baud) ==")
if subprocess.run(base + ["--baud", "460800", "--after", "no-reset",
                          "read-flash", "0x0", hex(FLASH_SIZE), BACKUP]).returncode:
    sys.exit("backup failed: nothing was written to the clock")
if os.path.getsize(BACKUP) != FLASH_SIZE:
    sys.exit("backup has the wrong size: nothing was written to the clock")

print("== 2/2 write AWTRIX NG (460800 baud; 921600 breaks on a TC001) ==")
sys.exit(subprocess.run(base + ["--baud", "460800", "--before", "no-reset",
                                "write-flash", "0x0", IMAGE]).returncode)
