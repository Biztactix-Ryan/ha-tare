"""Body-composition port tests.

`fixtures/bodycomp_vectors.json` was recorded from the vendor's own `Bh2GetBodyComposition270` (the real
ARM64 library under emulation, tools/bodycomp_sweep.py --write-fixture): inputs, return code and the raw
output buffers. Nothing in it is derived from the code under test. The screen values in
`test_screen_ground_truth` are what the physical scale displayed for that measurement on 2026-12-01.
"""

import json
from pathlib import Path

import pytest

from tare import bodycomp as bc

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "bodycomp_vectors.json").read_text())
VECTORS = FIXTURE["vectors"]
INPUT_KEYS = ("sex", "age", "height_cm", "weight_kg", "z20", "z100", "product", "trimming")

SCREEN = dict(sex="m", age=42, height_cm=172, weight_kg=97.15,
              z20=[324.8, 344.3, 23.4, 239.0, 253.5], z100=[281.7, 302.5, 21.5, 205.7, 219.1])


def _id(index_and_vector):
    index, vector = index_and_vector
    return f"{index}-{vector.get('name', 'random').replace(' ', '_')}"


def test_fixture_covers_what_it_should():
    assert len(VECTORS) >= 200
    assert {v["code"] for v in VECTORS} == {0, 1, 2, 3, 9, 10, 11, 12, 13, 15}
    ok = [v for v in VECTORS if v["code"] == 0]
    assert {v["product"] for v in ok} >= {1, 4, 5, 6, 7}
    assert {v["sex"] for v in ok} == {"m", "f"}
    assert FIXTURE["buffer_bytes"] == {"a": bc.SIZE_A, "b": bc.SIZE_B, "c": bc.SIZE_C}


@pytest.mark.parametrize("index_and_vector", list(enumerate(VECTORS)), ids=_id)
def test_matches_vendor_library_byte_for_byte(index_and_vector):
    _, vector = index_and_vector
    result = bc.compute(**{k: vector[k] for k in INPUT_KEYS})
    assert result.code == vector["code"]
    assert result.ok == (vector["code"] == 0)
    assert result.raw_a.hex() == vector["a"]
    assert result.raw_b.hex() == vector["b"]
    assert result.raw_c.hex() == vector["c"]


def test_screen_ground_truth():
    """The measurement the scale showed on its own display; product defaults to 5 (CF577_2)."""
    vector = next(v for v in VECTORS if v.get("name") == "screen_ground_truth")
    assert {k: vector[k] for k in SCREEN} == SCREEN and vector["product"] == 5

    result = bc.compute(**SCREEN)
    assert result.ok and result.code == 0
    assert (result.raw_a.hex(), result.raw_b.hex(), result.raw_c.hex()) == (vector["a"], vector["b"], vector["c"])

    v = result.values
    # shown on the scale
    assert v["water_percent"] == 49.2
    assert v["body_fat_percent"] == 32.8
    assert v["bmi"] == 32.8
    assert v["trunk_fat_kg"] == 16.5
    assert (v["left_arm_fat_kg"], v["right_arm_fat_kg"]) == (1.9, 1.7)
    assert (v["left_leg_fat_kg"], v["right_leg_fat_kg"]) == (4.5, 4.2)
    assert v["trunk_muscle_kg"] == 29.1
    assert (v["left_arm_muscle_kg"], v["right_arm_muscle_kg"]) == (3.2, 3.4)
    assert v["right_leg_muscle_kg"] == 10.5
    # The scale showed 9.8 for the left leg; the vendor library gives 9.9.
    assert v["left_leg_muscle_kg"] == 9.9
    # The scale showed body age 50 (age + 8). This library version computes 34 (age - 8) for BMI >= 30:
    # see the module docstring. Pinned so a change here is noticed, not because 34 is what the scale shows.
    assert v["body_age_years"] == 34
    # not on the screen; pinned from the vendor library
    assert v["visceral_fat_level"] == 12
    assert v["body_score"] == 69
    assert v["weight_kg"] == 97.2
    assert v["fat_mass_kg"] == pytest.approx(31.9)
    assert v["bmr_kcal"] == 1780


def test_decode_impedance():
    # identity coding (a = b = 0) and the general form, docs/protocol.md 5.1
    assert bc.decode_impedance(bc.encode_impedance(3248)) == 3248
    for tenths in (0, 1, 50, 1000, 7000, 0xFFFF):
        assert bc.decode_impedance(bc.encode_impedance(tenths)) == tenths
    # nibbles n7..n0 = 0,1,2,3,4,5,6,7: a = 0x46, b = 2, c = 0x1357 -> (0x1357 - 0x8c) ^ 0x46
    assert bc.decode_impedance(0x01234567) == ((0x1357 - 0x46 * 2) ^ 0x46) & 0xFFFF


def test_compute_raw_takes_encoded_words():
    words = [bc.encode_impedance(round(z * 10)) for z in (*SCREEN["z20"], *SCREEN["z100"])]
    raw = bc.compute_raw(male=True, age=42, height_cm=172, weight_tenths=972, words=words)
    assert raw == bc.compute(**SCREEN)


def test_error_results_carry_no_misleading_values():
    too_light = bc.compute(**{**SCREEN, "weight_kg": 5.0})
    assert (too_light.code, too_light.ok, too_light.values) == (3, False, {})
    assert too_light.raw_a == bytes(bc.SIZE_A) and too_light.raw_b == bytes(bc.SIZE_B)

    bad_trunk = bc.compute(**{**SCREEN, "z20": [324.8, 344.3, 150.0, 239.0, 253.5]})
    assert bad_trunk.code == 13 and not bad_trunk.ok
    assert "body_fat_percent" not in bad_trunk.values
    assert bad_trunk.values["bmi"] == 32.8  # BMI and ideal weight are computed before the impedance checks
    assert bad_trunk.status.startswith("trunk")


def test_out_of_byte_range_inputs_are_errors_not_wraparounds():
    # 300 cm would wrap to 44 in the struct's byte, 262 years to 6: both must stay invalid.
    assert bc.compute(**{**SCREEN, "height_cm": 300}).code == 2
    assert bc.compute(**{**SCREEN, "age": 262}).code == 1
    assert bc.compute(**{**SCREEN, "product": 261}).code == 15
    assert bc.compute(**{**SCREEN, "weight_kg": 6563.6}).code == 3
    assert bc.compute(**{**SCREEN, "z100": [281.7, 302.5, 21.5, 205.7, -5.0]}).code == 11
