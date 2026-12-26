"""Test Subaru component setup and updates."""

from unittest.mock import patch

from pytest_homeassistant.common import MockConfigEntry
from subarulink import InvalidCredentials, SubaruException

from homeassistant.components.homeassistant import (
    DOMAIN as HA_DOMAIN,
    HomeAssistantService,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.subaru.const import (
    CONF_CLIMATE_PRESET,
    DOMAIN,
    SUBENTRY_TYPE_VEHICLE,
)
from homeassistant.components.subaru.services import SubaruService
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CommonServiceArgument
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .api_responses import (
    TEST_VIN_1_G1,
    TEST_VIN_2_EV,
    TEST_VIN_3_G3,
    TEST_VIN_4_G4,
    VEHICLE_DATA,
    VEHICLE_STATUS_EV,
    VEHICLE_STATUS_G3,
)
from .conftest import (
    MOCK_API_FETCH,
    MOCK_API_UPDATE,
    TEST_CONFIG_ENTRY,
    TEST_ENTITY_ID,
    setup_subaru_config_entry,
)


async def test_action_registered_after_unload(
    hass: HomeAssistant, ev_entry: MockConfigEntry
) -> None:
    """Test the action is registered at integration setup, not per entry."""
    assert await hass.config_entries.async_unload(ev_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.services.has_service(DOMAIN, SubaruService.UNLOCK_SPECIFIC_DOOR)


async def test_setup_ev(hass: HomeAssistant, ev_entry) -> None:
    """Test setup with an EV vehicle."""
    check_entry = hass.config_entries.async_get_entry(ev_entry.entry_id)
    assert check_entry
    assert check_entry.state is ConfigEntryState.LOADED
    assert [s.unique_id for s in check_entry.subentries.values()] == [TEST_VIN_2_EV]


async def test_setup_g3(hass: HomeAssistant, subaru_config_entry) -> None:
    """Test setup with a G3 vehicle ."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_3_G3],
        vehicle_data=VEHICLE_DATA[TEST_VIN_3_G3],
        vehicle_status=VEHICLE_STATUS_G3,
    )
    check_entry = hass.config_entries.async_get_entry(subaru_config_entry.entry_id)
    assert check_entry
    assert check_entry.state is ConfigEntryState.LOADED


async def test_setup_g4(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, subaru_config_entry
) -> None:
    """Test setup with a G4 vehicle (2026+ models report api_gen "g4")."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_4_G4],
        vehicle_data=VEHICLE_DATA[TEST_VIN_4_G4],
        vehicle_status=VEHICLE_STATUS_G3,
    )
    check_entry = hass.config_entries.async_get_entry(subaru_config_entry.entry_id)
    assert check_entry
    assert check_entry.state is ConfigEntryState.LOADED
    # Gen4 must receive both Gen2+ and Gen3+ sensor sets; without this, only
    # the odometer was created on 2026 model year vehicles.
    assert entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"{TEST_VIN_4_G4}_AVG_FUEL_CONSUMPTION"
    )
    assert entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"{TEST_VIN_4_G4}_REMAINING_FUEL_PERCENT"
    )


async def test_setup_g1(hass: HomeAssistant, subaru_config_entry) -> None:
    """Test setup with a G1 vehicle."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_1_G1],
        vehicle_data=VEHICLE_DATA[TEST_VIN_1_G1],
    )
    check_entry = hass.config_entries.async_get_entry(subaru_config_entry.entry_id)
    assert check_entry
    assert check_entry.state is ConfigEntryState.LOADED


async def test_unsuccessful_connect(hass: HomeAssistant, subaru_config_entry) -> None:
    """Test unsuccessful connect due to connectivity."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        connect_effect=SubaruException("Service Unavailable"),
        vehicle_list=[TEST_VIN_2_EV],
        vehicle_data=VEHICLE_DATA[TEST_VIN_2_EV],
        vehicle_status=VEHICLE_STATUS_EV,
    )
    check_entry = hass.config_entries.async_get_entry(subaru_config_entry.entry_id)
    assert check_entry
    assert check_entry.state is ConfigEntryState.SETUP_RETRY


async def test_invalid_credentials(hass: HomeAssistant, subaru_config_entry) -> None:
    """Test invalid credentials."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        connect_effect=InvalidCredentials("Invalid Credentials"),
        vehicle_list=[TEST_VIN_2_EV],
        vehicle_data=VEHICLE_DATA[TEST_VIN_2_EV],
        vehicle_status=VEHICLE_STATUS_EV,
    )
    check_entry = hass.config_entries.async_get_entry(subaru_config_entry.entry_id)
    assert check_entry
    assert check_entry.state is ConfigEntryState.SETUP_ERROR
    assert check_entry.reason == "Invalid MySubaru account credentials"
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == check_entry.entry_id


async def test_update_skip_unsubscribed(
    hass: HomeAssistant, subaru_config_entry
) -> None:
    """Test update function skips vehicles without subscription."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_1_G1],
        vehicle_data=VEHICLE_DATA[TEST_VIN_1_G1],
    )

    with patch(MOCK_API_FETCH) as mock_fetch:
        await hass.services.async_call(
            HA_DOMAIN,
            HomeAssistantService.UPDATE_ENTITY,
            {CommonServiceArgument.ENTITY_ID: TEST_ENTITY_ID},
            blocking=True,
        )

        await hass.async_block_till_done()
        mock_fetch.assert_not_called()


async def test_update_disabled(hass: HomeAssistant, ev_entry) -> None:
    """Test update function disable option."""
    with (
        patch(
            MOCK_API_FETCH,
            side_effect=SubaruException("403 Error"),
        ),
        patch(
            MOCK_API_UPDATE,
        ) as mock_update,
    ):
        await hass.services.async_call(
            HA_DOMAIN,
            HomeAssistantService.UPDATE_ENTITY,
            {CommonServiceArgument.ENTITY_ID: TEST_ENTITY_ID},
            blocking=True,
        )
        await hass.async_block_till_done()
        mock_update.assert_not_called()


async def test_fetch_failed(hass: HomeAssistant, subaru_config_entry) -> None:
    """Test setup retries when the first fetch fails."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_2_EV],
        vehicle_data=VEHICLE_DATA[TEST_VIN_2_EV],
        vehicle_status=VEHICLE_STATUS_EV,
        fetch_effect=SubaruException("403 Error"),
    )

    assert subaru_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_fetch_invalid_credentials(
    hass: HomeAssistant, subaru_config_entry: MockConfigEntry
) -> None:
    """Test invalid credentials when fetching data start a reauth flow."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_2_EV],
        vehicle_data=VEHICLE_DATA[TEST_VIN_2_EV],
        vehicle_status=VEHICLE_STATUS_EV,
        fetch_effect=InvalidCredentials("Invalid Credentials"),
    )

    assert subaru_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == subaru_config_entry.entry_id


async def test_unload_entry(hass: HomeAssistant, ev_entry) -> None:
    """Test that entry is unloaded."""
    assert ev_entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(ev_entry.entry_id)
    await hass.async_block_till_done()
    assert ev_entry.state is ConfigEntryState.NOT_LOADED


async def test_migrate_vehicles_to_subentries(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test existing vehicle devices and entities move to vehicle subentries."""
    entry = MockConfigEntry(**{**TEST_CONFIG_ENTRY, "minor_version": 1})
    entry.add_to_hass(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, TEST_VIN_2_EV)},
        name="test_vehicle_2",
    )
    entity = entity_registry.async_get_or_create(
        SENSOR_DOMAIN,
        DOMAIN,
        f"{TEST_VIN_2_EV}_ODOMETER",
        config_entry=entry,
        device_id=device.id,
    )
    disabled = entity_registry.async_get_or_create(
        SENSOR_DOMAIN,
        DOMAIN,
        f"{TEST_VIN_2_EV}_RANGE",
        config_entry=entry,
        device_id=device.id,
        disabled_by=er.RegistryEntryDisabler.USER,
    )

    # The migration runs even when the account cannot be reached
    await setup_subaru_config_entry(
        hass, entry, connect_effect=SubaruException("503 Error")
    )

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.minor_version == 2
    subentry = next(iter(entry.subentries.values()))
    assert subentry.subentry_type == SUBENTRY_TYPE_VEHICLE
    assert subentry.unique_id == TEST_VIN_2_EV
    assert subentry.title == "test_vehicle_2"
    assert subentry.data == {CONF_CLIMATE_PRESET: "Auto"}
    assert device_registry.async_get(device.id).config_subentry_id == (
        subentry.subentry_id
    )
    entity_entry = entity_registry.async_get(entity.entity_id)
    assert entity_entry.unique_id == f"{TEST_VIN_2_EV}_ODOMETER"
    assert entity_entry.config_subentry_id == subentry.subentry_id
    disabled_entry = entity_registry.async_get(disabled.entity_id)
    assert disabled_entry.unique_id == f"{TEST_VIN_2_EV}_RANGE"
    assert disabled_entry.config_subentry_id == subentry.subentry_id
    assert disabled_entry.disabled_by is er.RegistryEntryDisabler.USER
