"""End-to-end test of tools/stage.py against the real stager running in Espressif's QEMU (no clock involved).

QEMU's serial port is exposed on TCP and handed to stage.py through pyserial's socket:// URL. The virtual flash is what the
clock has when the stager runs: stock bootloader + stock partition table (from the real dump), stager in app0, nothing parked.
Runs: check, dump, park, a changed parked image, rehearse, dry, then `go` and compares the flash with the official NG image.
Timings are QEMU's, NOT the chip's. `go` is reported PASS when the copy ends and the flash equals the NG image; the line
"RESULT: no NG boot line seen" is expected here (NG reboot-loops on the watchdog in QEMU: no LED matrix, blank SPIFFS), so
the boot-log detection of `go` is NOT verified by this test. Run: python -B tools/qemu_stage_test.py (about 12 minutes)
"""
import os, subprocess, sys, tempfile, time
import serial

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import stage, tool

QEMU = os.path.join(ROOT, "qemu", "qemu", "bin", "qemu-system-xtensa.exe")
DUMP = os.path.join(ROOT, "firmware", "backup", "tc001-stock-4mb-dump.bin")
NG = os.path.join(ROOT, "firmware", "v1.3.0", "usb-awtrix-ng-4mb.bin")
STAGER = os.path.join(ROOT, "stager", ".pio", "build", "qemu", "firmware.bin")
PORT = 5599
work = tempfile.mkdtemp(prefix="stage-qemu-")
FLASH = os.path.join(work, "flash.bin")

dump, ng, stager = (open(p, "rb").read() for p in (DUMP, NG, STAGER))
ng += b"\xff" * (-len(ng) % 4096)
img = bytearray(b"\xff" * 0x400000)
img[0x1000:0x9000] = dump[0x1000:0x9000]
img[0x10000:0x10000 + len(stager)] = stager
open(FLASH, "wb").write(img)
initial = bytes(img)

qemu = subprocess.Popen([QEMU, "-display", "none", "-monitor", "none", "-machine", "esp32",
                         "-serial", f"tcp:127.0.0.1:{PORT},server,nowait",
                         "-drive", f"file={FLASH},if=mtd,format=raw"], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
sock = None
for _ in range(100):
    try:
        sock = serial.serial_for_url(f"socket://127.0.0.1:{PORT}", timeout=1)
        break
    except OSError:
        time.sleep(0.2)
assert sock, "cannot reach QEMU's serial port"
tool.open_port = lambda: sock  # stage.open_stager() now talks to QEMU
stage.COPY_SCALE = 12  # QEMU copies far slower than the chip
results = []


def step(name, fn):
    t = time.time()
    try:
        fn()
        res = "PASS"
    except SystemExit as e:
        res = f"STOP: {e}"
    except Exception as e:
        res = f"ERROR {type(e).__name__}: {e}"
    results.append((name, res, time.time() - t))
    print(f"==> {name}: {res} ({time.time() - t:.0f} s)", flush=True)
    return res == "PASS"


def expect_stop(name, fn, needle):
    try:
        fn()
        res = "FAIL: it did not stop"
    except SystemExit as e:
        res = "PASS" if needle in str(e) else f"WRONG STOP: {e}"
    results.append((name, res, 0))
    print(f"==> {name}: {res}", flush=True)


def dump_equals_flash():
    got = open(dumpfile, "rb").read()
    bad = [hex(o) for o in range(0, len(got), 4096) if got[o:o + 4096] != initial[o:o + 4096]]
    # the stager's first boot writes otadata (0xE000); anything else would be a bad dump (the chip's own CRC already matched)
    assert bad in ([], ["0xe000"]), f"the dump differs from the initial flash in {bad[:6]}"


ngfile = os.path.join(work, "ng.bin")
open(ngfile, "wb").write(ng)
dumpfile = os.path.join(work, "backup", "dump.bin")  # folder does not exist yet: stage.py must create it
try:
    s = stage.open_stager()
    step("check (stock layout, running app0)", lambda: stage.check(s))
    if step("dump (4 MB stream + CRC against the chip)", lambda: stage.dump(s, dumpfile)):
        step("dump equals the flash", dump_equals_flash)
        d = stage.load_image(ngfile)
        step("park + CRC x3", lambda: stage.park(s, d))
        step("rehearse (stager in app0, 2 x 1 MB)", lambda: stage.rehearse(s, d, 2, 0x150000, 1 << 20))
        s = stage.open_stager()  # the rehearsal reset the chip
        step("dry run", lambda: stage.dry(s, d))
        bad = bytearray(d)
        bad[-100] ^= 0xFF
        stage.put(s, bytes(bad))  # park a changed image: the CRC gate must refuse it
        expect_stop("CRC gate refuses a changed image", lambda: stage.stable_crc(s, d), "unstable or wrong")
        step("park again (restore)", lambda: stage.park(s, d))
        step("dry run again", lambda: stage.dry(s, d))
        stage.input = lambda prompt="": "INSTALL"  # QEMU stands in for the human here; the real `go` needs a terminal
        step("go (copy, reset, boot log)", lambda: stage.go(s, d, dumpfile))
        time.sleep(3)
finally:
    qemu.kill()
    qemu.wait()
    after = open(FLASH, "rb").read()
    results.append(("flash identical to the official NG image after go",
                    "PASS" if after[0x1000:len(ng)] == ng[0x1000:] else "FAIL", 0))
    results.append(("sector 0 untouched", "PASS" if after[:0x1000] == b"\xff" * 0x1000 else "FAIL", 0))
    print("\n== SUMMARY (QEMU timings, not the chip's) ==")
    for n, r, sec in results:
        print(f"{r[:40]:40s} {n} ({sec:.0f} s)")
    sys.exit(0 if all(r == "PASS" for _, r, _ in results) else 1)
