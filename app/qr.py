"""Zero-dependency ISO/IEC 18004 QR Code SVG generator (Versions 1–10, EC-M).

Encodes UTF-8 strings (up to 213 bytes — plenty for any Fergie URL) in Byte
mode with Reed-Solomon error correction (Level M, 15% recovery), evaluates all
eight standard masks, and outputs a crisp, single-path vector SVG with a
standard 4-module quiet zone for sharp printing at any DPI.
"""
from __future__ import annotations

import html
from functools import lru_cache

# (version, total_data_cw, ec_cw_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
_EC_M_TABLE: tuple[tuple[int, int, int, int, int, int, int], ...] = (
    (1, 16, 10, 1, 16, 0, 0),
    (2, 28, 16, 1, 28, 0, 0),
    (3, 44, 26, 1, 44, 0, 0),
    (4, 64, 18, 2, 32, 0, 0),
    (5, 86, 24, 2, 43, 0, 0),
    (6, 108, 16, 4, 27, 0, 0),
    (7, 124, 18, 4, 31, 0, 0),
    (8, 154, 22, 2, 38, 2, 39),
    (9, 182, 22, 3, 36, 2, 37),
    (10, 216, 26, 4, 43, 1, 44),
)

_ALIGN_CENTERS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

# GF(256) with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


@lru_cache(maxsize=16)
def _rs_generator(degree: int) -> tuple[int, ...]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return tuple(poly)


def _rs_remainder(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator(ec_count)
    rem = [0] * ec_count
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for i in range(ec_count):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _format_bits(mask_id: int) -> int:
    # EC Level M = 0b00
    data = (0b00 << 3) | (mask_id & 0b111)
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _mask_fn(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _choose_version(byte_len: int) -> tuple[int, int, int, int, int, int, int]:
    for row in _EC_M_TABLE:
        ver, total_data = row[0], row[1]
        count_bits = 8 if ver <= 9 else 16
        # 4-bit mode + count_bits + payload bits must fit in total_data * 8
        if 4 + count_bits + byte_len * 8 <= total_data * 8:
            return row
    raise ValueError(f"QR payload too long ({byte_len} bytes; max 213)")


def _encode_codewords(payload: bytes) -> tuple[int, list[int]]:
    ver, total_data, ec_cw, g1_n, g1_len, g2_n, g2_len = _choose_version(len(payload))
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)

    cap_bits = total_data * 8
    # Terminator (up to 4 zero bits)
    for _ in range(min(4, cap_bits - len(bits))):
        bits.append(0)
    # Pad to byte boundary
    while len(bits) % 8:
        bits.append(0)
    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i : i + 8]:
            byte = (byte << 1) | bit
        data_cw.append(byte)
    # Pad bytes 0xEC, 0x11 alternating
    pad_toggle = 0
    while len(data_cw) < total_data:
        data_cw.append(0xEC if pad_toggle == 0 else 0x11)
        pad_toggle ^= 1

    # Split into RS blocks & interleave
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for count, length in ((g1_n, g1_len), (g2_n, g2_len)):
        for _ in range(count):
            blk = data_cw[pos : pos + length]
            pos += length
            blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_cw))

    interleaved: list[int] = []
    max_data = max(len(b) for b in blocks)
    for i in range(max_data):
        for blk in blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_cw):
        for ec in ec_blocks:
            interleaved.append(ec[i])
    return ver, interleaved


def _build_base_matrix(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * version
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = dark
            is_func[r][c] = True

    # Finder patterns + 1-module white separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    dark = in_outer and (
                        dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                    set_fn(r, c, dark)

    # Timing patterns
    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Alignment patterns (skip only the 3 corners occupied by finder patterns)
    centers = _ALIGN_CENTERS[version]
    for cr in centers:
        for cc in centers:
            if (cr == 6 and cc == 6) or (cr == 6 and cc == centers[-1]) or (cr == centers[-1] and cc == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_fn(cr + dr, cc + dc, dark)

    # Reserve format info areas + fixed dark module
    for i in range(9):
        if i != 6:
            set_fn(8, i, False)
            set_fn(i, 8, False)
    for i in range(8):
        set_fn(8, size - 1 - i, False)
        set_fn(size - 1 - i, 8, False)
    set_fn(4 * version + 9, 8, True)

    # Version info blocks (versions >= 7)
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_fn(a, b, dark)
            set_fn(b, a, dark)

    return modules, is_func


def _write_format(modules: list[list[bool]], mask_id: int) -> None:
    size = len(modules)
    fbits = _format_bits(mask_id)
    # Copy 1: around top-left finder (bit 0 at (8,0) .. bit 14 at (0,8))
    coords1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    # Copy 2: bottom-left (bits 14..8 top->bottom) & top-right (bits 7..0 left->right)
    coords2 = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    # ISO 18004: bit 14 (MSB) goes at (8,0) and (size-1, 8); bit 0 (LSB) at (0,8) and (8, size-1)
    for idx in range(15):
        dark = bool((fbits >> (14 - idx)) & 1)
        r1, c1 = coords1[idx]
        r2, c2 = coords2[idx]
        modules[r1][c1] = dark
        modules[r2][c2] = dark


def _place_data(modules: list[list[bool]], is_func: list[list[bool]], codewords: list[int]) -> None:
    size = len(modules)
    bit_idx = 0
    total_bits = len(codewords) * 8
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    if bit_idx < total_bits:
                        cw = codewords[bit_idx >> 3]
                        dark = bool((cw >> (7 - (bit_idx & 7))) & 1)
                        bit_idx += 1
                    else:
                        dark = False
                    modules[r][c] = dark
        upward = not upward
        col -= 2


def _penalty(modules: list[list[bool]]) -> int:
    size = len(modules)
    score = 0

    # N1: runs of 5+ same colour in rows and columns
    for r in range(size):
        run_c = modules[r][0]
        run_len = 1
        for c in range(1, size):
            if modules[r][c] == run_c:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_c = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_c = modules[0][c]
        run_len = 1
        for r in range(1, size):
            if modules[r][c] == run_c:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_c = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # N2: 2x2 blocks of same colour
    for r in range(size - 1):
        row0, row1 = modules[r], modules[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                score += 3

    # N3: finder-like patterns in rows and columns
    p1 = (True, False, True, True, True, False, True, False, False, False, False)
    p2 = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(size):
        row = modules[r]
        for c in range(size - 10):
            sl = tuple(row[c : c + 11])
            if sl == p1 or sl == p2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            sl = tuple(modules[r + k][c] for k in range(11))
            if sl == p1 or sl == p2:
                score += 40

    # N4: dark ratio balance
    dark = sum(1 for row in modules for cell in row if cell)
    pct = (dark * 100) // (size * size)
    k = min(abs(pct - 50) // 5, abs(pct - 45) // 5)
    score += k * 10
    return score


@lru_cache(maxsize=256)
def qr_matrix(text: str) -> tuple[tuple[bool, ...], ...]:
    """Encode ``text`` into a square boolean QR matrix (True = dark module)."""
    payload = text.encode("utf-8")
    version, codewords = _encode_codewords(payload)
    base, is_func = _build_base_matrix(version)
    _place_data(base, is_func, codewords)

    size = len(base)
    best_grid: list[list[bool]] | None = None
    best_score = 10**9
    for mask_id in range(8):
        cand = [
            [
                (not base[r][c]) if (not is_func[r][c] and _mask_fn(mask_id, r, c)) else base[r][c]
                for c in range(size)
            ]
            for r in range(size)
        ]
        _write_format(cand, mask_id)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    assert best_grid is not None
    return tuple(tuple(row) for row in best_grid)


def qr_svg(text: str, *, quiet: int = 4, label: str = "QR code") -> str:
    """Render ``text`` as an inline-ready, crisp vector SVG QR code."""
    grid = qr_matrix(text)
    n = len(grid)
    full = n + 2 * quiet
    parts: list[str] = []
    for r, row in enumerate(grid):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                parts.append(f"M{start + quiet},{r + quiet}h{c - start}v1h-{c - start}z")
            else:
                c += 1
    path_d = "".join(parts)
    aria = html.escape(label, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full} {full}" '
        f'role="img" aria-label="{aria}" shape-rendering="crispEdges">'
        f'<rect width="{full}" height="{full}" fill="#fff"/>'
        f'<path d="{path_d}" fill="#111"/>'
        f"</svg>"
    )
