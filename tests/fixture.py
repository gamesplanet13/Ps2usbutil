"""A small, generated, non-playable disc image for transfer tests."""
import struct


def make_iso(path, serial="SLUS_123.45"):
    sector = 2048
    data = bytearray(24 * sector)
    start = 16 * sector
    data[start:start + 7] = b"\x01CD001\x01"
    struct.pack_into("<I", data, start + 80, 24)
    struct.pack_into("<H", data, start + 128, sector)

    def entry(name, lba, length, flags=0):
        count = (33 + len(name) + 1) // 2 * 2
        value = bytearray(count)
        value[0] = count
        struct.pack_into("<I", value, 2, lba)
        struct.pack_into("<I", value, 10, length)
        value[25] = flags
        value[32] = len(name)
        value[33:33 + len(name)] = name
        return value

    root = entry(b"\x00", 20, sector, 2)
    data[start + 156:start + 156 + len(root)] = root
    config = ("BOOT2 = cdrom0:\\" + serial + ";1\r\n").encode()
    listing = root + entry(b"SYSTEM.CNF;1", 21, len(config)) + entry((serial + ";1").encode(), 22, 4)
    data[20 * sector:20 * sector + len(listing)] = listing
    data[21 * sector:21 * sector + len(config)] = config
    data[22 * sector:22 * sector + 4] = b"TEST"
    path.write_bytes(data)
    return path
