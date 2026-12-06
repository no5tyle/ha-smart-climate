"""Recorder tests: the recorder must start before hass, so it's requested first here."""

import pytest

from tests_ha.conftest import forecast_high, services  # noqa: F401 - fixtures


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Start the recorder, then load integrations from custom_components."""
    return
