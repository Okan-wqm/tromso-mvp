"""Where a map tile of Copernicus Marine has a value: the opaque pixels of its picture (land and holes are transparent). Only
the alpha channel is read, from the one kind of PNG the service sends (8-bit RGBA, not interlaced); anything else is refused."""
import struct
import zlib

SIGNATURE = b'\x89PNG\r\n\x1a\n'
CHANNELS = 4


def _chunks(body):
    at = len(SIGNATURE)
    while at + 8 <= len(body):
        size, kind = struct.unpack('>I4s', body[at:at + 8])
        yield kind, body[at + 8:at + 8 + size]
        at += 12 + size


def alpha(body, side):
    """The alpha of a square picture of `side` pixels: `side` rows of `side` bytes in one bytes, 0 where it is transparent.
    ValueError for any other picture. The filters of a PNG (W3C PNG, 3rd edition, 9) work on each channel apart, so the
    three colours are never worked out."""
    parts = {}
    for kind, data in _chunks(body):
        parts[kind] = parts.get(kind, b'') + data
    if not body.startswith(SIGNATURE) or parts.get(b'IHDR') != struct.pack('>IIBBBBB', side, side, 8, 6, 0, 0, 0):
        raise ValueError('not an RGBA picture of the size asked for')
    try:
        raw = zlib.decompressobj().decompress(parts.get(b'IDAT', b''), side * (side * CHANNELS + 1))
    except zlib.error as error:
        raise ValueError('a broken picture') from error
    step = side * CHANNELS + 1
    if len(raw) != side * step:
        raise ValueError('a picture cut off')
    rows, above = [], bytes(side)
    for number in range(side):
        kind, row = raw[number * step], bytearray(raw[number * step + CHANNELS:(number + 1) * step:CHANNELS])
        if kind == 1:                                       # Sub: the pixel to the left
            for x in range(1, side):
                row[x] = (row[x] + row[x - 1]) & 255
        elif kind == 2:                                     # Up
            for x in range(side):
                row[x] = (row[x] + above[x]) & 255
        elif kind == 3:                                     # Average
            for x in range(side):
                row[x] = (row[x] + ((row[x - 1] if x else 0) + above[x]) // 2) & 255
        elif kind == 4:                                     # Paeth
            for x in range(side):
                left, corner = (row[x - 1], above[x - 1]) if x else (0, 0)
                guess = left + above[x] - corner
                by = min((abs(guess - left), 0, left), (abs(guess - above[x]), 1, above[x]), (abs(guess - corner), 2, corner))
                row[x] = (row[x] + by[2]) & 255
        elif kind:
            raise ValueError(f'no such filter: {kind}')
        above = bytes(row)
        rows.append(above)
    return b''.join(rows)
