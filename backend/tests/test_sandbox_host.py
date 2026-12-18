import base64
import os
from pathlib import Path
from uuid import uuid4

import pytest

from drover.egress import EgressTokens
from drover.sandboxes.host import proxy_config


def test_egress_is_opt_in_and_requires_private_signing_keys(tmp_path: Path) -> None:
    assert proxy_config({}) is None
    config = {"DROVER_EGRESS_PORT": "8081"}
    with pytest.raises(KeyError):
        proxy_config(config)
    path = tmp_path / "keys"
    path.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    config["DROVER_EGRESS_KEYS_FILE"] = str(path)
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        proxy_config(config)
    path.chmod(0o600)
    loaded = proxy_config(config)
    assert loaded
    settings, keys = loaded
    assert settings.port == 8081
    box = uuid4()
    assert EgressTokens(keys).verify(box, EgressTokens(keys).issue(box))
    config.update(DROVER_ENGINE_GATE_URL="http://gate", DROVER_EGRESS_CERTIFICATE="tls.pem")
    with pytest.raises(ValueError):
        proxy_config(config)
