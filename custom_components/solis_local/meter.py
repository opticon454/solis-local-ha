"""Decode read-only S4 serial diagnostics for one string-inverter collection."""

from __future__ import annotations

import re

# Start address on the wire and word count, verified against the S4 requests.
BLOCKS = {
    "3000_3024": (2999, 28),
    "3025_3049": (3024, 26),
    "3230_3249": (3229, 25),
    "3250_3274": (3249, 26),
    "3275_3300": (3274, 27),
}
REPLY = re.compile(r"(?<!\S)(01 04(?:[ \t]+[0-9A-Fa-f]{2}){3,255})(?![0-9A-Za-z])")
REQUEST = re.compile(r"(?m)^\s*(01 04(?: [0-9A-F]{2}){6})\s*\n\s*uart receive data is:\s*\Z")
LABEL = re.compile(r"(?:send|receive) MODBUS_(\w+)")


def get_log_chunk(body: str) -> str | None:
    """Use the same field as the S4 log page, ignoring padding outside it."""
    parts = body.split(";", 2)
    return parts[1] if len(parts) == 3 else None


def get_crc(frame: bytes) -> int:
    crc = 0xFFFF
    for byte in frame:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def read_registers(text: str) -> dict[int, int]:
    """Accept complete unit-one FC04 replies identified by the following receive label."""
    words = {}
    for match in REPLY.finditer(text):
        frame = bytes.fromhex(match[1])
        if len(frame) < 5 or frame[:2] != b"\x01\x04":
            continue
        if len(frame) != frame[2] + 5 or frame[2] % 2 or get_crc(frame):
            continue
        # The first following marker must acknowledge this response. A later
        # send/receive pair cannot identify a frame whose label was lost.
        following = text[match.end():].split("uart receive data is:", 1)[0]
        label = LABEL.search(following)
        block = BLOCKS.get(label[1]) if label and label[0].startswith("receive ") else None
        request = REQUEST.search(text[max(0, match.start() - 100):match.start()])
        if request:
            raw = bytes.fromhex(request[1])
            if get_crc(raw):
                continue
            asked = (int.from_bytes(raw[2:4], "big"), int.from_bytes(raw[4:6], "big"))
            if asked not in BLOCKS.values() or (block and block != asked):
                continue
            block = asked
        # Five words of the preceding block are repeated at the start of the
        # meter block. This identifies a complete reply even if its label fell
        # outside the HTTP window. Only use exact, independently checked words.
        if (block is None and frame[2] == 52 and words.get(3249, 0) & 2
                and not (label and label[0].startswith("receive "))):
            prefix = b"".join(words[a].to_bytes(2, "big") for a in range(3249, 3254))
            if frame[3:13] == prefix:
                block = BLOCKS["3250_3274"]
        if block is None or frame[2] != block[1] * 2:
            continue
        for index in range(block[1]):
            offset = 3 + 2 * index
            words[block[0] + index] = int.from_bytes(frame[offset:offset + 2], "big")
    return words


def read_measurements(text: str) -> dict[str, float]:
    words = read_registers(text)
    values = {}

    def get_pair(address: int, signed: bool = False) -> int:
        value = words[address] * 65536 + words[address + 1]
        return value - 2**32 if signed and value >= 2**31 else value

    if 2999 in words:
        values["ac_output"] = get_pair(3004)
        values["generation_energy"] = get_pair(3008)
        for i in range(3):
            v, a = words[3021 + i * 2], words[3022 + i * 2]
            values[f"pv_{i + 1}_power"] = v * a / 100
    if 3033 in words:
        for i, phase in enumerate("abc"):
            values[f"ac_{phase}_voltage"] = words[3033 + i] / 10
            values[f"ac_{phase}_current"] = words[3036 + i] / 10
        values["grid_frequency"] = words[3042] / 100
    if words.get(3249, 0) & 2 and 3263 in words:
        for i, phase in enumerate("abc"):
            values[f"meter_{phase}_voltage"] = words[3250 + i * 2] / 10
            values[f"meter_{phase}_current"] = words[3251 + i * 2] / 100
            values[f"meter_{phase}_power"] = get_pair(3256 + i * 2, signed=True)
        grid = get_pair(3262, signed=True)
        values.update(grid_power=grid, grid_import_power=max(-grid, 0),
                      grid_export_power=max(grid, 0))
        if "ac_output" in values:
            values["house_power"] = values["ac_output"] - grid
    if 3282 in words:
        values["grid_import_energy"] = get_pair(3282) / 100
        values["grid_export_energy"] = get_pair(3284) / 100
    return values
