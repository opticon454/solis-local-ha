# Changelog

## 20261212-1245

- Retained validated meter readings with their sample times, kept energy across gaps and decoded intact replies with clipped log labels.

## 20261212-1235

- Fixed registration and explicit refresh of serial-log sensors on Home Assistant startup.

## 20261212-1229

- Added read-only grid, phase and generation measurements from the S4 serial log.
- Added estimated house consumption and saved its accumulated energy between restarts.
- Added replay tests for complete, corrupt and truncated meter frames.
