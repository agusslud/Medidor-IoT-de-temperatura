import pytest

from app.main import app, require_device_key
from app.settings import settings


@pytest.fixture(autouse=True)
def database_path(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(settings, "database_path", str(path))
    return path


@pytest.fixture(autouse=True)
def skip_device_key(monkeypatch):
    # test_device_key.py removes this override to exercise the real check.
    monkeypatch.setitem(app.dependency_overrides, require_device_key, lambda: None)
