"""Body composition from one weigh-in, using published bioelectrical impedance equations.

Stdlib only. Nothing here comes from the scale vendor's software: every figure is computed with an
equation from the peer-reviewed literature, cited next to the code that uses it. The numbers are
therefore estimates of the same quantities the scale shows on its own screen, and they do not match the
screen exactly (see the README).

What the scale measures
-----------------------
Impedance in ohms for five body segments (right arm, left arm, trunk, right leg, left leg) at 20 kHz and
at 100 kHz.

What the equations need
-----------------------
The published equations take one number: whole-body resistance at 50 kHz, measured from the right hand to
the right foot. Two approximations get from one to the other, and both are ours:

  1. Hand-to-foot path. The current path of a classic hand-to-foot measurement runs through the right arm,
     the trunk and the right leg, so those three segment values are added.
  2. 50 kHz. Each segment's value at 50 kHz is interpolated between the 20 kHz and 100 kHz readings,
     linearly in the logarithm of frequency. At 50 kHz the body's phase angle is a few degrees, so
     impedance and resistance differ by well under 1 % and the impedance is used as the resistance.

Equations
---------
  - Fat-free mass and total body water: Sun SS, Chumlea WC, Heymsfield SB, et al. Development of
    bioelectrical impedance analysis prediction equations for body composition with the use of a
    multicomponent model for use in epidemiologic surveys. Am J Clin Nutr 2003;77:331-340 (table 5).
  - Skeletal muscle mass: Janssen I, Heymsfield SB, Baumgartner RN, Ross R. Estimation of skeletal muscle
    mass by bioelectrical impedance analysis. J Appl Physiol 2000;89:465-471.
  - Mineral share of fat-free mass (6.8 %): Brozek J, Grande F, Anderson JT, Keys A. Densitometric
    analysis of body composition: revision of some quantitative assumptions. Ann N Y Acad Sci
    1963;110:113-140.
  - Basal metabolic rate from fat-free mass: the Katch-McArdle equation (McArdle WD, Katch FI, Katch VL.
    Exercise Physiology), 370 + 21.6 x fat-free mass.
  - Body mass index, and an ideal weight at BMI 22, the middle of the WHO normal range (18.5 to 24.9).

Protein is what is left of the fat-free mass after water and mineral. Soft lean mass ("muscle mass" on most
scales) is water plus protein: the fat-free mass without its mineral.

Indices and ratings
-------------------
  - Fat mass index and fat-free mass index (mass over height squared): Schutz Y, Kyle UU, Pichard C.
    Fat-free mass index and fat mass index percentiles in Caucasians aged 18-98 y. Int J Obes
    2002;26:953-960.
  - Body fat rating, and the fat to lose to reach the healthy range: Gallagher D, Heymsfield SB, Heo M,
    et al. Healthy percentage body fat ranges: an approach for developing guidelines based on body mass
    index. Am J Clin Nutr 2000;72:694-701 (table 4). The paper gives the body fat percentage that
    corresponds to BMI 18.5, 25 and 30, by sex and age band.
  - Skeletal muscle index (skeletal muscle over height squared), its rating, and the muscle to gain to
    reach the low-risk range: Janssen I, Baumgartner RN, Ross R, Rosenberg IH, Roubenoff R. Skeletal
    muscle cutpoints associated with elevated physical disability risk in older men and women. Am J
    Epidemiol 2004;159:413-421. The cutpoints were derived in people aged 60 and over, with the Janssen
    2000 equation used above.

With a waist measurement
------------------------
  - Visceral fat area in cm2: Samouda H, Dutour A, Chaumoitre K, et al. VAT=TAAT-SAAT: innovative
    anthropometric model to predict visceral adipose tissue without resort to CT-scan or DXA. Obesity
    2013;21:E41-E50 (the waist, age and BMI model; CT at L4-L5 as reference, in a European sample). The
    paper tests it against 130 cm2 as the mark of excess visceral fat.
  - Waist-to-height ratio: Ashwell M, Gunn P, Gibson S. Waist-to-height ratio is a better screening tool
    than waist circumference and BMI for adult cardiometabolic risk factors. Obes Rev 2012;13:275-286
    (0.5 as the boundary).

Arms, legs and trunk
--------------------
The whole-body fat-free mass and fat are then shared out between the five segments. This split is our own
construction from two textbook ingredients, and is the roughest part of the calculation:

  - Lean tissue carries the current. For a cylinder of length L and resistance R, the conducting volume is
    proportional to L squared over R, which is the principle all impedance analysis rests on. Each
    segment's share of the fat-free mass is its share of L squared over R, with its impedance taken at
    50 kHz as above.
  - Segment lengths and segment masses as fractions of height and body mass: Winter DA. Biomechanics and
    Motor Control of Human Movement (table 4.1, after Dempster, and Drillis and Contini 1966). Arm 0.332 of
    height (upper arm plus forearm), leg 0.491 (thigh plus shank), trunk 0.288; arm 5.0 % of body mass,
    leg 16.1 %, trunk with head and neck 57.8 %.

A segment's fat is its mass less its fat-free mass, scaled so the five add up to the whole-body fat. The
head is not measured, so it is counted with the trunk.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

__all__ = ["SEGMENTS", "Result", "body_fat_bounds", "compute", "segments", "visceral_fat_area",
           "whole_body_resistance"]

#: Order of the five values in `z20` and `z100`.
SEGMENTS = ("right_arm", "left_arm", "trunk", "right_leg", "left_leg")

#: The segments a right hand to right foot measurement passes through.
_HAND_TO_FOOT = (SEGMENTS.index("right_arm"), SEGMENTS.index("trunk"), SEGMENTS.index("right_leg"))

#: Where 50 kHz sits between 20 kHz and 100 kHz on a logarithmic frequency axis.
_FRACTION_50KHZ = math.log(50 / 20) / math.log(100 / 20)

#: Inputs outside these are treated as a bad reading or a mistyped profile, not computed on.
HEIGHT_CM = (90, 230)
WEIGHT_KG = (10.0, 300.0)
AGE_YEARS = (6, 120)
RESISTANCE_OHM = (200.0, 1200.0)

#: Winter, table 4.1. Length as a fraction of height, mass as a fraction of body mass, in SEGMENTS order.
#: The trunk's mass includes the head and neck, which no electrode path isolates.
_ARM, _LEG, _TRUNK = 0.186 + 0.146, 0.245 + 0.246, 0.288
SEGMENT_LENGTH = (_ARM, _ARM, _TRUNK, _LEG, _LEG)
SEGMENT_MASS = (0.050, 0.050, 0.497 + 0.081, 0.161, 0.161)

#: Gallagher et al. 2000, table 4: body fat % at BMI 18.5, 25 and 30, for ages 20-39, 40-59 and 60-79.
BODY_FAT_BOUNDS = {
    "f": ((21, 33, 39), (23, 34, 40), (24, 36, 42)),
    "m": ((8, 20, 25), (11, 22, 28), (13, 25, 30)),
}
BODY_FAT_RATINGS = ("underfat", "healthy", "overfat", "obese")

#: Janssen et al. 2004: skeletal muscle index (kg/m2) at or below which disability risk is high, and
#: moderate; above the second figure it is low.
MUSCLE_INDEX_BOUNDS = {"f": (5.75, 6.75), "m": (8.50, 10.75)}
MUSCLE_RATINGS = ("low", "moderate", "normal")

WAIST_CM = (40.0, 250.0)

MINERAL_SHARE_OF_FFM = 0.068
IDEAL_BMI = 22.0


@dataclass(frozen=True)
class Result:
    """The outcome of one calculation. `values` is empty unless `ok`."""

    ok: bool
    status: str = "ok"
    values: dict[str, float | str] = field(default_factory=dict)
    #: Estimated whole-body resistance at 50 kHz, in ohms. None when the impedances were unusable.
    resistance_ohm: float | None = None


def whole_body_resistance(z20: Sequence[float], z100: Sequence[float]) -> float:
    """Right hand to right foot resistance at 50 kHz, estimated from the segment impedances (ohms)."""
    return sum(_at_50khz(z20[i], z100[i]) for i in _HAND_TO_FOOT)


def _at_50khz(z20: float, z100: float) -> float:
    return z20 + (z100 - z20) * _FRACTION_50KHZ


def segments(weight_kg: float, fat_free_kg: float, z20: Sequence[float],
             z100: Sequence[float]) -> tuple[list[float], list[float]]:
    """Share whole-body fat-free mass and fat between the segments: (fat-free kg, fat kg), SEGMENTS order."""
    volume = [length**2 / _at_50khz(a, b) for length, a, b in zip(SEGMENT_LENGTH, z20, z100, strict=True)]
    lean = [fat_free_kg * v / sum(volume) for v in volume]
    fat = [max(share * weight_kg - kg, 0.0) for share, kg in zip(SEGMENT_MASS, lean, strict=True)]
    total_fat = weight_kg - fat_free_kg
    scale = total_fat / sum(fat) if sum(fat) > 0 else 0.0
    return lean, [kg * scale for kg in fat]


def body_fat_bounds(sex: str, age: int) -> tuple[int, int, int]:
    """Gallagher's body fat % at BMI 18.5, 25 and 30 for this sex and age. Ages outside 20-79 use the
    nearest band."""
    return BODY_FAT_BOUNDS[sex][0 if age < 40 else 1 if age < 60 else 2]


def visceral_fat_area(sex: str, age: int, bmi: float, waist_cm: float) -> float:
    """Samouda et al. 2013, the model without thigh circumference. cm2 of visceral fat at L4-L5."""
    if sex == "m":
        area = 4.59 * waist_cm + 2.188 * age - 370.379
    else:
        area = 2.439 * waist_cm + 2.089 * age + 2.510 * bmi - 257.946
    return max(area, 0.0)


def _outside(value: float, limits: tuple[float, float]) -> bool:
    return not limits[0] <= value <= limits[1]


def compute(*, sex: str, age: int, height_cm: float, weight_kg: float, z20: Sequence[float],
            z100: Sequence[float], waist_cm: float | None = None) -> Result:
    """Body composition from one measurement.

    sex is 'm' or 'f'. z20 and z100 are impedances in ohms at 20 kHz and 100 kHz, each in the order of
    SEGMENTS. waist_cm is optional and adds the two waist figures; an implausible waist is ignored.
    Out-of-range inputs are not an exception: they come back as a Result with `ok` False and
    the reason in `status`.
    """
    if sex not in ("m", "f"):
        raise ValueError("sex must be 'm' or 'f'")
    if len(z20) != len(SEGMENTS) or len(z100) != len(SEGMENTS):
        raise ValueError("z20 and z100 each need 5 values (right arm, left arm, trunk, right leg, left leg)")
    male = sex == "m"

    if _outside(height_cm, HEIGHT_CM):
        return Result(ok=False, status="height out of range")
    if _outside(weight_kg, WEIGHT_KG):
        return Result(ok=False, status="weight out of range")
    if _outside(age, AGE_YEARS):
        return Result(ok=False, status="age out of range")
    if any(z <= 0 for z in (*z20, *z100)):
        return Result(ok=False, status="impedance missing")
    resistance = whole_body_resistance(z20, z100)
    if _outside(resistance, RESISTANCE_OHM):
        return Result(ok=False, status="impedance out of range", resistance_ohm=resistance)

    height_m = height_cm / 100
    bmi = weight_kg / height_m**2
    # Height squared over resistance, in cm2/ohm: the "impedance index" every equation below is built on.
    index = height_cm**2 / resistance

    # Sun et al. 2003, table 5. Fat-free mass in kg, total body water in litres (taken as kg).
    if male:
        fat_free = -10.68 + 0.65 * index + 0.26 * weight_kg + 0.02 * resistance
        water = 1.20 + 0.45 * index + 0.18 * weight_kg
    else:
        fat_free = -9.53 + 0.69 * index + 0.17 * weight_kg + 0.02 * resistance
        water = 3.75 + 0.45 * index + 0.11 * weight_kg
    fat_free = min(max(fat_free, 0.0), weight_kg)
    water = min(max(water, 0.0), fat_free)
    fat = weight_kg - fat_free

    # Janssen et al. 2000. Sex is 1 for men and 0 for women.
    skeletal_muscle = 0.401 * index + 3.825 * (1 if male else 0) - 0.071 * age + 5.102
    skeletal_muscle = min(max(skeletal_muscle, 0.0), fat_free)

    # Brozek et al. 1963: mineral is 6.8 % of the fat-free mass. Protein is the remainder.
    mineral = min(MINERAL_SHARE_OF_FFM * fat_free, fat_free - water)
    protein = fat_free - water - mineral

    def percent(mass: float) -> float:
        return 100 * mass / weight_kg

    segment_lean, segment_fat = segments(weight_kg, fat_free, z20, z100)
    by_segment = {f"{name}_lean_kg": kg for name, kg in zip(SEGMENTS, segment_lean, strict=True)}
    by_segment.update({f"{name}_fat_kg": kg for name, kg in zip(SEGMENTS, segment_fat, strict=True)})

    # Gallagher et al. 2000: where this body fat % falls, and the fat above the top of the healthy range
    # if the fat-free mass stays as it is.
    low, high, obese = body_fat_bounds(sex, age)
    fat_percent = percent(fat)
    fat_rating = BODY_FAT_RATINGS[(fat_percent >= low) + (fat_percent >= high) + (fat_percent >= obese)]
    fat_to_lose = max(fat - fat_free * high / (100 - high), 0.0)

    # Janssen et al. 2004: skeletal muscle index, and the muscle short of the low-risk range.
    muscle_index = skeletal_muscle / height_m**2
    high_risk, moderate_risk = MUSCLE_INDEX_BOUNDS[sex]
    muscle_rating = MUSCLE_RATINGS[(muscle_index > high_risk) + (muscle_index > moderate_risk)]
    muscle_to_gain = max(moderate_risk * height_m**2 - skeletal_muscle, 0.0)

    with_waist: dict[str, float] = {}
    if waist_cm is not None and not _outside(waist_cm, WAIST_CM):
        with_waist = {
            "waist_to_height_ratio": waist_cm / height_cm,
            "visceral_fat_area_cm2": visceral_fat_area(sex, age, bmi, waist_cm),
        }

    return Result(ok=True, resistance_ohm=resistance, values={
        **by_segment,
        **with_waist,
        "fat_mass_index": fat / height_m**2,
        "fat_free_mass_index": fat_free / height_m**2,
        "skeletal_muscle_index": muscle_index,
        "body_fat_rating": fat_rating,
        "muscle_rating": muscle_rating,
        "fat_to_lose_kg": fat_to_lose,
        "muscle_to_gain_kg": muscle_to_gain,
        "muscle_mass_kg": fat_free - mineral,
        "bmi": bmi,
        "ideal_weight_kg": IDEAL_BMI * height_m**2,
        "fat_free_mass_kg": fat_free,
        "fat_mass_kg": fat,
        "body_fat_percent": fat_percent,
        "water_kg": water,
        "water_percent": percent(water),
        "skeletal_muscle_kg": skeletal_muscle,
        "skeletal_muscle_percent": percent(skeletal_muscle),
        "protein_kg": protein,
        "protein_percent": percent(protein),
        "mineral_kg": mineral,
        # Katch-McArdle: kcal per day from fat-free mass in kg.
        "bmr_kcal": 370 + 21.6 * fat_free,
    })
