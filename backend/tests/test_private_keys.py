import os
from pathlib import Path

import pytest

from drover.keys import private_bytes


def test_private_files_are_regular_bounded_and_not_links(tmp_path: Path) -> None:
    path = tmp_path / "key"
    path.write_bytes(os.urandom(32))
    path.chmod(0o600)
    assert len(private_bytes(path)) == 32
    with pytest.raises(ValueError):
        private_bytes(path, 31)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(OSError):
        private_bytes(link)
    path.chmod(0o640)
    with pytest.raises(PermissionError):
        private_bytes(path)
