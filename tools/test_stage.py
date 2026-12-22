"""Offline checks of tools/stage.py with a fake serial port (no clock, no pyserial needed).  Run: python -B tools/test_stage.py"""
import os, sys, tempfile, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stage

INFO = """
== TC001 STAGER ==
flash size: 4194304
running: app0 @0x010000 size 0x140000
part nvs        type=1 sub=0x02 @0x009000 size 0x005000
part otadata    type=1 sub=0x00 @0x00e000 size 0x002000
part app0       type=0 sub=0x10 @0x010000 size 0x140000
part app1       type=0 sub=0x11 @0x150000 size 0x140000
part spiffs     type=1 sub=0x82 @0x290000 size 0x160000
part coredump   type=1 sub=0x03 @0x3f0000 size 0x010000
"""


class Fake:
    def __init__(self, data=b""):
        self.rx, self.tx = bytearray(data), bytearray()

    def read(self, n=1):
        out, self.rx = bytes(self.rx[:n]), self.rx[n:]
        return out

    def write(self, b):
        self.tx += b

    def reset_input_buffer(self):
        pass


def dies(fn, *a):
    try:
        fn(*a)
    except SystemExit as e:
        return str(e)
    raise AssertionError("expected STOP")


def image(n=0x40000):
    d = bytearray(b"\xff" * n)
    d[0x1000], d[0x8000], d[0x8001], d[0x10000] = 0xE9, 0xAA, 0x50, 0xE9
    return bytes(d)


def test_info():
    size, parts, run = stage.parse_info(INFO)
    assert size == 0x400000 and run == "app0" and parts["app1"] == (0x150000, 0x140000)


def test_check_mismatch():
    stage.cmd = lambda s, line, wait=4.0: INFO.replace("flash size: 4194304", "flash size: 8388608")
    assert "8388608" in dies(stage.check, Fake())
    stage.cmd = lambda s, line, wait=4.0: INFO.replace("size 0x140000", "size 0x1e0000")
    assert "app0" in dies(stage.check, Fake())
    stage.cmd = lambda s, line, wait=4.0: INFO
    assert stage.check(Fake()) == "app0"


def test_load_image():
    p = os.path.join(tempfile.mkdtemp(), "i.bin")
    open(p, "wb").write(image()[:0x3FF00])
    assert len(stage.load_image(p)) == 0x40000  # padded to 4 KB
    open(p, "wb").write(b"\x00" * 0x40000)
    assert "not a full flash image" in dies(stage.load_image, p)
    open(p, "wb").write(b"\xff" * 0x1020)  # too small
    assert "parking area" in dies(stage.load_image, p)


def test_dump():
    flash = bytearray(b"\xff" * stage.FLASH)
    flash[0x1000], flash[0x8000], flash[0x8001] = 0xE9, 0xAA, 0x50
    out = os.path.join(tempfile.mkdtemp(), "new folder", "d.bin")  # the folder does not exist yet
    stage.crc_of = lambda s, a, n, w: zlib.crc32(bytes(flash))
    stage.dump(Fake(b"junk\nDUMP-BEGIN 4194304\n" + bytes(flash) + b"\nDUMP-END\n"), out)
    assert open(out, "rb").read() == bytes(flash) and os.path.exists(out + ".sha256")
    assert "exists" in dies(stage.dump, Fake(), out)  # never overwrites
    bad = os.path.join(os.path.dirname(out), "bad.bin")
    assert "bootloader" in dies(stage.dump, Fake(b"DUMP-BEGIN 4194304\n" + b"\x00" * stage.FLASH + b"\nDUMP-END\n"), bad)
    assert not os.path.exists(bad)  # nothing written on a bad dump
    stage.crc_of = lambda s, a, n, w: 1  # the chip disagrees with what we received
    bad2 = os.path.join(os.path.dirname(out), "bad2.bin")
    assert "flash CRC" in dies(stage.dump, Fake(b"DUMP-BEGIN 4194304\n" + bytes(flash) + b"\nDUMP-END\n"), bad2)
    assert not os.path.exists(bad2)
    stage.need_dump(out)  # the good dump passes the guard
    open(out, "ab").write(b"x")  # damaged afterwards
    assert "damaged" in dies(stage.need_dump, out)
    assert "no stock dump" in dies(stage.need_dump, out + ".missing")


def test_crc_gate():
    d = image()
    crcs = iter([zlib.crc32(d)] * 3)
    stage.flash_crc = lambda s, a, n: next(crcs)
    assert stage.stable_crc(Fake(), d) == zlib.crc32(d)
    crcs = iter([zlib.crc32(d), 1, zlib.crc32(d)])  # unstable read
    assert "unstable" in dies(stage.stable_crc, Fake(), d)
    crcs = iter([5, 5, 5])  # stable but wrong
    assert "unstable or wrong" in dies(stage.stable_crc, Fake(), d)


def test_dry_state_and_go_guards():
    d = image()
    state = os.path.join(tempfile.mkdtemp(), "state.json")
    stage.STATE = state
    stage.park = lambda s, d: zlib.crc32(d)
    stage.ask = lambda s, line, markers, timeout: "image checks: bootloader=1 table=1 app=1\nINSTALL-DRY-OK\n"
    stage.dry(Fake(), d)
    assert os.path.exists(state)
    stage.ask = lambda s, line, markers, timeout: "ERR crc mismatch: image not intact\n"
    assert "INSTALL-DRY-OK" in dies(stage.dry, Fake(), d)
    assert "dump" in dies(stage.go, Fake(), d, os.path.join(os.path.dirname(state), "missing.bin"))  # no dump: stop
    os.remove(state)
    assert "dry-run record" in dies(stage.go, Fake(), d, "x")
    class NoTty:
        def isatty(self):
            return False
    def no_port():
        raise AssertionError("the real port must never be opened by a test")
    stage.open_stager = no_port
    old = sys.stdin, sys.stdout
    sys.stdin = NoTty()  # even in a real terminal this test must behave as "no human present"
    try:
        assert "terminal" in dies(stage.main, ["go", "i.bin", "d.bin"])  # an agent cannot start the real install
    finally:
        sys.stdin = old[0]
    assert "usage" in dies(stage.main, ["park", "i.bin"])  # park/rehearse/dry need a dump argument, checked before any port
    assert "no stock dump" in dies(stage.main, ["park", "i.bin", "missing.bin"])


def test_compare():
    d = bytearray(image())
    d[0x1002], d[0x1003] = 2, 0x20
    p = tempfile.mkdtemp()
    a, b = os.path.join(p, "a.bin"), os.path.join(p, "b.bin")
    open(a, "wb").write(d)
    open(b, "wb").write(d)
    stage.compare(a, b)
    d[0x1003] = 0x40  # 16 MB image against a 4 MB dump
    open(b, "wb").write(d)
    assert "flash_size" in dies(stage.compare, a, b)


def test_verify_rejects_bad_image():
    p = os.path.join(tempfile.mkdtemp(), "bad.bin")
    open(p, "wb").write(image())  # right layout bytes, but not real bootloader/app images
    assert "esptool" in dies(stage.verify, p)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
