import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DASHBOARD_PASSWORD", "test-password")
os.environ.setdefault("DASHBOARD_SECRET_KEY", "test-secret")


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Copy configs/ and tickets/ into a temp dir and point storage at it."""
    import storage

    shutil.copytree(os.path.join(ROOT, "configs"), tmp_path / "configs")
    shutil.copytree(os.path.join(ROOT, "tickets"), tmp_path / "tickets")
    monkeypatch.setattr(storage, "CONFIGS_DIR", str(tmp_path / "configs"))
    monkeypatch.setattr(storage, "TICKETS_DIR", str(tmp_path / "tickets"))
    return tmp_path
