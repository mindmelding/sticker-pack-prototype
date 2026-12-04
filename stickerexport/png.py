"""Check a deliberately narrow, bounded static PNG profile (no transcoding)."""
import struct
import zlib

SIZE = 408
MAX_BYTES = 500_000  # decimal KB, strictly below the boundary
SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Permit common color/physical-pixel annotations; reject other chunks in this profile.
METADATA = {b"cHRM": 32, b"gAMA": 4, b"sRGB": 1, b"pHYs": 9}


def paeth(left, above, corner):
    p = left + above - corner
    a, b, c = abs(p - left), abs(p - above), abs(p - corner)
    if a <= b and a <= c:
        return left
    return above if b <= c else corner


def validate_png(data):
    if len(data) >= MAX_BYTES:
        raise ValueError(f"PNG must be under {MAX_BYTES} bytes")
    if not data.startswith(SIGNATURE):
        raise ValueError("invalid PNG signature")
    offset = len(SIGNATURE)
    header = False
    ended = False
    metadata = set()
    compressed = bytearray()
    seen_idat = False
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        if end + 4 > len(data):
            raise ValueError("truncated PNG chunk")
        payload = data[offset + 8:end]
        if zlib.crc32(kind + payload) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("PNG chunk CRC mismatch")
        offset = end + 4
        if not header:
            if kind != b"IHDR" or length != 13:
                raise ValueError("PNG must begin with a valid IHDR")
            if struct.unpack(">IIBBBBB", payload) != (SIZE, SIZE, 8, 6, 0, 0, 0):
                raise ValueError(f"PNG must be {SIZE}×{SIZE}, 8-bit RGBA, non-interlaced")
            header = True
        elif kind == b"IDAT":
            seen_idat = True
            compressed.extend(payload)
        elif kind == b"IEND":
            if length or offset != len(data) or not compressed:
                raise ValueError("invalid PNG end, missing IDAT, or trailing bytes")
            ended = True
            break
        elif (kind in METADATA and not seen_idat and kind not in metadata
              and length == METADATA[kind]):
            if ((kind == b"gAMA" and not int.from_bytes(payload, "big")) or
                (kind == b"sRGB" and payload[0] > 3) or
                (kind == b"pHYs" and payload[-1] > 1)):
                raise ValueError(f"invalid PNG metadata {kind!r}")
            metadata.add(kind)
        else:
            raise ValueError(f"unexpected or unsupported PNG chunk {kind!r}")
    if not ended:
        raise ValueError("missing PNG IEND")

    stride = 1 + SIZE * 4
    expected = stride * SIZE
    try:
        stream = zlib.decompressobj()
        raw = stream.decompress(compressed, expected + 1)
    except zlib.error as exc:
        raise ValueError("invalid compressed PNG pixel data") from exc
    if len(raw) != expected or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError("PNG pixel stream is truncated, oversized, or has trailing data")

    # In RGBA8 all filters predict each channel independently. Only alpha needs reconstruction.
    previous = bytes(SIZE)
    transparent = visible = False
    for row in range(0, expected, stride):
        method = raw[row]
        if method > 4:
            raise ValueError("invalid PNG row filter")
        alpha = bytearray(raw[row + 4:row + stride:4])
        if method:
            for x in range(SIZE):
                left = alpha[x - 1] if x else 0
                above = previous[x]
                corner = previous[x - 1] if x else 0
                if method == 1:
                    prediction = left
                elif method == 2:
                    prediction = above
                elif method == 3:
                    prediction = (left + above) // 2
                else:
                    prediction = paeth(left, above, corner)
                alpha[x] = (alpha[x] + prediction) & 255
        transparent = transparent or min(alpha) < 255
        visible = visible or max(alpha) > 0
        previous = alpha
    if not transparent or not visible:
        raise ValueError("PNG needs both transparency and visible artwork")
