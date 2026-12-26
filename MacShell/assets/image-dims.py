#!/usr/bin/env python3
"""Print "<width>x<height>" of a PNG, JPEG, GIF or WebP file from its header, without decoding the pixels.

Used by the desktop Quick Preview (Desktop.qml statProc) for the "Dimensions" row. The numbers match what Qt's
image readers report as the image size (no EXIF rotation; Image.autoTransform is off there). Prints nothing for
other or broken files, so the caller falls back to Qt.
"""
import os
import stat
import struct
import sys


def _jpeg(f):
    f.seek(2)
    while True:
        b = f.read(1)
        if not b:
            return None
        if b != b"\xff":
            continue
        m = f.read(1)
        while m == b"\xff":            # fill bytes
            m = f.read(1)
        if not m:
            return None
        m = m[0]
        if m in (0x01, 0xD8) or 0xD0 <= m <= 0xD7:    # markers without a length
            continue
        if m == 0xD9 or m == 0xDA:     # end of image / start of scan before any frame header
            return None
        seg = f.read(2)
        if len(seg) < 2:
            return None
        n = struct.unpack(">H", seg)[0]
        if n < 2:
            return None
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if n < 7:
                return None
            d = f.read(5)
            if len(d) < 5:
                return None
            h, w = struct.unpack(">HH", d[1:5])
            return (w, h) if w and h else None
        f.seek(n - 2, 1)


def _webp(head):
    kind = head[12:16]
    if kind == b"VP8 " and head[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", head[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if kind == b"VP8L" and head[20] == 0x2F:
        b = head[21:25]
        w = 1 + (b[0] | (b[1] & 0x3F) << 8)
        h = 1 + (b[1] >> 6 | b[2] << 2 | (b[3] & 0x0F) << 10)
        return w, h
    if kind == b"VP8X":
        w = 1 + int.from_bytes(head[24:27], "little")
        h = 1 + int.from_bytes(head[27:30], "little")
        return w, h
    return None


def dims(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        f = os.fdopen(fd, "rb")
        fd = -1
    finally:
        if fd >= 0:
            os.close(fd)
    with f:
        head = f.read(30)
        if head[:8] == b"\x89PNG\r\n\x1a\n" and head[8:16] == b"\x00\x00\x00\x0dIHDR":
            return struct.unpack(">II", head[16:24])
        if head[:3] == b"\xff\xd8\xff":
            return _jpeg(f)
        if head[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", head[6:10])
        if len(head) >= 30 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return _webp(head)
    return None


if __name__ == "__main__":
    try:
        d = dims(sys.argv[1])
    except (OSError, IndexError, struct.error):
        d = None
    if d and d[0] > 0 and d[1] > 0:
        print("%dx%d" % (d[0], d[1]))
