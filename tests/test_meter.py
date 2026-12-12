"""Replay anonymous telemetry frames from an S4 and reject damaged frames."""

from custom_components.solis_local.meter import get_crc, get_log_chunk, read_measurements

POWER = "01 04 34 00 02 09 6E 01 E9 09 49 01 18 09 75 00 5E 00 00 04 89 00 00 00 54 00 00 00 9C 00 00 05 79 00 00 00 CF 00 00 02 55 00 00 00 01 00 00 03 26 00 00 04 9D 00 00 A2 89 above"
SOLAR = "01 04 38 06 77 00 02 00 01 00 01 00 02 00 00 0D E8 00 00 0D 74 00 00 46 FE 00 00 02 10 00 00 03 E3 00 BC 01 A9 00 00 26 CF 00 00 20 2F 09 01 08 40 00 29 10 84 00 29 08 0C 00 29 7A 1E above"
ENERGY = "01 04 36 00 00 02 99 00 00 00 E5 00 00 08 1D 00 62 13 8B 00 08 82 DB 00 "


def test_decode_capture():
    text = f"{SOLAR}\nreceive MODBUS_3000_3024\n{POWER}\nreceive MODBUS_3250_3274"
    data = read_measurements(text)
    assert data["grid_power"] == 1401
    assert data["grid_import_power"] == 0
    assert data["grid_export_power"] == 1401
    assert data["house_power"] == 2159
    assert data["meter_b_current"] == 2.8
    assert data["generation_energy"] == 18174
    assert round(data["pv_2_power"]) == 1733


def test_crc_and_identity():
    assert not read_measurements(POWER.replace("05 79", "05 78") + "\nreceive MODBUS_3250_3274")
    assert not read_measurements(POWER + "\nsend MODBUS_3250_3274\nreceive MODBUS_3250_3274")
    assert not read_measurements(POWER.replace("01 04", "02 04") + "\nreceive MODBUS_3250_3274")


def test_signed_import():
    frame = bytearray.fromhex(POWER.split(" above")[0])
    frame[29:33] = (-730).to_bytes(4, "big", signed=True)
    frame[-2:] = get_crc(frame[:-2]).to_bytes(2, "little")
    values = read_measurements(frame.hex(" ").upper() + " above\nreceive MODBUS_3250_3274")
    assert values["grid_import_power"] == 730
    assert values["grid_export_power"] == 0


def test_energy_frame():
    # The recorded HTTP split lost one byte. Only the complete test frame is admissible.
    tail = "AC 47 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 E5 E3 above"
    label = "\nreceive MODBUS_3275_3300"
    assert "grid_import_energy" not in read_measurements(ENERGY + tail + label)
    values = read_measurements(ENERGY + "0F " + tail + label)
    assert values["grid_import_energy"] == 5577.87
    assert values["grid_export_energy"] == 10271.43


def test_http_envelope():
    assert get_log_chunk("\x00" * 33 + ";report;" + "\x00" * 32) == "report"
    assert get_log_chunk(";;") == ""
    assert get_log_chunk("html") is None


def test_followup_energy_frame():
    frame = ("01 04 36 00 00 02 82 00 00 00 D9 00 00 07 F4 00 62 13 85 "
             "00 08 82 DB 00 0F AC 60 " + "00 " * 30 + "B6 9B above")
    request = "01 04 0C CA 00 1B 93 6F\nuart receive data is:\n"
    values = read_measurements(request + frame)
    assert values == {"grid_import_energy": 5577.87, "grid_export_energy": 10271.68}

def test_intact_frames_with_truncated_diagnostic_text():
    request = "01 04 0C CA 00 1B 93 6F\nuart receive data is:\n"
    tail = "AC 47 " + "00 " * 30 + "E5 E3"
    values = read_measurements(request + ENERGY + "0F " + tail)
    assert values["grid_import_energy"] == 5577.87

    prior = "01 04 32 " + "00 " * 40 + "00 02 09 6E 01 E9 09 49 01 18 92 FC"
    capture = prior + " above\nreceive MODBUS_3230_3249\nuart receive data is:\n" + POWER
    assert read_measurements(capture)["grid_power"] == 1401
    assert "grid_power" not in read_measurements(capture.replace("92 FC", "92 FD"))
