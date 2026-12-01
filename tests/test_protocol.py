"""Protocol tests. Expected values were captured from a real scale on 2026-12-01 or are the vendor SDK's own
test vectors, except where a test says it uses a made-up address."""

from tare import protocol as p


def test_auth_challenge_matches_sdk_vector():
    exchange = p.AuthExchange("88:4A:18:80:31:49", "123e4567-e89b-1")
    assert [x.hex().upper() for x in exchange.challenge()] == [
        "C00200186A723332524B684443515575324A41FD",
        "C00201187A515839624E513D3DEC",
    ]


def test_auth_exchange_answers_the_scale_and_reads_success():
    # The same exchange a real CF577 was seen to run, rebuilt for a made-up address: the scale replies (C1)
    # with its own identifier encrypted under the shared key, we confirm (C2) with ours plus that
    # identifier, and it answers C3 for success.
    address, nonce, scale_id = "CF:12:34:56:78:9A", "0" * 15, "a1b2c3d4e5f6a7b"
    key = p._auth_key(address)
    exchange = p.AuthExchange(address, nonce)
    first, last = p._auth_packets(key, scale_id, 0xC1)
    assert exchange.feed(first) == []
    confirm = exchange.feed(last)
    assert confirm == p._auth_packets(key, f"{nonce}_{scale_id}", 0xC2)
    assert [c[0] for c in confirm] == [0xC2] * 3 and confirm[0][3] == 0x2C
    assert exchange.succeeded is None
    exchange.feed(bytes.fromhex("c301000100c3"))
    assert exchange.succeeded is True


def test_advertised_auth_flag():
    assert p.needs_auth(bytes.fromhex("123456789a00f1b5bb620d40000000000069"))
    assert not p.needs_auth(bytes.fromhex("123456789a0000"))
    assert not p.needs_auth(b"")


def test_decode_impedance_matches_the_scales_plain_frame():
    # One weigh-in: the encoded `02` frames and the plain `03` frames the scale sent alongside them.
    encoded = [0x000C030B, 0x503CDFC5, 0x207D0643, 0x506E6259, 0x00D8AFA1, 0x402110F1, 0x31E3A6D6,
               0x40D916D1, 0x20FE5EAA, 0x2008D5A3]
    plain_20khz = [3131, 3395, 229, 2397, 2558]
    plain_100khz = [2749, 2990, 220, 2037, 2185]
    decoded = [p.decode_impedance(w) for w in encoded]
    assert decoded[0::2] == plain_20khz
    assert decoded[1::2] == plain_100khz


def test_user_record_layout():
    record = p.user_record(p.Profile("ru-user-1", "ru-member-1", True, 42, 172, 97.15))
    assert len(record) == 983  # the length the scale accepted
    assert record[:9] == b"ru-user-1" and record[64:75] == b"ru-member-1"
    assert record[128:140].hex() == "2a01ac0000f3250000000000"
    assert p.cmd_store_user(len(record)).hex() == "050301d703"


def test_user_list():
    two = bytes([2]) + p.pad_id("ru-user-1") + p.pad_id("ru-user-2")
    assert [p.id_text(u) for u in p.parse_user_list(two)] == ["ru-user-1", "ru-user-2"]
    assert p.parse_user_list(bytes([0])) == []


def test_history_transfer_captured_from_the_scale():
    body = bytes.fromhex(
        "70890e6b702660002c072c00b82a4b606c475e008377c1413875f710a738724027fb1a40f4d92a30f7527c10e4a92950"
        "b4890e6b112664007abab45187017b209d52c17114daa361e4ef10309c32a35007120910b1c1d34189446b4050949d50")
    readings = p.parse_history(p.pad_id("ru-member-1") + body, p.pad_id("ru-user-1"))
    assert [(r.time, r.weight_kg, r.heart_rate) for r in readings] == [(1796114800, 98.4, 96), (1796114868, 97.45, 100)]
    assert readings[0].user_id == "ru-user-1" and readings[0].member_id == "ru-member-1"
    assert readings[0].impedance_ohm == {
        "right_arm_20khz": 319.4, "right_arm_100khz": 277.5, "left_arm_20khz": 341.6, "left_arm_100khz": 298.7,
        "trunk_20khz": 23.2, "trunk_100khz": 20.3, "right_leg_20khz": 235.9, "right_leg_100khz": 205.7,
        "left_leg_20khz": 251.3, "left_leg_100khz": 219.8}
    assert readings[0].has_impedance
    assert p.Reading.from_dict(readings[1].as_dict()) == readings[1]


def test_unassigned_history_has_no_user():
    record = bytes.fromhex("70890e6b70260000") + bytes(40)
    (reading,) = p.parse_history(bytes(64) + record, p.UNASSIGNED_USER_ID)
    assert reading.user_id == "" and reading.heart_rate is None and not reading.has_impedance


def test_chunking_and_time_sync():
    assert [c[:2].hex() for c in p.chunks(bytes(128), 20)] == [f"00{i:02x}" for i in range(8)]
    assert len(p.chunks(bytes(983), 244)) == 5
    assert p.cmd_sync_time(0x6B0E8406, 11 * 3600).hex() == "040606840e6b0b00"  # as sent on 2026-12-01
    assert p.cmd_sync_time(100, -(5 * 3600 + 1800)).hex() == "0406" + (100 + 1800).to_bytes(4, "little").hex() + "8500"
