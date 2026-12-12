"""Sensor platform: one SensorEntity per description, fed by the coordinator."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SolisCoordinator
from .models import InverterSnapshot

SENSOR_TYPES: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="current_power_w",
        name="Current power",
        native_unit_of_measurement="W",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:solar-power",
    ),
    SensorEntityDescription(
        key="yield_today_kwh",
        name="Yield today",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:solar-power",
    ),
    SensorEntityDescription(
        key="total_yield_kwh",
        name="Total yield",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
    ),
    SensorEntityDescription(
        key="inverter_temperature_c",
        name="Inverter temperature",
        native_unit_of_measurement="\u00b0C",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer",
    ),
    SensorEntityDescription(
        key="inverter_model", name="Inverter model", icon="mdi:information-outline"
    ),
    SensorEntityDescription(
        key="firmware_version", name="Firmware version", icon="mdi:information-outline"
    ),
    SensorEntityDescription(
        key="serial_no", name="Serial number", icon="mdi:identifier"
    ),
    SensorEntityDescription(
        key="last_updated",
        name="Last updated",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-outline",
    ),
)


class SolisSensor(CoordinatorEntity[SolisCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: SolisCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        device_id = coordinator.device_id
        self._attr_unique_id = f"{DOMAIN}_{device_id}_{description.key}"
        snapshot = coordinator.data
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=f"Solis Inverter {device_id}",
            manufacturer="Solis",
            model=snapshot.inverter_model if snapshot else None,
            sw_version=snapshot.firmware_version if snapshot else None,
        )

    @property
    def last_reset(self) -> datetime | None:
        """When the accumulating total was last re-zeroed (midnight reset).

        ``yield_today_kwh`` resets at local midnight (TOTAL_INCREASING "new
        meter cycle"); every other total (e.g. total yield) never resets, so
        ``last_reset`` stays ``None`` per the HA sensor contract.
        """
        if self.entity_description.key != "yield_today_kwh":
            return None
        snapshot: InverterSnapshot | None = self.coordinator.data
        return snapshot.last_reset if snapshot else None

    @property
    def native_value(self):
        value = getattr(self.coordinator.data, self.entity_description.key, None) if self.coordinator.data else None
        # Return raw values untouched. HA's SensorEntity.state converts a
        # TIMESTAMP native_value itself: since 2024.x it expects an actual
        # datetime object (it casts to datetime and reads .tzinfo) and raises
        # ValueError on an ISO string -> the entity would show "Unknown".
        return value


def get_meter_descriptions():
    groups = {
        (SensorDeviceClass.POWER, "W"): [
            "grid_power", "grid_import_power", "grid_export_power", "house_power", "ac_output",
            *(f"pv_{number}_power" for number in range(1, 4)),
            *(f"meter_{phase}_power" for phase in "abc"),
        ],
        (SensorDeviceClass.ENERGY, "kWh"): [
            "grid_import_energy", "grid_export_energy", "house_energy", "generation_energy",
        ],
        (SensorDeviceClass.FREQUENCY, "Hz"): ["grid_frequency"],
    }
    for device_class, unit, suffix in (
        (SensorDeviceClass.VOLTAGE, "V", "voltage"),
        (SensorDeviceClass.CURRENT, "A", "current"),
    ):
        groups[device_class, unit] = [
            f"{side}_{phase}_{suffix}" for side in ("meter", "ac") for phase in "abc"
        ]
    for (device_class, unit), keys in groups.items():
        for key in keys:
            name = key.replace("_", " ").capitalize()
            if key == "house_energy":
                name = "Estimated house energy"
            yield SensorEntityDescription(
                key=key, name=name, device_class=device_class,
                native_unit_of_measurement=unit,
                state_class=(SensorStateClass.TOTAL_INCREASING
                             if device_class == SensorDeviceClass.ENERGY
                             else SensorStateClass.MEASUREMENT),
            )


class MeterSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, solar, entry, description):
        super().__init__(solar.meter)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{description.key}"
        self.entity_id = f"sensor.{DOMAIN}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, solar.device_id)}, manufacturer="Solis",
            name=f"Solis Inverter {solar.device_id}",
        )

    @property
    def available(self):
        return self.coordinator.last_update_success and self.native_value is not None

    @property
    def extra_state_attributes(self):
        stamp = self.coordinator.sample_times.get(self.entity_description.key)
        return {"sample_time": stamp.isoformat()} if stamp else {}

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get(self.entity_description.key)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SolisCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [SolisSensor(coordinator, description) for description in SENSOR_TYPES],
        update_before_add=True,
    )
    async_add_entities(
        MeterSensor(coordinator, entry, description) for description in get_meter_descriptions()
    )
