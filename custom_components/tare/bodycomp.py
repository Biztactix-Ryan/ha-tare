"""Body composition for the Lefu CF577 8-electrode scale: a pure-Python port of the vendor's
`Bh2GetBodyComposition270` (BestHealth `libbh2BodyComposition.so`, "@Best Health_V..._20250902").

Stdlib only. The port reproduces the C byte for byte: every intermediate the C holds in a `float` is rounded
to float32, in the C's evaluation order, with AArch64 conversion semantics (`fcvtzs`/`fcvtzu` truncate and
saturate, integer division by zero yields 0). It is checked against the vendor library running under
emulation by `tools/bodycomp_sweep.py`, and against vectors recorded from it in `tests/test_bodycomp.py`.

Sources: `vendor-decompiled/native/bh2-core.c` (main function), `bh2-helpers.c`, and the sub-functions
FUN_0012d47c .. FUN_0012e94c re-decompiled for this port. Float constants below are the exact bit patterns
from the disassembly; the decimal in each comment is the value the vendor wrote.

Units inside the algorithm: masses in 0.1 kg, impedances in 0.1 ohm, rates in 0.1 %.

Output buffers (as the C writes them; unwritten bytes stay 0)
--------------------------------------------------------------
A (param_2, 72 bytes): 36 x u16, twelve (value, ListMin, ListMax) triplets in 0.1 kg:
    weight, water, fat, protein, mineral, fat-free mass, muscle, bone, skeletal muscle, ICW, ECW, cell mass.
B (param_3, 104 bytes): bytes 0x00 score, 0x01 SMI x10, 0x02 SMI min, 0x03 WHR x100, 0x04/0x05 WHR min/max,
    0x06 visceral fat level, 0x07/0x08 its min/max (1, 9); then u16 at 0x0a obesity %, 0x0c/0x0e (90, 110),
    0x10 BMI x10, 0x12/0x14 (185, 230), 0x16 fat rate, 0x18/0x1a, 0x1c BMR, 0x1e/0x20, 0x22 DCI,
    0x24 ideal weight, 0x26 target weight, 0x28 weight control, 0x2a muscle control, 0x2c fat control,
    0x2e..0x3c eight exercise-equivalent numbers; bytes 0x3e body type, 0x3f body age, 0x40 BMI obesity
    level; u16 0x42 water rate (+min,max), 0x48 protein rate, 0x4e muscle rate, 0x54 skeletal muscle rate,
    0x5a subcutaneous fat kg (+min,max), 0x60 subcutaneous fat rate (+min,max).
C (param_4, 56 bytes): u16[0..4] segment fat kg, [5..9] segment fat "rate" (vs. a standard, 0.1 %),
    [10..14] segment muscle kg, [15..19] segment muscle "rate"; bytes 0x28..0x2c fat levels,
    0x2d..0x31 muscle levels, 0x32..0x34 muscle balance (arms, legs, arm-leg), 0x35..0x37 fat balance.
    Segment order everywhere: right arm, left arm, trunk, right leg, left leg.

Slot names come from the JNI wrapper (`bh2-jni.c`: GetFieldID("bh...") paired with the stack byte it reads)
and agree with what each formula computes. There are no slots left unnamed; the bytes never written are
B[0x09], B[0x41], B[0x66..0x67] (struct padding).

Slots deliberately NOT given a friendly name in `Result.values` (they are still in the raw buffers):
  - B 0x2e..0x3c, the exercise numbers (bhWalking, bhGolf, bhGateBall, bhTennis/Bicycle/Basketball,
    bhSquash/..., bhMountainClimbing, bhSwim/Jogging/..., bhBadminton/TableTennis): fixed fractions of
    weight (0.2, 0.17606, 0.18976, 0.3, 0.5, 0.32592, 0.34976, 0.22592); the unit is not evident from the C.

Vendor quirks reproduced as-is
------------------------------
  - Age is only range-checked and used for body age; nothing else depends on it.
  - Body age (B[0x3f]): for BMI >= 30.0 this library SUBTRACTS the BMI term and then clamps to age +/- 8,
    so it returns age - 8 for nearly every such user. The scale's own screen showed 50 for a 42-year-old
    with BMI 32.8 (i.e. age + 8); this library returns 34 for the same inputs. The value here is the
    library's, exactly; it is not what the scale displays in that range.
  - `fat_balance_arm_leg_level` (C[0x37]) is computed from the *muscle* level bytes C[0x2d..0x31] before
    they have been written, i.e. from whatever the caller's buffer held. Buffers start zeroed here (as in
    the reference oracle), so it is always 0.
  - Error 11 is raised by the LEFT leg impedances and 12 by the RIGHT leg; 9 by the left arm, 10 by the
    right arm. When several checks fail the last one in the C's order wins: 1, 13, 11, 12, 9, 10, 15.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Sequence
from dataclasses import dataclass, field

__all__ = ["ERRORS", "SEGMENTS", "Result", "compute", "compute_raw", "decode_impedance", "encode_impedance"]

SEGMENTS = ("right_arm", "left_arm", "trunk", "right_leg", "left_leg")

ERRORS = {
    0: "ok",
    1: "age out of range (6-99)",
    2: "height out of range (90-220 cm)",
    3: "weight out of range (10.0-200.0 kg)",
    9: "left arm impedance out of range (100-700 ohm)",
    10: "right arm impedance out of range (100-700 ohm)",
    11: "left leg impedance out of range (100-700 ohm)",
    12: "right leg impedance out of range (100-700 ohm)",
    13: "trunk impedance out of range (5-100 ohm)",
    15: "unknown product id",
}

SIZE_A, SIZE_B, SIZE_C = 72, 104, 56

# ---------------------------------------------------------------------------------------------------------
# float32 / AArch64 arithmetic
# ---------------------------------------------------------------------------------------------------------

_F = struct.Struct("<f")
_I = struct.Struct("<I")
_H = struct.Struct("<H")


def _bits(word: int) -> float:
    """The float32 with this bit pattern."""
    return _F.unpack(_I.pack(word))[0]


def _f32(x: float) -> float:
    """Round a Python float (double) to float32. Exact for one +, -, *, / on float32 operands."""
    try:
        return _F.unpack(_F.pack(x))[0]
    except OverflowError:
        return math.copysign(math.inf, x)


def _fdiv(a: float, b: float) -> float:
    if b == 0.0:
        if a == 0.0 or a != a:
            return math.nan
        return math.copysign(math.inf, a) * math.copysign(1.0, b)
    return _f32(a / b)


def _fcvtzs(x: float) -> int:
    """float -> int32, truncating toward zero, saturating, NaN -> 0. Returned as a signed int."""
    if x != x:
        return 0
    if x >= 2147483648.0:
        return 0x7FFFFFFF
    if x <= -2147483648.0:
        return -0x80000000
    return int(x)


def _fcvtzu(x: float) -> int:
    """float -> uint32, truncating toward zero, saturating, NaN -> 0."""
    if x != x or x <= 0.0:
        return 0
    if x >= 4294967296.0:
        return 0xFFFFFFFF
    return int(x)


def _s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def _s32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


def _s8(v: int) -> int:
    v &= 0xFF
    return v - 0x100 if v & 0x80 else v


def _sdiv(a: int, b: int) -> int:
    """C signed division: truncates toward zero; AArch64 gives 0 for a zero divisor."""
    if b == 0:
        return 0
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _udiv(a: int, b: int) -> int:
    return 0 if b == 0 else a // b


def _func3(c: float, x: int) -> float:
    """Func3(float c, ushort x) = c * (float)x."""
    return _f32(c * float(x & 0xFFFF))


def _func12(c: float, x: int) -> int:
    """Func12(float c, ushort x) = (uint)((float)x * c + 0.5)."""
    return _fcvtzu(_f32(_f32(float(x & 0xFFFF) * c) + 0.5))


# ---------------------------------------------------------------------------------------------------------
# constants read out of libbh2BodyComposition.so
# ---------------------------------------------------------------------------------------------------------

# Per-product trim factors for the six measured paths at 20 kHz, then the same six at 100 kHz.
# Paths: legs (RL+LL), arms (RA+LA), LA+T+LL, RA+T+RL, RA+T+LL, LA+T+RL.
_Z_TRIM = {
    # z_trim_leFu_CF577
    1: tuple(_bits(w) for w in (
        0x3F702752, 0x3F671759, 0x3F6BCD36, 0x3F6BB98C, 0x3F6C2F83, 0x3F6B573F,
        0x3F6C5048, 0x3F6A9FBE, 0x3F6BC6A8, 0x3F6B645A, 0x3F6C0EBF, 0x3F6B1C43)),
    # z_trim_leFu_CF597
    4: tuple(_bits(w) for w in (
        0x3F6E48E9, 0x3F6EAB36, 0x3F6D70A4, 0x3F6D844D, 0x3F6DB8BB, 0x3F6C2F83,
        0x3F6E9100, 0x3F744D01, 0x3F701A37, 0x3F6F212D, 0x3F6FBE77, 0x3F6F7CEE)),
    # z_trim_lEFU_CF577_2
    5: tuple(_bits(w) for w in (
        0x3F7295EA, 0x3F69930C, 0x3F6DE69B, 0x3F6E83E4, 0x3F6E5C92, 0x3F6E0DED,
        0x3F688659, 0x3F6A4A8C, 0x3F6A7EFA, 0x3F6A92A3, 0x3F6A8C15, 0x3F6A8588)),
    # z_trim_lEFU_CF597_2
    6: tuple(_bits(w) for w in (
        0x3F6E5604, 0x3F6C84B6, 0x3F6D07C8, 0x3F6C154D, 0x3F6C91D1, 0x3F6C8B44,
        0x3F6E978D, 0x3F6EE632, 0x3F6E83E4, 0x3F6CFAAD, 0x3F6D7DBF, 0x3F6E00D2)),
}

_PRODUCT7_TRIMMING = _bits(0x3F8374BC)  # 1.0270 - product 7 overrides the caller's trimming with this

_C = _bits  # shorthand: _C(0x3ecccccd) is the float32 0.4


# ---------------------------------------------------------------------------------------------------------
# impedance word coding (docs/protocol.md 5.1)
# ---------------------------------------------------------------------------------------------------------

def decode_impedance(word: int) -> int:
    """Bh22DecodeImpedance: 32-bit encoded word -> impedance in tenths of an ohm (0..65535)."""
    n = [(word >> (4 * i)) & 0xF for i in range(8)]
    a = (n[3] << 4) | n[1]
    b = n[5]
    c = (n[6] << 12) | (n[4] << 8) | (n[2] << 4) | n[0]
    return ((c - a * b) ^ a) & 0xFFFF


def encode_impedance(tenths: int) -> int:
    """An encoded word that decodes to `tenths` (the vendor uses random a, b; this picks a = b = 0)."""
    if not 0 <= tenths <= 0xFFFF:
        raise ValueError(f"impedance {tenths} out of range for encoding")
    return (((tenths >> 12) & 0xF) << 24) | (((tenths >> 8) & 0xF) << 16) | (((tenths >> 4) & 0xF) << 8) | (
        tenths & 0xF)


# ---------------------------------------------------------------------------------------------------------
# result type
# ---------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Result:
    """What the vendor function returned: its return code, the three output buffers, and named values."""

    code: int
    ok: bool
    raw_a: bytes
    raw_b: bytes
    raw_c: bytes
    values: dict[str, float] = field(default_factory=dict)
    # The ten impedances (ohms) after the per-product trim and trunk correction, as the C leaves them in the
    # input struct. Present only when the calculation ran (code 0). Order: 20 kHz x SEGMENTS, then 100 kHz.
    calibrated_ohm: tuple[float, ...] = ()

    @property
    def status(self) -> str:
        return ERRORS.get(self.code, f"error {self.code}")


class _Buf:
    """A zeroed little-endian byte buffer with the accessors the C uses."""

    __slots__ = ("b",)

    def __init__(self, size: int) -> None:
        self.b = bytearray(size)

    def u8(self, off: int) -> int:
        return self.b[off]

    def set8(self, off: int, v: int) -> None:
        self.b[off] = v & 0xFF

    def u16(self, off: int) -> int:
        return self.b[off] | (self.b[off + 1] << 8)

    def set16(self, off: int, v: int) -> None:
        self.b[off] = v & 0xFF
        self.b[off + 1] = (v >> 8) & 0xFF


# ---------------------------------------------------------------------------------------------------------
# sub-functions
# ---------------------------------------------------------------------------------------------------------

def _impedance_5_to_6(z: Sequence[int]) -> list[int]:
    """Impedance5To6: five segments -> the six paths the electrodes measure (u16 each)."""
    ra, la, t, rl, ll = z
    return [
        (rl + ll) & 0xFFFF,
        (ra + la) & 0xFFFF,
        (la + t + ll) & 0xFFFF,
        (ra + t + rl) & 0xFFFF,
        (ra + t + ll) & 0xFFFF,
        (la + t + rl) & 0xFFFF,
    ]


def _impedance_6_to_5(p: Sequence[int]) -> list[int]:
    """Impedance6To5: back to five segments. int32 arithmetic, arithmetic shift, stored as u32."""
    p0, p1, p2, p3, p4, p5 = p
    ll = (_s32(p2 + p0 * 2 - p3 + p4 - p5) >> 2) & 0xFFFFFFFF
    rl = (_s32(p0 * 2 - p2 + p3 - p4 + p5) >> 2) & 0xFFFFFFFF
    ra = (_s32(p1 * 2 - p2 + p3 + p4 - p5) >> 2) & 0xFFFFFFFF
    la = (_s32(p2 + p1 * 2 - p3 - p4 + p5) >> 2) & 0xFFFFFFFF
    t = (_s32(p2 + p3 - p1 - p0) >> 1) & 0xFFFFFFFF
    return [ra, la, t, rl, ll]


def _visceral_fat_level(male: bool, z: Sequence[int], fat_rate: int, weight: int) -> int:
    """FUN_0012d4e0 -> B[6]."""
    if male:
        base = _C(0x3F4F1AA0)  # 0.809
        c20, c100, cfat, cw = _C(0xBD978D50), _C(0x3D858794), _C(0x3CD4FDF4), _C(0x3BDB8BAC)
    else:
        base = _f32(-7.215)
        c20, c100, cfat, cw = _C(0xBC54FDF4), _C(0xBB449BA6), _C(0x3CFDF3B6), _C(0x3C8E8A72)
    v = _f32(base + _func3(c20, z[2]))
    v = _f32(v + _func3(c100, z[7]))
    v = _f32(v + _func3(cfat, fat_rate))
    v = _f32(v + _func3(cw, weight))
    if v >= 1.0:
        return _fcvtzu(v) & 0xFF
    return 1


def _body_age(age: int, bmi: int) -> int:
    """FUN_0012d64c -> B[0x3f]. All arithmetic on the stored byte, as in the C."""
    b = (age - 3) & 0xFF
    if bmi < 300:
        if bmi < 220:
            d = _sdiv((220 - bmi) * 17, 100) & 0xFF
            b = (b - d) & 0xFF if d < b else 0
        else:
            b = (b + _sdiv((bmi - 220) * 17, 100)) & 0xFF
        if age + 5 < b:
            b = (age + 5) & 0xFF
        if b < age - 5:
            b = (age - 5) & 0xFF
    else:
        d = _sdiv((bmi - 220) * 14, 100) & 0xFF
        b = (b - d) & 0xFF if d < b else 0
        if age + 8 < b:
            b = (age + 8) & 0xFF
        if b < age - 8:
            b = (age - 8) & 0xFF
    if b > 99:
        b = 99
    if b < 6:
        b = 6
    return b


def _body_type(a: _Buf, b: _Buf) -> int:
    """FUN_0012d878 -> B[0x3e]: 3x3 grid of fat rate (low/high/normal) by muscle (low/normal/high)."""
    fat, fat_min, fat_max = b.u16(0x16), b.u16(0x18), b.u16(0x1A)
    muscle, muscle_min, muscle_max = a.u16(0x24), a.u16(0x26), a.u16(0x28)
    column = 1 if muscle < muscle_min else 2 if muscle < muscle_max else 3
    if fat < fat_min:
        return column
    if fat_max < fat:
        return 3 + column
    return 6 + column


def _linear(c0: float, cw: float, cx: float, weight: int, x: int) -> int:
    """FUN_0012e8dc: (short)(c0 + cw*weight + cx*x), floored at 0. Returns u16."""
    v = _f32(c0 + _f32(cw * float(weight)))
    v = _f32(v + _f32(cx * float(x)))
    s = _s16(_fcvtzs(v))
    return 0 if s < 0 else s


def _share(total: int, z: int, z_a: int, z_b: int) -> int:
    """FUN_0012e94c(ushort, ushort, ushort, ushort): total * z / (z_a + z_b)."""
    return _udiv(((total & 0xFFFF) * (z & 0xFFFF)) & 0xFFFFFFFF, (z_a & 0xFFFF) + (z_b & 0xFFFF)) & 0xFFFFFFFF


def _std(c0: float, cu: float, cw: float, u: int, weight: int, subtract: bool = False) -> int:
    """A segment's standard mass: (short)(c0 + cu*u +/- cw*weight), floored at 1."""
    v = _f32(c0 + _f32(cu * float(u)))
    t = _f32(cw * float(weight))
    v = _f32(v - t) if subtract else _f32(v + t)
    s = _s16(_fcvtzs(v))
    return 1 if s < 1 else s


def _level(v: int, lo: int, hi: int) -> int:
    return 0 if v < lo else 1 if v < hi else 2


def _balance(c: _Buf, off_a: int, off_b: int) -> int:
    """Left/right balance level from two u16 masses."""
    total = _s16(c.u16(off_a) + c.u16(off_b))
    if total < 1:
        total = 1
    half = abs(_s16(_sdiv(_s16(c.u16(off_a)) - c.u16(off_b), 2)))
    pct = _s16(_sdiv(half * 100, total))
    return _level(pct, 6, 12)


def _arm_leg_balance(c: _Buf) -> int:
    """Both balance functions read the MUSCLE level bytes 0x2d, 0x2e, 0x30, 0x31."""
    v = _s16(_s8(c.u8(0x2D)) + c.u8(0x2E) - c.u8(0x30) - c.u8(0x31))
    return 0 if v < 3 else 1 if v < 4 else 2


def _segment_fat(weight: int, z: Sequence[int], a: _Buf, c: _Buf) -> None:
    """FUN_0012db04: fat kg per segment -> C u16[0..4]."""
    fat = a.u16(0x0C)
    arms = _linear(_C(0xBC23D70A), _C(0x3C03126F), _C(0x3DC18937), weight, fat)  # -0.01, 0.008, 0.0945
    legs = _linear(_C(0xC00FCED9), _C(0x39D1B717), _C(0x3E916873), weight, fat)  # -2.247, 0.0004, 0.284
    c.set16(4, _linear(_C(0xC0401062), _C(0x3B03126F), _C(0x3F05A1CB), weight, fat))  # -3.001, 0.002, 0.522
    c.set16(8, _share(legs, z[9], z[9], z[8]))
    c.set16(6, _share(legs, z[8], z[9], z[8]))
    c.set16(2, _share(arms, z[6], z[6], z[5]))
    c.set16(0, _share(arms, z[5], z[6], z[5]))
    rest = (fat - c.u16(8) - c.u16(6) - c.u16(2) - c.u16(0)) & 0xFFFF
    if rest < c.u16(4):
        c.set16(4, rest - 5)


def _segment_fat_levels(weight: int, a: _Buf, c: _Buf) -> None:
    """FUN_0012dcc8: fat rate per segment, fat levels, fat balance."""
    u = _sdiv(a.u16(0x0E) + a.u16(0x10), 2)
    arm = _std(_C(0xC08A8F5C), _C(0x3DDF3B64), _C(0xBB449BA6), u, weight)  # -4.33 + 0.109u + -0.003w
    leg = _std(_C(0xC0D75C29), _C(0x3E6C8B44), _C(0x3BA3D70A), u, weight, subtract=True)  # -6.73 + 0.231u - 0.005w
    trunk = _std(_C(0xC04E147B), _C(0x3EC9374C), _C(0x3B03126F), u, weight, subtract=True)  # -3.22 + 0.393u - 0.002w
    c.set16(0x0A, _udiv(c.u16(0) * 1000, arm))
    c.set16(0x0C, _udiv(c.u16(2) * 1000, arm))
    c.set16(0x0E, _udiv(c.u16(4) * 1000, trunk))
    c.set16(0x10, _udiv(c.u16(6) * 1000, leg))
    c.set16(0x12, _udiv(c.u16(8) * 1000, leg))
    for i in range(5):
        c.set8(0x28 + i, _level(c.u16(0x0A + 2 * i), 800, 1600))
    c.set8(0x35, _balance(c, 0, 2))
    c.set8(0x36, _balance(c, 6, 8))
    c.set8(0x37, _arm_leg_balance(c))  # reads bytes not yet written: see the module docstring


def _segment_muscle(weight: int, z: Sequence[int], a: _Buf, c: _Buf) -> None:
    """FUN_0012e1f0: muscle kg per segment -> C u16[10..14]."""
    fat = a.u16(0x0C)
    arms = _linear(_C(0xC044FDF4), _C(0x3DE76C8B), _C(0xBDFBE76D), weight, fat)  # -3.078, 0.113, -0.123
    legs = _linear(_C(0xBF389375), _C(0x3EAA7EFA), _C(0xBEBCED91), weight, fat)  # -0.721, 0.333, -0.369
    c.set16(0x18, _linear(_C(0xBF75C28F), _C(0x3EDFBE77), _C(0xBED3F7CF), weight, fat))  # -0.96, 0.437, -0.414
    # A limb's share goes with the OTHER limb's impedance: lower impedance, more muscle.
    c.set16(0x1C, _share(legs, z[8], z[9], z[8]))
    c.set16(0x1A, _share(legs, z[9], z[9], z[8]))
    c.set16(0x16, _share(arms, z[5], z[6], z[5]))
    c.set16(0x14, _share(arms, z[6], z[6], z[5]))
    rest = (a.u16(0x24) - c.u16(0x1C) - c.u16(0x1A) - c.u16(0x16) - c.u16(0x14)) & 0xFFFF
    if rest < c.u16(0x18):
        c.set16(0x18, rest - 10)


def _segment_muscle_levels(weight: int, a: _Buf, c: _Buf) -> None:
    """FUN_0012e3b8: muscle rate per segment, muscle levels, muscle balance."""
    u = _sdiv(a.u16(0x20) + a.u16(0x22), 2)
    arm = _std(_C(0xC15DC28F), _C(0x3D6978D5), _C(0x3C9BA5E3), u, weight)  # -13.86 + 0.057u + 0.019w
    trunk = _std(_C(0xC2350000), _C(0x3EA1CAC1), _C(0x3E29FBE7), u, weight)  # -45.25 + 0.316u + 0.166w
    leg = _std(_C(0xC17F5C29), _C(0x3DDF3B64), _C(0x3D71A9FC), u, weight)  # -15.96 + 0.109u + 0.059w
    c.set16(0x1E, _udiv(c.u16(0x14) * 1000, arm))
    c.set16(0x20, _udiv(c.u16(0x16) * 1000, arm))
    c.set16(0x22, _udiv(c.u16(0x18) * 1000, trunk))
    c.set16(0x24, _udiv(c.u16(0x1A) * 1000, leg))
    c.set16(0x26, _udiv(c.u16(0x1C) * 1000, leg))
    c.set8(0x2D, _level(c.u16(0x1E), 800, 1200))
    c.set8(0x2E, _level(c.u16(0x20), 800, 1200))
    c.set8(0x2F, _level(c.u16(0x22), 900, 1100))
    c.set8(0x30, _level(c.u16(0x24), 900, 1100))
    c.set8(0x31, _level(c.u16(0x26), 900, 1100))
    c.set8(0x32, _balance(c, 0x14, 0x16))
    c.set8(0x33, _balance(c, 0x1A, 0x1C))
    c.set8(0x34, _arm_leg_balance(c))


# ---------------------------------------------------------------------------------------------------------
# Bh2GetBodyComposition270
# ---------------------------------------------------------------------------------------------------------

def _core(product: int, trimming: float, male: bool, height: int, age: int, weight: int,
          words: Sequence[int]) -> tuple[int, _Buf, _Buf, _Buf, list[int]]:
    """The vendor function. Arguments are the input struct's fields: product/height/age bytes, weight u16
    (0.1 kg), trimming float32, ten encoded impedance words. Returns (code, A, B, C, final impedances)."""
    a, b, c = _Buf(SIZE_A), _Buf(SIZE_B), _Buf(SIZE_C)
    z = [decode_impedance(w) for w in words]

    if weight < 100 or weight > 2000:
        return 3, a, b, c, z
    if height < 90 or height > 220:
        return 2, a, b, c, z

    # GetHeightMSquare2: globals heightMSquare2 (m^2) and bmi2 (x10)
    hm2 = _fdiv(_f32(float(height) * float(height)), 10000.0)
    bmi = _fcvtzu(_fdiv(float(weight), hm2)) & 0xFFFF
    b.set16(0x10, bmi)
    b.set16(0x12, 185)
    b.set16(0x14, 230)
    a.set16(0x00, weight)
    ideal = _func12(hm2, 220 if male else 210) & 0xFFFF  # FUN_0012d47c
    b.set16(0x24, ideal)
    a.set16(0x02, _func12(_C(0x3F59999A), ideal))  # 0.85
    a.set16(0x04, ideal * 2 - a.u16(0x02))

    code = 0
    if age < 6 or age > 99:
        code = 1
    if not (50 <= z[2] <= 1000 and 50 <= z[7] <= 1000):
        code = 13
    if not (1000 <= z[4] <= 7000 and 1000 <= z[9] <= 7000):
        code = 11
    if not (1000 <= z[3] <= 7000 and 1000 <= z[8] <= 7000):
        code = 12
    if not (1000 <= z[1] <= 7000 and 1000 <= z[6] <= 7000):
        code = 9
    if not (1000 <= z[0] <= 7000 and 1000 <= z[5] <= 7000):
        code = 10
    if product > 7:
        code = 15
    if code:
        return code, a, b, c, z

    # Calibrate per measurement path, then solve back to segments.
    paths = _impedance_5_to_6(z[0:5]) + _impedance_5_to_6(z[5:10])
    trim = _Z_TRIM.get(product)
    if trim is not None:
        paths = [_func12(trim[i], paths[i]) & 0xFFFF for i in range(12)]
    z = _impedance_6_to_5(paths[0:6]) + _impedance_6_to_5(paths[6:12])

    if product == 7:
        trimming = _PRODUCT7_TRIMMING

    # Trunk correction (the C forces the bhIsHome flag on, so this always runs).
    k04, k48, k006, k012 = _C(0x3ECCCCCD), 48.0, _C(0x3BC49BA6), _C(0x3C449BA6)
    for base in (0, 5):
        v = _f32(_f32(float(z[base + 2]) * k04) + k48)
        v = _f32(v + _f32(float((z[base] + z[base + 1]) & 0xFFFFFFFF) * k006))
        v = _f32(v + _f32(float((z[base + 3] + z[base + 4]) & 0xFFFFFFFF) * k012))
        z[base + 2] = _fcvtzu(v)

    # Total body water, the main regression.
    v = _f32(_C(0x4407AF1B) - _func3(_C(0x40C4DD2F), height))  # 542.736 - 6.152*h
    v = _f32(v + _func3(_C(0x3E7BE76D), weight))  # + 0.246*w
    v = _f32(v + _fdiv(_f32(hm2 * -3350.0), _f32(float(z[2]))))
    v = _f32(v + _fdiv(_f32(hm2 * 8560.0), _f32(float(z[7]))))
    v = _f32(v + _fdiv(_f32(hm2 * -35040.0), _f32(float((z[1] + z[0]) & 0xFFFFFFFF))))
    v = _f32(v + _fdiv(_f32(hm2 * -822210.0), _f32(float((z[4] + z[3]) & 0xFFFFFFFF))))
    v = _f32(v + _fdiv(_f32(hm2 * 266460.0), _f32(float((z[6] + z[5]) & 0xFFFFFFFF))))
    v = _f32(v + _fdiv(_f32(hm2 * 807250.0), _f32(float((z[9] + z[8]) & 0xFFFFFFFF))))
    v = _f32(v + _f32(hm2 * _C(0x43493893)))  # 201.221
    v = _f32(v - _func3(_C(0x3EE3D70A), bmi))  # 0.445
    tbw = _f32(v * trimming)
    tbw_max = _func12(_C(0x3F39999A), weight) & 0xFFFF  # 0.725
    tbw_min = _func12(0.25, weight) & 0xFFFF
    if float(tbw_max) < tbw:
        tbw = float(tbw_max)
    if tbw < float(tbw_min):
        tbw = float(tbw_min)
    a.set16(0x06, _fcvtzs(_f32(tbw + 0.5)))

    def by_sex(female_bits: int, male_bits: int, x: int) -> int:
        return _func12(_C(male_bits if male else female_bits), x)

    water_std = by_sex(0x3F10C49C, 0x3F1F9724, ideal) & 0xFFFF  # 0.5655 / 0.6234 of ideal weight
    a.set16(0x08, _func12(_C(0x3F666666), water_std))  # 0.9
    a.set16(0x0A, water_std * 2 - a.u16(0x08))

    # Fat-free mass = water / 0.733, capped at 97 % of weight; fat is the rest.
    a.set16(0x1E, _fcvtzs(_f32(_fdiv(tbw, _C(0x3F3BA5E3)) + 0.5)))
    ffm_cap = _func12(_C(0x3F7851EC), weight) & 0xFFFF
    if ffm_cap < a.u16(0x1E):
        a.set16(0x1E, ffm_cap)
    a.set16(0x0C, weight - a.u16(0x1E))
    if male:
        a.set16(0x0E, _func12(_C(0x3DF5C28F), ideal))  # 0.12
        a.set16(0x10, a.u16(0x0E) << 1)
    else:
        a.set16(0x0E, _func12(_C(0x3E4CCCCD), ideal))  # 0.20
        a.set16(0x10, _func12(_C(0x3EA3D70A), ideal))  # 0.32
    a.set16(0x20, a.u16(0x02) - a.u16(0x0E))
    a.set16(0x22, a.u16(0x04) - a.u16(0x10))
    b.set16(0x16, _udiv(a.u16(0x0C) * 1000, weight))
    b.set16(0x18, 100 if male else 180)
    b.set16(0x1A, 200 if male else 280)

    # Protein
    a.set16(0x12, _fcvtzs(_f32(float(_func12(_C(0x3E8CCCCD), a.u16(0x06)) & 0xFFFF) + _C(0xBFAE147B))))
    a.set16(0x14, by_sex(0x3E0C49BA, 0x3E19999A, ideal))
    a.set16(0x16, by_sex(0x3E2B851F, 0x3E3B645A, ideal))
    # Mineral
    a.set16(0x18, weight - a.u16(0x06) - a.u16(0x0C) - a.u16(0x12))
    a.set16(0x1A, by_sex(0x3D3DA512, 0x3D51B717, ideal))
    a.set16(0x1C, by_sex(0x3D67D567, 0x3D80346E, ideal))
    # Muscle = water + protein
    a.set16(0x24, a.u16(0x06) + a.u16(0x12))
    a.set16(0x26, by_sex(0x3F2B851F, 0x3F38D4FE, ideal))
    a.set16(0x28, by_sex(0x3F51A9FC, 0x3F7DF3B6, ideal))
    # Bone = 0.812 * mineral - 0.24
    a.set16(0x2A, _fcvtzs(_f32(_f32(float(a.u16(0x18)) * _C(0x3F4FDF3B)) + _C(0xBE75C28F))))
    a.set16(0x2C, by_sex(0x3D23D70A, 0x3D3020C5, ideal))
    a.set16(0x2E, by_sex(0x3D48B439, 0x3D591687, ideal))
    # Skeletal muscle = 0.64763*FFM + 10.554 - 0.01407*w - 0.2786*h
    v = _f32(_func3(_C(0x3F25CB14), a.u16(0x1E)) + _C(0x4128DD2F))
    v = _f32(v - _func3(_C(0x3C6685DB), weight))
    v = _f32(v - _func3(_C(0x3E8EA4A9), height))
    a.set16(0x30, _fcvtzs(v))
    if male:
        a.set16(0x32, _func12(_C(0x3EE7EF9E), ideal) - 17)
        a.set16(0x34, _func12(_C(0x3F0D0E56), ideal) - 19)
    else:
        a.set16(0x32, _func12(_C(0x3ECCCCCD), ideal) - 13)
        a.set16(0x34, _func12(_C(0x3EFAE148), ideal) - 16)
    water = float(a.u16(0x06))
    # Intracellular water = 0.631*water - 1.33
    a.set16(0x36, _fcvtzs(_f32(_f32(water * _C(0x3F218937)) + _C(0xBFAA3D71))))
    a.set16(0x38, by_sex(0x3EA57A78, 0x3EB26E98, ideal))
    a.set16(0x3A, by_sex(0x3ECA233A, 0x3EDA36E3, ideal))
    # Extracellular water = 0.369*water + 1.33
    a.set16(0x3C, _fcvtzs(_f32(_f32(water * _C(0x3EBCED91)) + _C(0x3FAA3D71))))
    a.set16(0x3E, by_sex(0x3E4BC6A8, 0x3E5AB9F5, ideal))
    a.set16(0x40, by_sex(0x3E7765FE, 0x3E8594AF, ideal))
    # Body cell mass = 0.905*water - 1.96
    a.set16(0x42, _fcvtzs(_f32(_f32(water * _C(0x3F67AE14)) + _C(0xBFFAE148))))
    a.set16(0x44, by_sex(0x3EED288D, 0x3EFFBE77, ideal))
    a.set16(0x46, by_sex(0x3F10EBEE, 0x3F1C2F83, ideal))

    # Visceral fat level, then subcutaneous fat = fat - 0.27647 kg per level.
    b.set8(6, _visceral_fat_level(male, z, b.u16(0x16), weight))
    b.set8(7, 1)
    b.set8(8, 9)
    b.set16(0x5A, _fcvtzs(_f32(float(a.u16(0x0C)) + _f32(float(b.u8(6)) * _C(0xC030F0D8)))))
    b.set16(0x60, _udiv(b.u16(0x5A) * 1000, weight))
    b.set16(0x62, 86 if male else 185)
    b.set16(0x64, 167 if male else 267)
    b.set16(0x5C, (ideal * b.u16(0x62)) // 1000)  # Rate2Kg2
    b.set16(0x5E, (ideal * b.u16(0x64)) // 1000)
    # Obesity degree = weight / ideal, %
    b.set16(0x0A, _udiv(weight * 100, ideal))
    b.set16(0x0C, 90)
    b.set16(0x0E, 110)
    # BMR = 2.16*FFM + 370 (Katch-McArdle in these units); DCI = 1.3 * BMR
    b.set16(0x1C, _fcvtzs(_f32(_f32(float(a.u16(0x1E)) * _C(0x400A3D71)) + 370.0)))
    b.set16(0x1E, by_sex(0x3FBF9724, 0x3FD381D8, weight) + 370)
    b.set16(0x20, by_sex(0x3FEA2D0E, 0x40013F7D, weight) + 370)
    b.set16(0x22, _fcvtzs(_f32(float(b.u16(0x1C)) * _C(0x3FA66666))))
    # Body score
    v = _f32(_f32(float(weight) * _C(0x3E0C49BA)) + _C(0x4233FDF4))  # 0.137*w + 44.998
    v = _f32(v + _f32(float(b.u16(0x16)) * _C(0x3D9BA5E3)))  # + 0.076*fat rate
    v = _f32(v + _f32(float(a.u16(0x02)) * _C(0xBDC49BA6)))  # - 0.096*weight min
    v = _f32(v + _f32(float(a.u16(0x0C)) * _C(0xBE99999A)))  # - 0.3*fat
    v = _f32(v + _f32(float(b.u16(0x18)) * _C(0x3D6978D5)))  # + 0.057*fat rate min
    v = _f32(v + _f32(float(a.u16(0x0E)) * _C(0x3DF5C28F)))  # + 0.12*fat min
    b.set8(0, _fcvtzs(v))

    b.set8(0x3F, _body_age(age, bmi))
    b.set8(0x3E, _body_type(a, b))

    # Control targets: muscle to gain, fat to change, and the weight those imply.
    if male:
        ffm_std = _fcvtzs(_f32(_f32(float(ideal) * _C(0x3F594467)) + _C(0x3F5645A2))) & 0xFFFF  # 0.8487, 0.837
        fat_frac = _C(0x3E19999A)  # 0.15
    else:
        ffm_std = _fcvtzs(_f32(_f32(float(ideal) * _C(0x3F4212D7)) + _C(0x40D2154D))) & 0xFFFF  # 0.7581, 6.5651
        fat_frac = _C(0x3E6B851F)  # 0.23
    b.set16(0x2A, 0 if ffm_std < a.u16(0x1E) else ffm_std - a.u16(0x1E))
    v = _f32(fat_frac * _f32(float(weight + _s16(b.u16(0x2A)))))
    v = _f32(v - float(a.u16(0x0C)))
    b.set16(0x2C, _fcvtzs(_fdiv(v, _f32(1.0 - fat_frac))))
    b.set16(0x28, b.u16(0x2A) + b.u16(0x2C))
    b.set16(0x26, weight + b.u16(0x28))

    # FUN_0012d9d8: exercise numbers, fixed fractions of weight.
    w = float(weight)
    for off, k in ((0x2E, 0x3E4CCCCD), (0x30, 0x3E344913), (0x32, 0x3E425072), (0x34, 0x3E99999A),
                   (0x36, 0x3F000000), (0x38, 0x3EA6DEFC), (0x3A, 0x3EB313BE), (0x3C, 0x3E675793)):
        b.set16(off, _fcvtzu(_f32(w * _C(k))))

    _segment_fat(weight, z, a, c)
    _segment_fat_levels(weight, a, c)
    _segment_muscle(weight, z, a, c)
    _segment_muscle_levels(weight, a, c)

    # Waist-hip ratio x100 = 0.206*BMI + 1.129 + 0.158*trunk(100 kHz)
    v = _f32(_func3(_C(0x3E52F1AA), bmi) + _C(0x3F908312))
    v = _f32(v + _func3(_C(0x3E21CAC1), z[7]))
    b.set8(3, _fcvtzs(v))
    b.set8(4, 80 if male else 75)
    b.set8(5, 90 if male else 85)
    # Skeletal muscle index x10 = limb muscle / height^2 (the one double-precision operation)
    limbs = (c.u16(0x16) + c.u16(0x14) + c.u16(0x1C) + c.u16(0x1A)) & 0xFFFF
    b.set8(1, _fcvtzs(float(limbs) / hm2) if hm2 else 0)
    b.set8(2, 70 if male else 57)

    def rate(kg_off: int) -> int:  # Kg2Rate2(kg, weight)
        return _udiv(a.u16(kg_off) * 1000, a.u16(0))

    b.set16(0x4E, rate(0x24))
    b.set16(0x50, rate(0x26))
    b.set16(0x52, rate(0x28))
    b.set16(0x42, rate(0x06))
    b.set16(0x44, rate(0x08))
    b.set16(0x46, rate(0x0A))
    b.set16(0x48, rate(0x12))
    b.set16(0x4A, rate(0x14))
    b.set16(0x4C, rate(0x16))
    b.set16(0x54, rate(0x30))
    b.set16(0x56, rate(0x32))
    b.set16(0x58, rate(0x34))

    b.set8(0x40, 0 if bmi < 185 else 1 if bmi < 230 else 2 if bmi < 350 else 3 if bmi < 400 else 4)
    return 0, a, b, c, z


# ---------------------------------------------------------------------------------------------------------
# named values
# ---------------------------------------------------------------------------------------------------------

_A_TRIPLETS = (  # (u16 index of value, name stem); min and max follow at +1, +2. 0.1 kg.
    (0, "weight"), (3, "water"), (6, "fat_mass"), (9, "protein"), (12, "mineral"), (15, "fat_free_mass"),
    (18, "muscle_mass"), (21, "bone"), (24, "skeletal_muscle"), (27, "intracellular_water"),
    (30, "extracellular_water"), (33, "cell_mass"),
)
_B_RATE_TRIPLETS = (  # (byte offset of value, name stem); min and max at +2, +4. 0.1 %.
    (0x16, "body_fat"), (0x42, "water"), (0x48, "protein"), (0x4E, "muscle"), (0x54, "skeletal_muscle"),
    (0x60, "subcutaneous_fat"),
)


def _named(code: int, a: _Buf, b: _Buf, c: _Buf) -> dict[str, float]:
    if code in (2, 3):
        return {}
    v: dict[str, float] = {
        "bmi": b.u16(0x10) / 10,
        "bmi_min": b.u16(0x12) / 10,
        "bmi_max": b.u16(0x14) / 10,
        "weight_kg": a.u16(0) / 10,
        "weight_min_kg": a.u16(2) / 10,
        "weight_max_kg": a.u16(4) / 10,
        "ideal_weight_kg": b.u16(0x24) / 10,
    }
    if code != 0:
        return v  # the C stops after these when an input check fails
    for index, stem in _A_TRIPLETS:
        v[f"{stem}_kg"] = a.u16(2 * index) / 10
        v[f"{stem}_min_kg"] = a.u16(2 * index + 2) / 10
        v[f"{stem}_max_kg"] = a.u16(2 * index + 4) / 10
    for off, stem in _B_RATE_TRIPLETS:
        v[f"{stem}_percent"] = b.u16(off) / 10
        v[f"{stem}_min_percent"] = b.u16(off + 2) / 10
        v[f"{stem}_max_percent"] = b.u16(off + 4) / 10
    v.update({
        "body_score": b.u8(0),
        "skeletal_muscle_index": b.u8(1) / 10,
        "skeletal_muscle_index_min": b.u8(2) / 10,
        "waist_hip_ratio": b.u8(3) / 100,
        "waist_hip_ratio_min": b.u8(4) / 100,
        "waist_hip_ratio_max": b.u8(5) / 100,
        "visceral_fat_level": b.u8(6),
        "visceral_fat_level_min": b.u8(7),
        "visceral_fat_level_max": b.u8(8),
        "obesity_percent": b.u16(0x0A),
        "obesity_min_percent": b.u16(0x0C),
        "obesity_max_percent": b.u16(0x0E),
        "bmr_kcal": b.u16(0x1C),
        "bmr_min_kcal": b.u16(0x1E),
        "bmr_max_kcal": b.u16(0x20),
        "dci_kcal": b.u16(0x22),
        "target_weight_kg": b.u16(0x26) / 10,
        "weight_control_kg": _s16(b.u16(0x28)) / 10,
        "muscle_control_kg": _s16(b.u16(0x2A)) / 10,
        "fat_control_kg": _s16(b.u16(0x2C)) / 10,
        "body_type": b.u8(0x3E),
        "body_age_years": b.u8(0x3F),
        "bmi_obesity_level": b.u8(0x40),
        "subcutaneous_fat_kg": b.u16(0x5A) / 10,
        "subcutaneous_fat_min_kg": b.u16(0x5C) / 10,
        "subcutaneous_fat_max_kg": b.u16(0x5E) / 10,
    })
    for i, seg in enumerate(SEGMENTS):
        v[f"{seg}_fat_kg"] = c.u16(2 * i) / 10
        v[f"{seg}_fat_standard_percent"] = c.u16(0x0A + 2 * i) / 10
        v[f"{seg}_muscle_kg"] = c.u16(0x14 + 2 * i) / 10
        v[f"{seg}_muscle_standard_percent"] = c.u16(0x1E + 2 * i) / 10
        v[f"{seg}_fat_level"] = c.u8(0x28 + i)
        v[f"{seg}_muscle_level"] = c.u8(0x2D + i)
    v.update({
        "muscle_balance_arms_level": c.u8(0x32),
        "muscle_balance_legs_level": c.u8(0x33),
        "muscle_balance_arm_leg_level": c.u8(0x34),
        "fat_balance_arms_level": c.u8(0x35),
        "fat_balance_legs_level": c.u8(0x36),
        "fat_balance_arm_leg_level": c.u8(0x37),
    })
    return v


# ---------------------------------------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------------------------------------

def _clamp(v: int, hi: int) -> int:
    """Keep an out-of-range input out of range instead of letting it wrap into a valid struct field."""
    return 0 if v < 0 else hi if v > hi else v


def compute_raw(*, male: bool, age: int, height_cm: int, weight_tenths: int, words: Sequence[int],
                product: int = 5, trimming: float = 1.0) -> Result:
    """Run the algorithm on the struct's own units: weight in 0.1 kg and the ten ENCODED impedance words
    (20 kHz right arm, left arm, trunk, right leg, left leg, then the same at 100 kHz)."""
    if len(words) != 10:
        raise ValueError("need 10 impedance words")
    code, a, b, c, z = _core(
        _clamp(int(product), 0xFF), _f32(float(trimming)), bool(male), _clamp(int(height_cm), 0xFF),
        _clamp(int(age), 0xFF), _clamp(int(weight_tenths), 0xFFFF), [int(w) & 0xFFFFFFFF for w in words])
    return Result(
        code=code, ok=code == 0, raw_a=bytes(a.b), raw_b=bytes(b.b), raw_c=bytes(c.b),
        values=_named(code, a, b, c),
        calibrated_ohm=tuple(x / 10 for x in z) if code == 0 else ())


def compute(*, sex: str, age: int, height_cm: int, weight_kg: float, z20: Sequence[float],
            z100: Sequence[float], product: int = 5, trimming: float = 1.0) -> Result:
    """Body composition from one measurement.

    sex is 'm' or 'f'. z20 and z100 are impedances in ohms at 20 kHz and 100 kHz, each in the order right
    arm, left arm, trunk, right leg, left leg. product: 5 = CF577_2 (default), 1 = CF577, 4 = CF597,
    6 = CF597_2, 7 = no impedance trim and a fixed trimming of 1.027; 0, 2, 3 = no trim at all.

    Inputs are never rejected here: out-of-range values come back as the vendor's error code in
    `Result.code` (see ERRORS) with `ok` False.
    """
    if sex not in ("m", "f"):
        raise ValueError("sex must be 'm' or 'f'")
    if len(z20) != 5 or len(z100) != 5:
        raise ValueError("z20 and z100 each need 5 values (right arm, left arm, trunk, right leg, left leg)")
    words = [encode_impedance(_clamp(int(round(float(x) * 10)), 0xFFFF)) for x in (*z20, *z100)]
    return compute_raw(male=sex == "m", age=age, height_cm=height_cm,
                       weight_tenths=int(round(float(weight_kg) * 10)), words=words,
                       product=product, trimming=trimming)
