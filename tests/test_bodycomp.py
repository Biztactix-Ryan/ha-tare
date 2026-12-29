"""Body-composition tests.

The expected values are worked out by hand from the published equations (see the module docstring for the
references), not by running the code under test. `MEASURED` is a real weigh-in on a CF577, with the figures
the scale showed on its own screen for it: the scale uses its vendor's own equations, so the test checks
that ours land near them, not on them.
"""

import math

import pytest

from tare import bodycomp as bc

MEASURED = dict(sex="m", age=42, height_cm=172, weight_kg=97.15,
                z20=[324.8, 344.3, 23.4, 239.0, 253.5], z100=[281.7, 302.5, 21.5, 205.7, 219.1])
#: What the scale displayed for MEASURED.
SCREEN_BODY_FAT_PERCENT = 32.8
SCREEN_WATER_PERCENT = 49.2

# A round-number case that can be followed on paper: 20 kHz and 100 kHz equal, so no interpolation.
# Resistance 250 + 30 + 220 = 500 ohm; index 170^2 / 500 = 57.8 cm2/ohm.
SIMPLE = dict(age=40, height_cm=170, weight_kg=70.0,
              z20=[250.0, 999.0, 30.0, 220.0, 999.0], z100=[250.0, 999.0, 30.0, 220.0, 999.0])


def test_resistance_is_right_arm_trunk_right_leg_at_50khz():
    assert bc.whole_body_resistance(SIMPLE["z20"], SIMPLE["z100"]) == pytest.approx(500.0)
    # 50 kHz lies log(2.5)/log(5) = 0.5693 of the way from 20 kHz to 100 kHz.
    fraction = math.log(2.5) / math.log(5)
    assert fraction == pytest.approx(0.5693, abs=1e-4)
    z20, z100 = [400.0, 0, 0, 0, 0], [300.0, 0, 0, 0, 0]
    assert bc.whole_body_resistance(z20, z100) == pytest.approx(400 - 100 * fraction)
    # The left side does not enter the hand-to-foot path.
    assert bc.whole_body_resistance(MEASURED["z20"], MEASURED["z100"]) == pytest.approx(542.62, abs=0.01)


def test_male_matches_the_published_equations():
    v = bc.compute(sex="m", **SIMPLE).values
    # Sun 2003: -10.68 + 0.65 x 57.8 + 0.26 x 70 + 0.02 x 500
    assert v["fat_free_mass_kg"] == pytest.approx(55.09)
    # Sun 2003: 1.20 + 0.45 x 57.8 + 0.18 x 70
    assert v["water_kg"] == pytest.approx(39.81)
    assert v["fat_mass_kg"] == pytest.approx(14.91)
    assert v["body_fat_percent"] == pytest.approx(21.3)
    assert v["water_percent"] == pytest.approx(56.871, abs=1e-3)
    # Janssen 2000: 0.401 x 57.8 + 3.825 - 0.071 x 40 + 5.102
    assert v["skeletal_muscle_kg"] == pytest.approx(29.2648)
    # Brozek 1963: 6.8 % of fat-free mass; protein is the rest.
    assert v["mineral_kg"] == pytest.approx(3.74612)
    assert v["protein_kg"] == pytest.approx(55.09 - 39.81 - 3.74612)
    # Katch-McArdle: 370 + 21.6 x 55.09
    assert v["bmr_kcal"] == pytest.approx(1559.944)
    assert v["bmi"] == pytest.approx(70 / 1.7**2)
    assert v["ideal_weight_kg"] == pytest.approx(63.58)


def test_female_matches_the_published_equations():
    v = bc.compute(sex="f", **SIMPLE).values
    # Sun 2003: -9.53 + 0.69 x 57.8 + 0.17 x 70 + 0.02 x 500
    assert v["fat_free_mass_kg"] == pytest.approx(52.252)
    # Sun 2003: 3.75 + 0.45 x 57.8 + 0.11 x 70
    assert v["water_kg"] == pytest.approx(37.46)
    # Janssen 2000, sex term 0
    assert v["skeletal_muscle_kg"] == pytest.approx(25.4398)
    assert v["bmr_kcal"] == pytest.approx(370 + 21.6 * 52.252)


def test_the_parts_add_up():
    for sex in ("m", "f"):
        v = bc.compute(**{**MEASURED, "sex": sex}).values
        assert v["fat_mass_kg"] + v["fat_free_mass_kg"] == pytest.approx(MEASURED["weight_kg"])
        assert v["water_kg"] + v["protein_kg"] + v["mineral_kg"] == pytest.approx(v["fat_free_mass_kg"])
        assert all(value >= 0 for value in v.values() if not isinstance(value, str))
        assert v["muscle_mass_kg"] == pytest.approx(v["water_kg"] + v["protein_kg"])
        assert v["skeletal_muscle_kg"] < v["fat_free_mass_kg"]


def test_a_real_weigh_in_lands_near_the_scales_own_screen():
    result = bc.compute(**MEASURED)
    assert result.ok and result.status == "ok"
    assert result.resistance_ohm == pytest.approx(542.62, abs=0.01)
    v = result.values
    assert v["bmi"] == pytest.approx(32.8, abs=0.05)  # BMI is the same formula everywhere
    # Different equations, same person: within a few points of the display, and not equal to it.
    assert v["body_fat_percent"] == pytest.approx(37.3, abs=0.1)
    assert v["water_percent"] == pytest.approx(44.5, abs=0.1)
    assert abs(v["body_fat_percent"] - SCREEN_BODY_FAT_PERCENT) < 6
    assert abs(v["water_percent"] - SCREEN_WATER_PERCENT) < 6


def test_more_impedance_means_less_lean_mass():
    lean = bc.compute(**MEASURED).values
    z20 = [z * 1.2 for z in MEASURED["z20"]]
    z100 = [z * 1.2 for z in MEASURED["z100"]]
    fatter = bc.compute(**{**MEASURED, "z20": z20, "z100": z100}).values
    assert fatter["fat_free_mass_kg"] < lean["fat_free_mass_kg"]
    assert fatter["body_fat_percent"] > lean["body_fat_percent"]
    assert fatter["skeletal_muscle_kg"] < lean["skeletal_muscle_kg"]


@pytest.mark.parametrize(("change", "status"), [
    ({"height_cm": 300}, "height out of range"),
    ({"height_cm": 50}, "height out of range"),
    ({"weight_kg": 5.0}, "weight out of range"),
    ({"weight_kg": 6563.6}, "weight out of range"),
    ({"age": 262}, "age out of range"),
    ({"z100": [281.7, 302.5, 21.5, 205.7, -5.0]}, "impedance missing"),
    ({"z20": [0.0] * 5, "z100": [0.0] * 5}, "impedance missing"),
    ({"z20": [3000.0] * 5, "z100": [3000.0] * 5}, "impedance out of range"),
    ({"z20": [10.0] * 5, "z100": [10.0] * 5}, "impedance out of range"),
])
def test_bad_inputs_give_no_values(change, status):
    result = bc.compute(**{**MEASURED, **change})
    assert (result.ok, result.status, result.values) == (False, status, {})


def test_results_stay_physical_at_the_extremes():
    # Very light with very low impedance: the equations would put fat-free mass above body weight.
    v = bc.compute(sex="m", age=30, height_cm=200, weight_kg=40.0,
                   z20=[100.0] * 5, z100=[100.0] * 5).values
    assert v["fat_free_mass_kg"] == 40.0 and v["fat_mass_kg"] == 0.0
    assert v["water_kg"] <= v["fat_free_mass_kg"]
    assert v["protein_kg"] >= 0 and v["mineral_kg"] >= 0


def test_wrong_shape_is_a_programming_error():
    with pytest.raises(ValueError):
        bc.compute(**{**MEASURED, "sex": "male"})
    with pytest.raises(ValueError):
        bc.compute(**{**MEASURED, "z20": [1.0, 2.0]})


def test_segments_share_out_the_whole_body_figures():
    for sex in ("m", "f"):
        v = bc.compute(**{**MEASURED, "sex": sex}).values
        assert sum(v[f"{s}_lean_kg"] for s in bc.SEGMENTS) == pytest.approx(v["fat_free_mass_kg"])
        assert sum(v[f"{s}_fat_kg"] for s in bc.SEGMENTS) == pytest.approx(v["fat_mass_kg"])
        assert all(v[f"{s}_fat_kg"] >= 0 and v[f"{s}_lean_kg"] > 0 for s in bc.SEGMENTS)
        # A leg holds more than an arm, and the trunk more than either.
        assert v["right_arm_lean_kg"] < v["right_leg_lean_kg"] < v["trunk_lean_kg"]
        assert v["right_arm_fat_kg"] < v["right_leg_fat_kg"] < v["trunk_fat_kg"]


def test_segment_split_follows_length_squared_over_impedance():
    # Arms 300 ohm, trunk 25, legs 250, the same at both frequencies. Lengths 0.332, 0.288, 0.491 of height:
    # arm 0.110224 / 300 = 3.67413e-4, trunk 0.082944 / 25 = 3.31776e-3, leg 0.241081 / 250 = 9.64324e-4,
    # together 5.98123e-3, so the shares are 6.1428 %, 55.4695 % and 16.1225 %.
    z = [300.0, 300.0, 25.0, 250.0, 250.0]
    lean, fat = bc.segments(80.0, 60.0, z, z)
    assert lean == pytest.approx([3.6857, 3.6857, 33.2817, 9.6735, 9.6735], abs=1e-3)
    # Segment masses 5 %, 57.8 % and 16.1 % of 80 kg, less the lean part: 0.3143, 12.9583, 3.2065 kg,
    # which already add up to the 20 kg of fat.
    assert fat == pytest.approx([0.3143, 0.3143, 12.9583, 3.2065, 3.2065], abs=1e-3)


def test_a_weaker_limb_reads_leaner_on_that_side_only():
    z20, z100 = list(MEASURED["z20"]), list(MEASURED["z100"])
    even = bc.compute(**MEASURED).values
    z20[1] *= 1.3
    z100[1] *= 1.3  # left arm
    uneven = bc.compute(**{**MEASURED, "z20": z20, "z100": z100}).values
    assert uneven["left_arm_lean_kg"] < even["left_arm_lean_kg"]
    assert uneven["fat_free_mass_kg"] == pytest.approx(even["fat_free_mass_kg"])  # right-side path unchanged


def test_segment_fat_never_goes_negative():
    # Very lean: the split would leave some segments with less mass than lean tissue.
    lean, fat = bc.segments(60.0, 58.0, [200.0, 200.0, 30.0, 300.0, 300.0], [200.0, 200.0, 30.0, 300.0, 300.0])
    assert min(fat) >= 0 and sum(fat) == pytest.approx(2.0) and sum(lean) == pytest.approx(58.0)
    assert bc.segments(60.0, 60.0, [200.0] * 5, [200.0] * 5)[1] == [0.0] * 5


def test_indices_and_ratings_match_the_published_definitions():
    v = bc.compute(sex="m", **SIMPLE).values
    # Schutz 2002: mass over height squared, 1.7^2 = 2.89 m2.
    assert v["fat_mass_index"] == pytest.approx(14.91 / 2.89)
    assert v["fat_free_mass_index"] == pytest.approx(55.09 / 2.89)
    # Gallagher 2000, men aged 40-59: 11, 22 and 28 %. 21.3 % is healthy, with nothing to lose.
    assert (v["body_fat_rating"], v["fat_to_lose_kg"]) == ("healthy", 0.0)
    # Janssen 2004, men: 29.2648 / 2.89 = 10.126, between 8.50 and 10.75; short of 10.75 x 2.89 = 31.0675 kg.
    assert v["skeletal_muscle_index"] == pytest.approx(10.1262, abs=1e-4)
    assert v["muscle_rating"] == "moderate"
    assert v["muscle_to_gain_kg"] == pytest.approx(1.8027, abs=1e-4)
    assert "visceral_fat_area_cm2" not in v and "waist_to_height_ratio" not in v


def test_body_fat_bounds_follow_gallagher_table_4():
    assert bc.body_fat_bounds("f", 30) == (21, 33, 39)
    assert bc.body_fat_bounds("f", 59) == (23, 34, 40)
    assert bc.body_fat_bounds("f", 60) == (24, 36, 42)
    assert bc.body_fat_bounds("m", 39) == (8, 20, 25)
    assert bc.body_fat_bounds("m", 40) == (11, 22, 28)
    assert bc.body_fat_bounds("m", 79) == (13, 25, 30)
    # Outside the paper's ages the nearest band is used.
    assert bc.body_fat_bounds("m", 15) == (8, 20, 25) and bc.body_fat_bounds("f", 90) == (24, 36, 42)


def test_fat_above_the_healthy_range():
    v = bc.compute(**MEASURED).values
    # 37.3 % for a man of 42 is past the 28 % that corresponds to BMI 30.
    assert v["body_fat_rating"] == "obese"
    # Fat that would be 22 % of the body with the same fat-free mass: FFM x 22 / 78.
    assert v["fat_to_lose_kg"] == pytest.approx(v["fat_mass_kg"] - v["fat_free_mass_kg"] * 22 / 78)
    assert 18 < v["fat_to_lose_kg"] < 20


def test_waist_adds_the_two_waist_figures():
    v = bc.compute(sex="m", **SIMPLE, waist_cm=90.0).values
    assert v["waist_to_height_ratio"] == pytest.approx(90 / 170)
    # Samouda 2013, men: 4.59 x 90 + 2.188 x 40 - 370.379
    assert v["visceral_fat_area_cm2"] == pytest.approx(130.241)
    v = bc.compute(sex="f", **SIMPLE, waist_cm=80.0).values
    # Samouda 2013, women: 2.439 x 80 + 2.089 x 40 + 2.510 x BMI - 257.946, BMI = 70 / 2.89
    assert v["visceral_fat_area_cm2"] == pytest.approx(195.12 + 83.56 + 2.510 * 70 / 2.89 - 257.946)
    # A small waist cannot give a negative area, and an implausible one is ignored.
    assert bc.visceral_fat_area("m", 20, 20.0, 60.0) == 0.0
    assert "visceral_fat_area_cm2" not in bc.compute(sex="m", **SIMPLE, waist_cm=9.0).values

