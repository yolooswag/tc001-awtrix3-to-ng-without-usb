"""Run the real stager `install` in Espressif's QEMU (ESP32) and check the result byte for byte.

Flash layout built here = what the clock has when the stager runs: stock bootloader + stock partition
table (from the real dump), stager in app0, NG image parked at 0x250000.
Run: python qemu_test.py [--mutate-last-sector]   (the flag corrupts the parked image: install must refuse)
"""
import os, subprocess, sys, threading, time, zlib

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
QEMU = os.path.join(ROOT, "qemu", "qemu", "bin", "qemu-system-xtensa.exe")
DUMP = os.path.join(ROOT, "firmware", "backup", "tc001-stock-4mb-dump.bin")
NG = os.path.join(ROOT, "firmware", "v1.3.0", "usb-awtrix-ng-4mb.bin")
STAGER = os.path.join(ROOT, "stager", ".pio", "build", "qemu", "firmware.bin")
FLASH = os.path.join(ROOT, "qemu", "flash.bin")
PARK = 0x250000

dump, ng, stager = (open(p, "rb").read() for p in (DUMP, NG, STAGER))
ng += b"\xff" * (-len(ng) % 4096)
img = bytearray(b"\xff" * 0x400000)
img[0x1000:0x9000] = dump[0x1000:0x9000]  # stock bootloader + partition table
img[0x10000:0x10000 + len(stager)] = stager  # otadata left blank -> boots app0
park = bytearray(ng)
if "--mutate-last-sector" in sys.argv:
    park[-100] ^= 0xFF
img[PARK:PARK + len(park)] = park
open(FLASH, "wb").write(img)

p = subprocess.Popen([QEMU, "-display", "none", "-monitor", "none", "-serial", "stdio", "-machine", "esp32",
                      "-drive", f"file={FLASH},if=mtd,format=raw"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
log = bytearray()
threading.Thread(target=lambda: [log.extend(c) for c in iter(lambda: p.stdout.read1(4096), b"")], daemon=True).start()


def wait_for(text, timeout):
    t = time.time()
    while time.time() - t < timeout:
        if text in bytes(log):
            return True
        time.sleep(0.2)
    return False


def send(line):
    p.stdin.write((line + "\n").encode())
    p.stdin.flush()


try:
    assert wait_for(b"TC001 STAGER", 60), "stager did not boot in QEMU:\n" + log.decode("utf-8", "replace")[-800:]
    print("stager booted in QEMU")
    mark = len(log)
    send(f"install {len(ng)} {zlib.crc32(ng):x} YES")
    if wait_for(b"COPY-START", 20):
        start = bytes(log).find(b"COPY-START")
        t0 = time.time()
        while b"Z" not in bytes(log)[start:] and time.time() - t0 < 1800:  # the copy engine prints Z when it is done (slow in QEMU)
            time.sleep(1)
        time.sleep(10)  # reset + first boot of the new image
    else:
        time.sleep(5)  # refused: nothing to wait for
    print("serial after install command:\n", bytes(log[mark:]).decode("utf-8", "replace")[:1500])
finally:
    p.kill()
    p.wait()

after = open(FLASH, "rb").read()
same = after[0x1000:len(ng)] == ng[0x1000:]
print("flash [0x1000..image end] identical to the official NG image:", same)
print("sector 0x0000-0x0fff untouched (still FF):", after[:0x1000] == b"\xff" * 0x1000)
if not same:
    bad = [o for o in range(0x1000, len(ng), 4096) if after[o:o + 4096] != ng[o:o + 4096]]
    print("differing sectors:", len(bad), "first:", [hex(x) for x in bad[:6]])
sys.exit(0 if same else 1)
