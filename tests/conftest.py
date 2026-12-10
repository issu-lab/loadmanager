import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(hass):
    import custom_components
    from homeassistant import loader

    our = str(ROOT / "custom_components")
    if our not in list(custom_components.__path__):
        custom_components.__path__.append(our)
    hass.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
    yield
