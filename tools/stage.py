"""Gated runner around the stager. Every subcommand stops at the first doubt and never forces anything.

  python tools/stage.py check                        read `info`, compare it with the stock layout this repo was built for
  python tools/stage.py verify <image>               esptool image-info on the bootloader and the app inside the image (checksums, SHA-256)
  python tools/stage.py compare <dump> <image>       compare flash header and partition tables of the stock dump and the image
  python tools/stage.py dump <out.bin>               save the whole flash (never overwrites) plus <out.bin>.sha256
  python tools/stage.py park <image> <dump>          put the image at 0x250000, read its CRC three times
  python tools/stage.py rehearse <image> <dump> [--repeat N --dst HEX --len BYTES]   RAM-only copy into free flash, CRC compared
  python tools/stage.py dry <image> <dump>           park check + `install ... DRY`; writes .stage-state.json
  python tools/stage.py go <image> <dump>            THE REAL INSTALL. Refuses without a human at a terminal.

park, rehearse, dry and go refuse to start unless <dump> exists and matches its .sha256: nothing writes before a dump.

TC001_PORT is the serial port. Opening the port resets the chip on Windows, so each run waits for the stager to boot again.
Status: written after the real install. Tested offline with a fake port (tools/test_stage.py) and end to end against the real
stager in QEMU (tools/qemu_stage_test.py). Never run on a real clock: USB timing and the NG boot log are unverified.
"""
import hashlib, json, os, re, sys, time, zlib


def _load_tool():
    import tool  # needs pyserial; imported late so the helpers can be tested without it
    return tool


PARK, PARK_MAX, FLASH = 0x250000, 0x1A0000, 0x400000
COPY_SCALE = 1  # multiplies the copy time-outs below (tuned for the real chip, ~20 s per install); the QEMU test raises it
# stock AWTRIX 3 / Arduino default.csv on a 4 MB TC001: label -> (address, size)
STOCK = {"otadata": (0xE000, 0x2000), "app0": (0x10000, 0x140000), "app1": (0x150000, 0x140000), "spiffs": (0x290000, 0x160000)}
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".stage-state.json")


def die(msg):
    sys.exit("STOP: " + msg)


def open_stager():
    s = _load_tool().open_port()
    time.sleep(3)  # opening the port reset the chip: wait for the stager to boot
    s.reset_input_buffer()
    return s


def cmd(s, line, wait=4.0):
    return _load_tool().cmd(s, line, wait)


def flash_crc(s, addr, n):
    return crc_of(s, addr, n, 120)


def need_dump(path):
    sidecar = path + ".sha256"
    if not os.path.exists(path) or not os.path.exists(sidecar):
        die(f"no stock dump at {path} (or no .sha256). Nothing is written to the clock before a dump exists: run `dump` first.")
    if hashlib.sha256(open(path, "rb").read()).hexdigest() != open(sidecar).read().split()[0]:
        die(f"{path} does not match its .sha256: the dump is damaged. Do not go on.")


def ask(s, line, markers, timeout):
    """Send a line, return the reply as soon as one of the markers appears (or after `timeout` seconds)."""
    s.reset_input_buffer()
    s.write((line + "\n").encode())
    buf, t = b"", time.time()
    while not any(m in buf for m in markers) and time.time() - t < timeout:
        buf += s.read(256)
    return buf.decode("utf-8", "replace")


def crc_of(s, addr, n, timeout):
    t = time.time()
    out = ask(s, f"crc {addr:x} {n}", [b"CRC "], timeout)
    m = re.search(r"CRC ([0-9a-f]{8})", out)
    if not m:
        die(f"no CRC reply from the stager within {timeout} s")
    s.read(8)  # the rest of the line
    print(f"  crc of 0x{n:x} bytes at 0x{addr:x} took {time.time() - t:.1f} s")
    return int(m.group(1), 16)


def parse_info(text):
    m = re.search(r"flash size: (\d+)", text)
    parts = {p[0]: (int(p[3], 16), int(p[4], 16))
             for p in re.findall(r"part (\S+)\s+type=(\d+) sub=0x([0-9a-f]+) @0x([0-9a-f]+) size 0x([0-9a-f]+)", text)}
    run = re.search(r"running: (\S+) @0x([0-9a-f]+)", text)
    return (int(m.group(1)) if m else None), parts, (run.group(1) if run else None)


def check(s):
    out = cmd(s, "info", 3)
    if "TC001 STAGER" not in out:
        die("the stager did not answer `info`. Is the stager firmware running on this port? Got: " + out[-200:])
    size, parts, run = parse_info(out)
    problems = []
    if size != FLASH:
        problems.append(f"flash size {size}, this repo handles {FLASH} (4 MB) only")
    for label, want in STOCK.items():
        if parts.get(label) != want:
            problems.append(f"partition {label}: found {parts.get(label)}, expected {want}")
    print(f"flash {size}, running {run}, partitions:", {k: (hex(a), hex(b)) for k, (a, b) in parts.items()})
    if problems:
        die("this clock is not the one this repo was built for:\n  " + "\n  ".join(problems) + "\nRead AGENT.md, section 'If the clock is not the same'.")
    print("OK: flash size and stock partition layout match")
    return run


def load_image(path):
    d = open(path, "rb").read()
    d += b"\xff" * (-len(d) % 4096)
    if not 0x20000 <= len(d) <= PARK_MAX:
        die(f"image is {len(d)} bytes; it must be 0x20000..0x{PARK_MAX:x} (the parking area)")
    if d[0x1000] != 0xE9 or d[0x8000:0x8002] != b"\xaa\x50" or d[0x10000] != 0xE9:
        die("not a full flash image (bootloader 0xE9 at 0x1000, table AA 50 at 0x8000, app 0xE9 at 0x10000)")
    return d


def parse_table(d):
    out = []
    for i in range(0, 0xC00, 32):
        e = d[0x8000 + i:0x8000 + i + 32]
        if e[:2] != b"\xaa\x50":
            break
        out.append(("".join(chr(c) if 32 <= c < 127 else "?" for c in e[12:28].rstrip(b"\0")), e[2], e[3],
                    int.from_bytes(e[4:8], "little"), int.from_bytes(e[8:12], "little")))
    return out


def header(d):
    mode = {0: "QIO", 1: "QOUT", 2: "DIO", 3: "DOUT"}.get(d[0x1002], "?")
    size = {0: "1MB", 1: "2MB", 2: "4MB", 3: "8MB", 4: "16MB"}.get(d[0x1003] >> 4, "?")
    freq = {0: "40M", 1: "26M", 2: "20M", 0xF: "80M"}.get(d[0x1003] & 15, "?")
    return {"chip_id": int.from_bytes(d[0x100C:0x100E], "little"), "flash_mode": mode, "flash_size": size, "flash_freq": freq}


def compare(dump_path, image_path):
    dump, img = open(dump_path, "rb").read(), load_image(image_path)
    hd, hi = header(dump), header(img)
    bad = [k for k in hd if hd[k] != hi[k]]
    print("stock bootloader header:", hd, "\nimage bootloader header:", hi)
    for name, d in (("stock", dump), ("image", img)):
        print(f"{name} partition table:")
        for lab, t, st, off, size in parse_table(d):
            print(f"  {lab:10s} type={t} sub=0x{st:02x} @0x{off:06x} size 0x{size:06x}")
    if bad:
        die("bootloader header differs in " + ", ".join(bad) + ". The new bootloader would not match this chip or flash.")
    if len(img) >= PARK:
        die("image is larger than the parking offset: install would overwrite its own source")
    print("OK: chip, flash mode, size and frequency are identical. Now read both tables yourself: NG's partitions must fit "
          "a 4 MB flash and must not need data the dump shows outside them.")


def verify(path):
    """esptool cannot read the whole flash image (sector 0 is 0xFF), so check the bootloader and the app separately."""
    import subprocess, tempfile
    load_image(path)  # layout and length first
    raw = open(path, "rb").read()
    tmp = tempfile.mkdtemp()
    for name, lo, hi in (("bootloader", 0x1000, 0x8000), ("app", 0x10000, len(raw))):
        part = os.path.join(tmp, name + ".bin")
        open(part, "wb").write(raw[lo:hi])
        r = subprocess.run([sys.executable, "-m", "esptool", "image-info", part], capture_output=True, text=True)
        out = r.stdout + r.stderr
        if r.returncode != 0:
            die(f"esptool could not read the {name}: {out.strip()[-200:]} (is esptool installed? pip install esptool)")
        if "(valid)" not in out or "invalid" in out.lower():
            die(f"esptool does not report valid checksums for the {name}:\n{out}")
        print(f"{name}: " + ", ".join(l.strip() for l in out.splitlines() if l.startswith(("Checksum", "Validation hash", "Chip ID", "Flash size"))))
    print("OK: bootloader and app checksums and SHA-256 are valid")


def dump(s, out):
    if os.path.exists(out):
        die(f"{out} exists; this tool never overwrites a dump")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)  # fail now, not after 90 s of reading
    s.reset_input_buffer()
    s.write(b"dump\n")
    buf, t = b"", time.time()
    while True:
        head, sep, rest = buf.partition(b"DUMP-BEGIN ")
        if sep and b"\n" in rest:
            break
        buf += s.read(256)
        if time.time() - t > 10:
            die("no DUMP-BEGIN from the stager")
    n_s, _, data = rest.partition(b"\n")
    n = int(n_s)
    if n != FLASH:
        die(f"the stager announced {n} bytes, expected {FLASH}")
    chunks, got, last = [data], len(data), time.time()
    while got < n:
        c = s.read(min(65536, n - got))
        if c:
            chunks.append(c)
            got += len(c)
            last = time.time()
            if got % (512 * 1024) < len(c):
                print(f"{got * 100 // n}%", flush=True)
        elif time.time() - last > 15:
            die(f"dump stalled at {got} of {n} bytes; nothing written")
    d = b"".join(chunks)
    tail = s.read(16)
    if b"DUMP-END" not in tail:
        die("no DUMP-END after the data; nothing written")
    if d[0x1000] != 0xE9 or d[0x8000:0x8002] != b"\xaa\x50":
        die("the dump has no bootloader/table where they must be; nothing written")
    got = crc_of(s, 0, FLASH, 30)  # the stager ignores read errors while dumping: check the data against the chip's own CRC
    if got != zlib.crc32(d):
        die(f"the dump does not match the flash CRC ({zlib.crc32(d):08x} vs {got:08x}); nothing written. Dump again.")
    open(out, "wb").write(d)
    h = hashlib.sha256(d).hexdigest()
    open(out + ".sha256", "w").write(f"{h}  {os.path.basename(out)}\n")
    print(f"dump OK: {out} ({len(d)} bytes) sha256 {h}\nCopy it to a second place now. It contains the Wi-Fi password: never publish it.")


def put(s, d):
    s.write(f"put {len(d)}\n".encode())
    t = time.time()
    buf = b""
    while b"READY" not in buf:
        buf += s.read(64)
        if b"ERR" in buf or time.time() - t > 10:
            die("the stager refused or did not answer `put`: " + buf.decode("utf-8", "replace"))
    for o in range(0, len(d), 4096):
        s.write(d[o:o + 4096])
        if s.read(1) != b".":
            die(f"block {o // 4096} was not acknowledged; parking area is incomplete")
        if o % (64 * 4096) == 0:
            print(f"{o * 100 // len(d)}%", flush=True)


def stable_crc(s, d, times=3):
    crcs = [flash_crc(s, PARK, len(d)) for _ in range(times)]
    want = zlib.crc32(d)
    print(f"CRC local {want:08x}, flash {[f'{c:08x}' for c in crcs]}")
    if len(set(crcs)) != 1 or crcs[0] != want:
        die("the CRC of the parked image is unstable or wrong. Do NOT install. Park it again; if it persists, stop and ask the human.")
    return want


def park(s, d):
    put(s, d)
    return stable_crc(s, d)


def read_until(s, marker, seconds, buf=b"", show=True):
    t = time.time()
    while marker not in buf and time.time() - t < seconds:
        c = s.read(256)
        buf += c
        if show and c:
            print(c.decode("utf-8", "replace"), end="", flush=True)
    return buf


def rehearse(s, d, repeat, dst, n):
    if n % 4096 or dst % 4096 or dst < 0x150000 or dst + n > PARK:
        die("rehearsal range must be 4 KB aligned inside 0x150000..0x250000")
    want = zlib.crc32(d[:n])
    s.write(f"rehearse {dst:x} {n} {repeat}\n".encode())
    buf = read_until(s, b"COPY-START", 20, show=False)
    if b"COPY-START" not in buf:
        die("the stager did not start the rehearsal: " + buf.decode("utf-8", "replace")[-200:])
    buf = read_until(s, b"Z", (60 + 30 * repeat) * COPY_SCALE, buf.split(b"COPY-START", 1)[1])
    if b"Z" not in buf:
        die("no end marker from the copy engine; do not go on. Power-cycle and ask the human.")
    read_until(s, b"TC001 STAGER", 40)
    got = flash_crc(s, dst, n)
    print(f"\nrehearsal CRC expected {want:08x}, flash {got:08x}")
    if got != want:
        die("the rehearsal copy is wrong. Do NOT install.")
    print("OK: rehearsal copy is identical and the stager rebooted by itself")


def dry(s, d):
    crc = park(s, d)
    out = ask(s, f"install {len(d)} {crc:x} DRY", [b"INSTALL-DRY-OK", b"ERR"], 60)
    print(out.strip())
    if "INSTALL-DRY-OK" not in out or "bootloader=1 table=1 app=1" not in out:
        die("the dry run did not answer INSTALL-DRY-OK with all three checks at 1. Do NOT install.")
    json.dump({"len": len(d), "crc": crc, "time": time.time()}, open(STATE, "w"))
    print("OK: dry run passed. The real install is `go`, and only the human runs it.")


def go(s, d, dump_path):
    try:
        st = json.load(open(STATE))
    except OSError:
        die("no dry-run record: run `dry` first")
    if st["len"] != len(d) or st["crc"] != zlib.crc32(d) or time.time() - st["time"] > 3600:
        die("the dry-run record does not match this image or is older than 1 hour: run `dry` again")
    need_dump(dump_path)
    check(s)
    print("Last chance. Power supply stable, laptop plugged in, no sleep, no other program on the port, dump copied elsewhere.")
    if input("Type INSTALL to start, anything else aborts: ") != "INSTALL":
        die("aborted by the human")
    crc = flash_crc(s, PARK, len(d))
    if crc != st["crc"]:
        die(f"the parked image changed since the dry run ({crc:08x}); nothing was written")
    s.write(f"install {len(d)} {crc:x} YES\n".encode())
    buf = read_until(s, b"COPY-START", 30)
    if b"COPY-START" not in buf:
        die("the stager refused, nothing was copied: " + buf.decode("utf-8", "replace")[-300:])
    print("\nCOPY STARTED. Do not touch anything for about a minute.")
    read_until(s, b"Z", 240 * COPY_SCALE, buf.split(b"COPY-START", 1)[1])
    s.baudrate = 115200  # NG talks 115200: switch without closing the port (closing resets the chip)
    boot = read_until(s, b"AWTRIX NG", 90)
    print("\nRESULT:", "NG booted" if b"AWTRIX NG" in boot else "no NG boot line seen: read the log above, then see AGENT.md 'Recovery'")


def main(a):
    if not a or a[0] not in ("check", "compare", "verify", "dump", "park", "rehearse", "dry", "go"):
        sys.exit(__doc__)
    if a[0] == "verify":
        return verify(a[1])
    if a[0] == "compare":
        return compare(a[1], a[2])
    if a[0] == "go" and not (sys.stdin.isatty() and sys.stdout.isatty()):
        die("the real install needs a human at a terminal. Run it yourself in a normal terminal window, not through an agent.")
    if a[0] not in ("check", "dump"):
        if len(a) < 3:
            die(f"usage: stage.py {a[0]} <image> <dump>")
        need_dump(a[2])  # before the port is even opened
    s = open_stager()
    if a[0] == "check":
        check(s)
    elif a[0] == "dump":
        check(s)
        dump(s, a[1])
    else:
        run = check(s)
        d = load_image(a[1])
        opt = dict(zip(a[3:], a[4:]))
        if a[0] == "park":
            park(s, d)
        elif a[0] == "dry":
            dry(s, d)
        elif a[0] == "go":
            go(s, d, a[2])
        elif a[0] == "rehearse":
            if run == "app1" and "--dst" not in opt:
                die("the stager runs from app1, which the default rehearsal range overlaps. Re-upload the stager so it lands in app0, "
                    "or pass a smaller --len at a higher --dst (see AGENT.md)")
            rehearse(s, d, int(opt.get("--repeat", 2)), int(opt.get("--dst", "150000"), 16), int(opt.get("--len", 1 << 20)))


if __name__ == "__main__":
    main(sys.argv[1:])
