"""Tests for the Subaru component config flow."""

from copy import deepcopy
from unittest import mock
from unittest.mock import PropertyMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from subarulink.exceptions import InvalidCredentials, InvalidPIN, SubaruException

from homeassistant import config_entries
from homeassistant.components.subaru import config_flow
from homeassistant.components.subaru.const import (
    CONF_CLIMATE_PRESET,
    CONF_UPDATE_ENABLED,
    DOMAIN,
    SUBENTRY_TYPE_VEHICLE,
    VEHICLE_HAS_EV,
    VEHICLE_HAS_REMOTE_START,
)
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_DEVICE_ID, CONF_PASSWORD, CONF_PIN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .api_responses import TEST_VIN_2_EV, TEST_VIN_3_G3, VEHICLE_DATA
from .conftest import (
    MOCK_API,
    MOCK_API_2FA_CONTACTS,
    MOCK_API_2FA_REQUEST,
    MOCK_API_2FA_VERIFY,
    MOCK_API_CONNECT,
    MOCK_API_DEVICE_REGISTERED,
    MOCK_API_GET_SUBSCRIPTION_STATUS,
    MOCK_API_GET_VEHICLES,
    MOCK_API_IS_PIN_REQUIRED,
    MOCK_API_TEST_PIN,
    MOCK_API_UPDATE_SAVED_PIN,
    MOCK_API_VIN_TO_NAME,
    TEST_CONFIG,
    TEST_CREDS,
    TEST_DEVICE_ID,
    TEST_PIN,
    TEST_USERNAME,
    add_vehicle_subentry,
    setup_subaru_config_entry,
)

ASYNC_SETUP_ENTRY = "homeassistant.components.subaru.async_setup_entry"
MOCK_API_LIST_CLIMATE_PRESETS = f"{MOCK_API}list_climate_preset_names"
MOCK_2FA_CONTACTS = {
    "phone": "123-123-1234",
    "userName": "email@addr.com",
}


async def test_user_form_repeat_identifier(hass: HomeAssistant, user_form) -> None:
    """Test we handle repeat identifiers."""
    entry = MockConfigEntry(
        domain=DOMAIN, title=TEST_USERNAME, data=TEST_CREDS, options=None
    )
    entry.add_to_hass(hass)

    with patch(
        MOCK_API_CONNECT,
        return_value=True,
    ) as mock_connect:
        result = await hass.config_entries.flow.async_configure(
            user_form["flow_id"],
            TEST_CREDS,
        )
    assert len(mock_connect.mock_calls) == 0
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_form_cannot_connect(hass: HomeAssistant, user_form) -> None:
    """Test we handle cannot connect error."""
    with patch(
        MOCK_API_CONNECT,
        side_effect=SubaruException(None),
    ) as mock_connect:
        result = await hass.config_entries.flow.async_configure(
            user_form["flow_id"],
            TEST_CREDS,
        )
    assert len(mock_connect.mock_calls) == 1
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_user_form_invalid_auth(hass: HomeAssistant, user_form) -> None:
    """Test we handle invalid auth, and that the flow can still be completed afterward."""
    with patch(
        MOCK_API_CONNECT,
        side_effect=InvalidCredentials("invalidAccount"),
    ) as mock_connect:
        result = await hass.config_entries.flow.async_configure(
            user_form["flow_id"],
            TEST_CREDS,
        )
    assert len(mock_connect.mock_calls) == 1
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    with (
        patch(MOCK_API_CONNECT, return_value=True),
        patch(MOCK_API_DEVICE_REGISTERED, new_callable=PropertyMock, return_value=True),
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=False),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            TEST_CREDS,
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_form_pin_not_required(
    hass: HomeAssistant, two_factor_verify_form
) -> None:
    """Test successful login when no PIN is required."""
    with (
        patch(
            MOCK_API_2FA_VERIFY,
            return_value=True,
        ) as mock_two_factor_verify,
        patch(
            MOCK_API_IS_PIN_REQUIRED,
            return_value=False,
        ) as mock_is_pin_required,
        patch(ASYNC_SETUP_ENTRY, return_value=None) as mock_setup_entry,
    ):
        result = await hass.config_entries.flow.async_configure(
            two_factor_verify_form["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert len(mock_two_factor_verify.mock_calls) == 1
    assert len(mock_is_pin_required.mock_calls) == 1
    assert len(mock_setup_entry.mock_calls) == 1

    expected = {
        "context": {"source": "user"},
        "title": TEST_USERNAME,
        "description": None,
        "description_placeholders": None,
        "flow_id": mock.ANY,
        "result": mock.ANY,
        "handler": DOMAIN,
        "type": "create_entry",
        "version": 1,
        "data": deepcopy(TEST_CONFIG),
        "options": {},
        "minor_version": 2,
        "subentries": (),
    }

    expected["data"][CONF_PIN] = None
    result["data"][CONF_DEVICE_ID] = TEST_DEVICE_ID
    assert result == expected


async def test_registered_pin_required(hass: HomeAssistant, user_form) -> None:
    """Test if the device is already registered and PIN required."""
    with (
        patch(MOCK_API_CONNECT, return_value=True),
        patch(
            MOCK_API_DEVICE_REGISTERED, new_callable=PropertyMock
        ) as mock_device_registered,
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=True),
    ):
        mock_device_registered.return_value = True
        result = await hass.config_entries.flow.async_configure(
            user_form["flow_id"], user_input=TEST_CREDS
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pin"

    with (
        patch(MOCK_API_TEST_PIN, return_value=True),
        patch(MOCK_API_UPDATE_SAVED_PIN, return_value=True),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PIN: TEST_PIN}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_registered_no_pin_required(hass: HomeAssistant, user_form) -> None:
    """Test if the device is already registered and PIN not required."""
    with (
        patch(MOCK_API_CONNECT, return_value=True),
        patch(
            MOCK_API_DEVICE_REGISTERED, new_callable=PropertyMock
        ) as mock_device_registered,
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=False),
        patch(MOCK_API_GET_VEHICLES, return_value=[TEST_VIN_2_EV, TEST_VIN_3_G3]),
        patch(MOCK_API_GET_SUBSCRIPTION_STATUS, side_effect=[True, False]),
        patch(MOCK_API_VIN_TO_NAME, return_value="test_vehicle_2"),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        mock_device_registered.return_value = True
        result = await hass.config_entries.flow.async_configure(
            user_form["flow_id"], user_input=TEST_CREDS
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["subentries"] == [
        {
            "data": {CONF_CLIMATE_PRESET: "Auto"},
            "subentry_type": SUBENTRY_TYPE_VEHICLE,
            "title": "test_vehicle_2",
            "unique_id": TEST_VIN_2_EV,
        }
    ]


async def test_two_factor_request_success(
    hass: HomeAssistant, two_factor_start_form
) -> None:
    """Test two factor contact method selection."""
    with (
        patch(
            MOCK_API_2FA_REQUEST,
            return_value=True,
        ) as mock_two_factor_request,
        patch(MOCK_API_2FA_CONTACTS, new_callable=PropertyMock) as mock_contacts,
    ):
        mock_contacts.return_value = MOCK_2FA_CONTACTS
        result = await hass.config_entries.flow.async_configure(
            two_factor_start_form["flow_id"],
            user_input={config_flow.CONF_CONTACT_METHOD: "email@addr.com"},
        )
    assert len(mock_two_factor_request.mock_calls) == 1
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "two_factor_validate"

    with (
        patch(MOCK_API_2FA_VERIFY, return_value=True),
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=False),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_two_factor_request_fail(
    hass: HomeAssistant, two_factor_start_form
) -> None:
    """Test two factor auth request failure."""
    with (
        patch(
            MOCK_API_2FA_REQUEST,
            return_value=False,
        ) as mock_two_factor_request,
        patch(MOCK_API_2FA_CONTACTS, new_callable=PropertyMock) as mock_contacts,
    ):
        mock_contacts.return_value = MOCK_2FA_CONTACTS
        result = await hass.config_entries.flow.async_configure(
            two_factor_start_form["flow_id"],
            user_input={config_flow.CONF_CONTACT_METHOD: "email@addr.com"},
        )
    assert len(mock_two_factor_request.mock_calls) == 1
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "two_factor_request_failed"


async def test_two_factor_verify_success(
    hass: HomeAssistant, two_factor_verify_form
) -> None:
    """Test two factor verification."""
    with (
        patch(
            MOCK_API_2FA_VERIFY,
            return_value=True,
        ) as mock_two_factor_verify,
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=True) as mock_is_in_required,
    ):
        result = await hass.config_entries.flow.async_configure(
            two_factor_verify_form["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert len(mock_two_factor_verify.mock_calls) == 1
    assert len(mock_is_in_required.mock_calls) == 1
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pin"

    with (
        patch(MOCK_API_TEST_PIN, return_value=True),
        patch(MOCK_API_UPDATE_SAVED_PIN, return_value=True),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PIN: TEST_PIN}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_two_factor_verify_bad_format(
    hass: HomeAssistant, two_factor_verify_form
) -> None:
    """Test two factor verification bad format, and that the flow can still be completed afterward."""
    with (
        patch(
            MOCK_API_2FA_VERIFY,
            return_value=False,
        ) as mock_two_factor_verify,
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=True) as mock_is_pin_required,
    ):
        result = await hass.config_entries.flow.async_configure(
            two_factor_verify_form["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "1234567"},
        )
    assert len(mock_two_factor_verify.mock_calls) == 0
    assert len(mock_is_pin_required.mock_calls) == 0
    assert result["errors"] == {"base": "bad_validation_code_format"}

    with (
        patch(MOCK_API_2FA_VERIFY, return_value=True),
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=False),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_two_factor_verify_fail(
    hass: HomeAssistant, two_factor_verify_form
) -> None:
    """Test two factor verification failure, and that the flow can still be completed afterward."""
    with (
        patch(
            MOCK_API_2FA_VERIFY,
            return_value=False,
        ) as mock_two_factor_verify,
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=True) as mock_is_pin_required,
    ):
        result = await hass.config_entries.flow.async_configure(
            two_factor_verify_form["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert len(mock_two_factor_verify.mock_calls) == 1
    assert len(mock_is_pin_required.mock_calls) == 0
    assert result["errors"] == {"base": "incorrect_validation_code"}

    with (
        patch(MOCK_API_2FA_VERIFY, return_value=True),
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=False),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_pin_form_bad_pin_format(hass: HomeAssistant, pin_form) -> None:
    """Test we handle invalid pin, and that the flow can still be completed afterward."""
    with (
        patch(
            MOCK_API_TEST_PIN,
        ) as mock_test_pin,
        patch(
            MOCK_API_UPDATE_SAVED_PIN,
            return_value=True,
        ) as mock_update_saved_pin,
    ):
        result = await hass.config_entries.flow.async_configure(
            pin_form["flow_id"], user_input={CONF_PIN: "abcd"}
        )
    assert len(mock_test_pin.mock_calls) == 0
    assert len(mock_update_saved_pin.mock_calls) == 1
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "bad_pin_format"}

    with (
        patch(MOCK_API_TEST_PIN, return_value=True),
        patch(MOCK_API_UPDATE_SAVED_PIN, return_value=True),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PIN: TEST_PIN}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_pin_form_success(hass: HomeAssistant, pin_form) -> None:
    """Test successful PIN entry."""
    with (
        patch(
            MOCK_API_TEST_PIN,
            return_value=True,
        ) as mock_test_pin,
        patch(
            MOCK_API_UPDATE_SAVED_PIN,
            return_value=True,
        ) as mock_update_saved_pin,
        patch(ASYNC_SETUP_ENTRY, return_value=None) as mock_setup_entry,
    ):
        result = await hass.config_entries.flow.async_configure(
            pin_form["flow_id"], user_input={CONF_PIN: TEST_PIN}
        )

    assert len(mock_test_pin.mock_calls) == 1
    assert len(mock_update_saved_pin.mock_calls) == 1
    assert len(mock_setup_entry.mock_calls) == 1
    expected = {
        "context": {"source": "user"},
        "title": TEST_USERNAME,
        "description": None,
        "description_placeholders": None,
        "flow_id": mock.ANY,
        "result": mock.ANY,
        "handler": DOMAIN,
        "type": "create_entry",
        "version": 1,
        "data": TEST_CONFIG,
        "options": {},
        "minor_version": 2,
        "subentries": (),
    }
    result["data"][CONF_DEVICE_ID] = TEST_DEVICE_ID
    assert result == expected


async def test_pin_form_incorrect_pin(hass: HomeAssistant, pin_form) -> None:
    """Test we handle invalid pin, and that the flow can still be completed afterward."""
    with (
        patch(
            MOCK_API_TEST_PIN,
            side_effect=InvalidPIN("invalidPin"),
        ) as mock_test_pin,
        patch(
            MOCK_API_UPDATE_SAVED_PIN,
            return_value=True,
        ) as mock_update_saved_pin,
    ):
        result = await hass.config_entries.flow.async_configure(
            pin_form["flow_id"], user_input={CONF_PIN: TEST_PIN}
        )
    assert len(mock_test_pin.mock_calls) == 1
    assert len(mock_update_saved_pin.mock_calls) == 1
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "incorrect_pin"}

    with (
        patch(MOCK_API_TEST_PIN, return_value=True),
        patch(MOCK_API_UPDATE_SAVED_PIN, return_value=True),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_PIN: TEST_PIN}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_option_flow(hass: HomeAssistant, options_form) -> None:
    """Test config flow options."""
    assert options_form["type"] is FlowResultType.FORM
    assert options_form["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        options_form["flow_id"],
        user_input={
            CONF_UPDATE_ENABLED: False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_UPDATE_ENABLED: False,
    }


@pytest.mark.parametrize(
    "connect_result",
    [
        pytest.param(True, id="vehicles"),
        pytest.param(False, id="no_vehicles"),
    ],
)
async def test_reauth(hass: HomeAssistant, connect_result: bool) -> None:
    """Test reauth updates the password and keeps the device registration."""
    entry = MockConfigEntry(domain=DOMAIN, title=TEST_USERNAME, data=TEST_CONFIG)
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    with (
        patch(MOCK_API_CONNECT, return_value=connect_result) as mock_connect,
        patch(MOCK_API_DEVICE_REGISTERED, new_callable=PropertyMock, return_value=True),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new_password"}
        )
        await hass.async_block_till_done()

    assert len(mock_connect.mock_calls) == 1
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == TEST_CONFIG | {CONF_PASSWORD: "new_password"}


async def test_reauth_two_factor(hass: HomeAssistant) -> None:
    """Test reauth goes through 2FA when the device is no longer registered."""
    entry = MockConfigEntry(domain=DOMAIN, title=TEST_USERNAME, data=TEST_CONFIG)
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)

    with (
        patch(MOCK_API_CONNECT, return_value=True),
        patch(
            MOCK_API_DEVICE_REGISTERED, new_callable=PropertyMock, return_value=False
        ),
        patch(
            MOCK_API_2FA_CONTACTS,
            new_callable=PropertyMock,
            return_value=MOCK_2FA_CONTACTS,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new_password"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "two_factor"

    with (
        patch(MOCK_API_2FA_REQUEST, return_value=True),
        patch(
            MOCK_API_2FA_CONTACTS,
            new_callable=PropertyMock,
            return_value=MOCK_2FA_CONTACTS,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={config_flow.CONF_CONTACT_METHOD: "email@addr.com"},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "two_factor_validate"

    with (
        patch(MOCK_API_2FA_VERIFY, return_value=True),
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=True) as mock_is_pin_required,
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
        await hass.async_block_till_done()

    # The stored PIN is kept, so the PIN step is skipped
    mock_is_pin_required.assert_not_called()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == TEST_CONFIG | {CONF_PASSWORD: "new_password"}


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        pytest.param(
            InvalidCredentials("invalidAccount"), "invalid_auth", id="invalid_auth"
        ),
        pytest.param(SubaruException(None), "cannot_connect", id="cannot_connect"),
    ],
)
async def test_reauth_errors(
    hass: HomeAssistant, side_effect: Exception, error: str
) -> None:
    """Test reauth handles errors and can recover."""
    entry = MockConfigEntry(domain=DOMAIN, title=TEST_USERNAME, data=TEST_CONFIG)
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)

    with patch(MOCK_API_CONNECT, side_effect=side_effect):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "wrong_password"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": error}

    with (
        patch(MOCK_API_CONNECT, return_value=True),
        patch(MOCK_API_DEVICE_REGISTERED, new_callable=PropertyMock, return_value=True),
        patch(ASYNC_SETUP_ENTRY, return_value=None),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new_password"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new_password"


async def test_vehicle_subentry_user_aborts(
    hass: HomeAssistant, ev_entry: MockConfigEntry
) -> None:
    """Test vehicles cannot be added by hand."""
    result = await hass.config_entries.subentries.async_init(
        (ev_entry.entry_id, SUBENTRY_TYPE_VEHICLE),
        context={"source": config_entries.SOURCE_USER},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "vehicles_added_automatically"


async def test_vehicle_subentry_reconfigure(
    hass: HomeAssistant, ev_entry: MockConfigEntry
) -> None:
    """Test changing the climate preset of a vehicle."""
    subentry_id = ev_entry.runtime_data.subentry_ids[TEST_VIN_2_EV]

    with patch(
        MOCK_API_LIST_CLIMATE_PRESETS, return_value=["Auto", "Full Heat"]
    ) as mock_list_presets:
        result = await ev_entry.start_subentry_reconfigure_flow(hass, subentry_id)
    mock_list_presets.assert_called_once_with(TEST_VIN_2_EV)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_CLIMATE_PRESET: "Full Heat"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert ev_entry.subentries[subentry_id].data == {CONF_CLIMATE_PRESET: "Full Heat"}


async def test_vehicle_subentry_remote_start_not_supported(
    hass: HomeAssistant, subaru_config_entry: MockConfigEntry
) -> None:
    """Test reconfigure aborts for a vehicle without remote start."""
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_data={
            **VEHICLE_DATA[TEST_VIN_2_EV],
            VEHICLE_HAS_REMOTE_START: False,
            VEHICLE_HAS_EV: False,
        },
    )

    result = await subaru_config_entry.start_subentry_reconfigure_flow(
        hass, subaru_config_entry.runtime_data.subentry_ids[TEST_VIN_2_EV]
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "remote_start_not_supported"


async def test_vehicle_subentry_reconfigure_vehicle_not_found(
    hass: HomeAssistant, subaru_config_entry: MockConfigEntry
) -> None:
    """Test reconfigure aborts when the vehicle left the account."""
    subentry = add_vehicle_subentry(hass, subaru_config_entry, "Auto")
    await setup_subaru_config_entry(
        hass,
        subaru_config_entry,
        vehicle_list=[TEST_VIN_3_G3],
        vehicle_data=VEHICLE_DATA[TEST_VIN_3_G3],
    )

    result = await subaru_config_entry.start_subentry_reconfigure_flow(
        hass, subentry.subentry_id
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "vehicle_not_found"


async def test_vehicle_subentry_cannot_connect(
    hass: HomeAssistant, ev_entry: MockConfigEntry
) -> None:
    """Test reconfigure aborts when the climate presets cannot be fetched."""
    with patch(MOCK_API_LIST_CLIMATE_PRESETS, side_effect=SubaruException("403")):
        result = await ev_entry.start_subentry_reconfigure_flow(
            hass, ev_entry.runtime_data.subentry_ids[TEST_VIN_2_EV]
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_vehicle_subentry_entry_not_loaded(
    hass: HomeAssistant, subaru_config_entry: MockConfigEntry
) -> None:
    """Test reconfigure aborts when the config entry is not loaded."""
    subentry = add_vehicle_subentry(hass, subaru_config_entry, "Auto")

    result = await subaru_config_entry.start_subentry_reconfigure_flow(
        hass, subentry.subentry_id
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "entry_not_loaded"


@pytest.fixture
async def user_form(hass: HomeAssistant) -> ConfigFlowResult:
    """Return initial form for Subaru config flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] is None
    return result


@pytest.fixture
async def two_factor_start_form(
    hass: HomeAssistant, user_form: ConfigFlowResult
) -> ConfigFlowResult:
    """Return two factor form for Subaru config flow."""
    with (
        patch(MOCK_API_CONNECT, return_value=True),
        patch(MOCK_API_2FA_CONTACTS, new_callable=PropertyMock) as mock_contacts,
    ):
        mock_contacts.return_value = MOCK_2FA_CONTACTS
        return await hass.config_entries.flow.async_configure(
            user_form["flow_id"], user_input=TEST_CREDS
        )


@pytest.fixture
async def two_factor_verify_form(
    hass: HomeAssistant, two_factor_start_form: ConfigFlowResult
) -> ConfigFlowResult:
    """Return two factor form for Subaru config flow."""
    with (
        patch(
            MOCK_API_2FA_REQUEST,
            return_value=True,
        ),
        patch(MOCK_API_2FA_CONTACTS, new_callable=PropertyMock) as mock_contacts,
    ):
        mock_contacts.return_value = MOCK_2FA_CONTACTS
        return await hass.config_entries.flow.async_configure(
            two_factor_start_form["flow_id"],
            user_input={config_flow.CONF_CONTACT_METHOD: "email@addr.com"},
        )


@pytest.fixture
async def pin_form(
    hass: HomeAssistant, two_factor_verify_form: ConfigFlowResult
) -> ConfigFlowResult:
    """Return PIN input form for Subaru config flow."""
    with (
        patch(
            MOCK_API_2FA_VERIFY,
            return_value=True,
        ),
        patch(MOCK_API_IS_PIN_REQUIRED, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            two_factor_verify_form["flow_id"],
            user_input={config_flow.CONF_VALIDATION_CODE: "123456"},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pin"
    return result


@pytest.fixture
async def options_form(hass: HomeAssistant) -> ConfigFlowResult:
    """Return options form for Subaru config flow."""
    entry = MockConfigEntry(domain=DOMAIN, data=TEST_CONFIG, options=None)
    entry.add_to_hass(hass)
    with patch(ASYNC_SETUP_ENTRY, return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
    return await hass.config_entries.options.async_init(entry.entry_id)
