"""Collect short diagnostic windows without issuing any serial commands."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timedelta

import aiohttp
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api.local import read_inverter_cgi
from .const import DOMAIN
from .meter import get_log_chunk, read_measurements

_LOGGER = logging.getLogger(__name__)


class MeterCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, solar):
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_meter", config_entry=entry)
        self.solar = solar
        self.entry = entry
        self.store = Store(hass, 1, f"{DOMAIN}.energy.{entry.entry_id}")
        self.house_energy = 0.0
        self.previous_load = None
        self.last_energy = {}
        self.sample_times = {}
        self.live_values = {}
        self.expiry = None

    async def _async_update_data(self):
        """Return the latest serial sample when HA explicitly refreshes an entity."""
        return self.data or {}

    async def run(self):
        saved = await self.store.async_load() or {}
        self.house_energy = saved.get("house_energy", 0.0)
        self.last_energy = saved.get("counters", {})
        if "house_energy" in saved:
            self.last_energy["house_energy"] = round(self.house_energy, 4)
        self.refresh_cache()
        try:
            while True:
                delay = await self.collect()
                await asyncio.sleep(delay)
        finally:
            if self.expiry is not None:
                self.expiry.cancel()

    def refresh_cache(self):
        """Expire instantaneous readings after two missed five-minute cycles."""
        if self.expiry is not None:
            self.expiry.cancel()
            self.expiry = None
        now = datetime.now().astimezone()
        for key in list(self.live_values):
            if (now - self.sample_times[key]).total_seconds() >= 610:
                del self.live_values[key]
        self.async_set_updated_data({**self.last_energy, **self.live_values})
        if self.live_values:
            oldest = min(self.sample_times[key] for key in self.live_values)
            delay = 610 - (now - oldest).total_seconds()
            self.expiry = self.hass.loop.call_later(max(0.1, delay), self.refresh_cache)

    async def collect(self):
        # Search for one cycle on startup or after the clock drifts.
        deadline = time.monotonic() + 330
        chunks = deque()
        first = None
        failures = 0
        while time.monotonic() < deadline:
            try:
                async with self.solar.request_slot:
                    await self.solar.wait_for_slot()
                    body = await read_inverter_cgi(
                        self.solar._lan_session, self.solar._host,
                        self.solar._datalogger_password, path="/get_log.cgi",
                    )
            except (aiohttp.ClientError, TimeoutError):
                failures += 1
                if failures >= 3:
                    break
                continue
            failures = 0
            chunk = get_log_chunk(body)
            if chunk is None:
                break
            stamp = time.monotonic()
            while chunks and stamp - chunks[0][0] > 15:
                chunks.popleft()
            if chunk:
                chunks.append((stamp, chunk))
            window = "".join(value for _, value in chunks)
            if first is None and ("receive MODBUS_3000_3024" in window
                                  or "receive MODBUS_3250_3274" in window
                                  or "receive MODBUS_3275_3300" in window):
                first = time.monotonic()
            if first is not None and ("modbus data collected complete" in window
                                      or time.monotonic() - first >= 8):
                values = read_measurements(window)
                if values:
                    await self.publish(values)
                    return max(1, 279 - (time.monotonic() - first))
                first = None
                chunks.clear()
            # Let a queued status reader claim the next slot during acquisition.
            await asyncio.sleep(0)
        self.previous_load = None
        self.refresh_cache()
        return 60 if failures else 285

    async def publish(self, values):
        now = datetime.now().astimezone()
        power = values.get("ac_output")
        snapshot = self.solar.data
        if (power is None and snapshot and not snapshot.stale and snapshot.last_updated
                and abs(now - snapshot.last_updated) < timedelta(seconds=12)):
            power = snapshot.current_power_w
        if power is not None and "grid_power" in values:
            values["house_power"] = power - values["grid_power"]

        load = values.get("house_power")
        if load is not None and load >= 0:
            if self.previous_load:
                before, watts = self.previous_load
                seconds = (now - before).total_seconds()
                if 0 < seconds < 420:
                    self.house_energy += (watts + load) * seconds / 7_200_000
            self.previous_load = now, load
            values["house_energy"] = round(self.house_energy, 4)
        else:
            self.previous_load = None

        for key, value in values.items():
            self.sample_times[key] = now
            if key.endswith("_energy"):
                self.last_energy[key] = value
            else:
                self.live_values[key] = value
        self.refresh_cache()
        await self.store.async_save({"house_energy": self.house_energy, "counters": self.last_energy})
