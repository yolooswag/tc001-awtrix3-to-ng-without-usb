"""Host side of the stager. Usage:
  python tool.py cmd "<line>"        send one command, print the reply
  python tool.py put <image.bin>     park the image at 0x250000 and verify the CRC
"""
import sys, time, zlib
import serial

import os
PORT = os.environ.get("TC001_PORT", "COM5")
PARK = 0x250000


def open_port():
    s = serial.Serial(PORT, 460800, timeout=1)
    s.reset_input_buffer()
    return s


def cmd(s, line, wait=4.0):
    s.write((line + "\n").encode())
    t, out = time.time(), b""
    while time.time() - t < wait:
        out += s.read(256)
    return out.decode("utf-8", "replace")


def flash_crc(s, addr, n):
    for line in cmd(s, f"crc {addr:x} {n}").splitlines():
        if line.startswith("CRC "):
            return int(line.split()[1], 16)
    raise SystemExit("no CRC reply")


def put(s, path):
    d = open(path, "rb").read()
    d += b"\xff" * (-len(d) % 4096)
    s.write(f"put {len(d)}\n".encode())
    t = time.time()
    while b"READY" not in s.read(64):
        assert time.time() - t < 10, "stager did not answer"
    for o in range(0, len(d), 4096):
        s.write(d[o:o + 4096])
        a = s.read(1)
        assert a == b".", f"block {o // 4096}: bad ack {a!r}"
        if o % (64 * 4096) == 0:
            print(f"{o * 100 // len(d)}%", flush=True)
    print(s.read(64))
    got, want = flash_crc(s, PARK, len(d)), zlib.crc32(d)
    print(f"len {len(d)} crc local {want:08x} flash {got:08x}", "OK" if got == want else "MISMATCH")
    sys.exit(0 if got == want else 1)


if __name__ == "__main__":
    s = open_port()
    if sys.argv[1] == "cmd":
        print(cmd(s, sys.argv[2]))
    elif sys.argv[1] == "put":
        put(s, sys.argv[2])
