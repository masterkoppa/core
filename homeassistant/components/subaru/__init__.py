"""The Subaru integration."""

import logging
from types import MappingProxyType

from subarulink import Controller as SubaruAPI, InvalidCredentials, SubaruException

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    CONF_COUNTRY,
    CONF_DEVICE_ID,
    CONF_PASSWORD,
    CONF_PIN,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import (
    aiohttp_client,
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_CLIMATE_PRESET,
    DEFAULT_CLIMATE_PRESET,
    DOMAIN,
    FETCH_INTERVAL,
    MANUFACTURER,
    PLATFORMS,
    SUBENTRY_TYPE_VEHICLE,
    UPDATE_INTERVAL,
    VEHICLE_API_GEN,
    VEHICLE_HAS_EV,
    VEHICLE_HAS_REMOTE_SERVICE,
    VEHICLE_HAS_REMOTE_START,
    VEHICLE_HAS_SAFETY_SERVICE,
    VEHICLE_LAST_UPDATE,
    VEHICLE_MODEL_NAME,
    VEHICLE_MODEL_YEAR,
    VEHICLE_NAME,
    VEHICLE_VIN,
)
from .coordinator import (
    SubaruConfigEntry,
    SubaruDataUpdateCoordinator,
    SubaruRuntimeData,
)
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Subaru integration."""
    async_setup_services(hass)
    return True


def _vehicle_subentry(vin: str, title: str) -> ConfigSubentry:
    """Return a new subentry for a vehicle."""
    return ConfigSubentry(
        data=MappingProxyType({CONF_CLIMATE_PRESET: DEFAULT_CLIMATE_PRESET}),
        subentry_type=SUBENTRY_TYPE_VEHICLE,
        title=title,
        unique_id=vin,
    )


async def async_migrate_entry(hass: HomeAssistant, entry: SubaruConfigEntry) -> None:
    """Migrate old entry."""
    if entry.minor_version < 2:
        device_registry = dr.async_get(hass)
        entity_registry = er.async_get(hass)
        for device in dr.async_entries_for_config_entry(
            device_registry, entry.entry_id
        ):
            vin = next(iter(device.identifiers))[1]
            subentry = _vehicle_subentry(vin, device.name or vin)
            hass.config_entries.async_add_subentry(entry, subentry)
            # Move the entities first: moving the device removes entities
            # whose subentry does not match the device's new one
            for entity in er.async_entries_for_device(
                entity_registry, device.id, include_disabled_entities=True
            ):
                entity_registry.async_update_entity(
                    entity.entity_id, config_subentry_id=subentry.subentry_id
                )
            device_registry.async_update_device(
                device.id,
                new_config_entry_id=entry.entry_id,
                new_config_subentry_id=subentry.subentry_id,
            )
        hass.config_entries.async_update_entry(entry, minor_version=2)


async def async_setup_entry(hass: HomeAssistant, entry: SubaruConfigEntry) -> None:
    """Set up Subaru from a config entry."""
    config = entry.data
    websession = aiohttp_client.async_create_clientsession(hass)
    try:
        controller = SubaruAPI(
            websession,
            config[CONF_USERNAME],
            config[CONF_PASSWORD],
            config[CONF_DEVICE_ID],
            config[CONF_PIN],
            None,
            config[CONF_COUNTRY],
            update_interval=UPDATE_INTERVAL,
            fetch_interval=FETCH_INTERVAL,
        )
        _LOGGER.debug("Using subarulink %s", controller.version)
        await controller.connect()
    except InvalidCredentials as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN,
            translation_key="invalid_credentials",
        ) from err
    except SubaruException as err:
        raise ConfigEntryNotReady(err.message) from err

    vehicle_info = {}
    for vin in controller.get_vehicles():
        if controller.get_subscription_status(vin):
            vehicle_info[vin] = get_vehicle_info(controller, vin)

    subentry_ids = {
        subentry.unique_id: subentry_id
        for subentry_id, subentry in entry.subentries.items()
        if subentry.unique_id
    }
    for vin, info in vehicle_info.items():
        if vin not in subentry_ids:
            subentry = _vehicle_subentry(vin, info[VEHICLE_NAME])
            hass.config_entries.async_add_subentry(entry, subentry)
            subentry_ids[vin] = subentry.subentry_id

    coordinator = SubaruDataUpdateCoordinator(
        hass, entry, controller=controller, vehicle_info=vehicle_info
    )

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = SubaruRuntimeData(
        controller=controller,
        coordinator=coordinator,
        vehicles=vehicle_info,
        subentry_ids=subentry_ids,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: SubaruConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


def get_vehicle_info(controller, vin):
    """Obtain vehicle identifiers and capabilities."""
    return {
        VEHICLE_VIN: vin,
        VEHICLE_MODEL_NAME: controller.get_model_name(vin),
        VEHICLE_MODEL_YEAR: controller.get_model_year(vin),
        VEHICLE_NAME: controller.vin_to_name(vin),
        VEHICLE_HAS_EV: controller.get_ev_status(vin),
        VEHICLE_API_GEN: controller.get_api_gen(vin),
        VEHICLE_HAS_REMOTE_START: controller.get_res_status(vin),
        VEHICLE_HAS_REMOTE_SERVICE: controller.get_remote_status(vin),
        VEHICLE_HAS_SAFETY_SERVICE: controller.get_safety_status(vin),
        VEHICLE_LAST_UPDATE: 0,
    }


def get_device_info(vehicle_info):
    """Return DeviceInfo object based on vehicle info."""
    return DeviceInfo(
        identifiers={(DOMAIN, vehicle_info[VEHICLE_VIN])},
        manufacturer=MANUFACTURER,
        model=f"{vehicle_info[VEHICLE_MODEL_YEAR]} {vehicle_info[VEHICLE_MODEL_NAME]}",
        name=vehicle_info[VEHICLE_NAME],
    )
