"""Builds or updates a RingOS disk image: python3 mkfs.py IMAGE FILE... Programs are replaced, and
every other file already in the image is kept.

512-byte blocks: 0 is the label, 1-2 the table (for each block, which one comes next), 3-6 the directory, then data.
"""
import dataclasses, pathlib, struct, sys

BLOCK, BLOCKS, TABLE, DIR, DATA, FILES = 512, 512, 1, 3, 7, 64
LABEL, ENTRY = struct.pack("<8sI", b"RingFS1", BLOCKS), struct.Struct("<20sIHH4x")

@dataclasses.dataclass
class File: data: bytes; locked: bool = False

def make(files):
    table, entries, body, at = [0] * BLOCKS, b"", b"", DATA
    for name, f in files.items():
        n = -(-len(f.data) // BLOCK); entries += ENTRY.pack(name.encode(), len(f.data), at if n else 0, f.locked)
        for i in range(at, at + n - 1): table[i] = i + 1
        body += f.data.ljust(n * BLOCK, b"\0"); at += n
    if at > BLOCKS or len(files) > FILES: raise SystemExit("the files do not fit")
    return b"".join([LABEL.ljust(BLOCK, b"\0"), struct.pack(f"<{BLOCKS}H", *table), entries.ljust(FILES * ENTRY.size, b"\0"), body]).ljust(BLOCKS * BLOCK, b"\0")

def load(image):
    """Reads an image, and refuses a damaged one."""
    if len(image) != BLOCKS * BLOCK or not image.startswith(LABEL): raise ValueError("not a RingOS disk")
    table, used, files = struct.unpack_from(f"<{BLOCKS}H", image, TABLE * BLOCK), set(), {}
    for name, size, at, locked in ENTRY.iter_unpack(image[DIR * BLOCK:DATA * BLOCK]):
        if not name[0]: continue
        data = b""
        while len(data) < size:
            if not DATA <= at < BLOCKS or at in used: raise ValueError(f"damaged: {name}")
            used.add(at); data += image[at * BLOCK:(at + 1) * BLOCK]; at = table[at]
        files[name.rstrip(b"\0").decode()] = File(data[:size], bool(locked))
    return files

if __name__ == "__main__":
    image = pathlib.Path(sys.argv[1]); files = load(image.read_bytes()) if image.exists() else {}
    for p in map(pathlib.Path, sys.argv[2:]):
        data = p.read_bytes()
        if data.startswith(b"RING") or p.stem not in files: files[p.stem] = File(data, locked=p.stem == "shell")
    image.write_bytes(make(files))
