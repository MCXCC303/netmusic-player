"""Pytest fixtures for the NetMusic-Player backend/API suite.

All runtime state lives under the workspace .test-tmp directory; every test
gets its own config/data dir via NETMUSIC_PLAYER_CONFIG_DIR and a sandbox HOME.
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = TESTS_DIR.parent
for path in (str(TESTS_DIR), str(WORKSPACE_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import support  # noqa: E402
from support import (  # noqa: E402
    ADMIN_PASSWORD,
    TMP_BASE,
    AudioGarage,
    running_app,
    setup_admin,
)


@pytest.fixture(scope="session")
def audio_sources():
    from tools.audio_fixtures import ensure_audio_fixtures

    dest = support.WORKSPACE / "tests" / "fixtures" / "generated"
    dest.mkdir(parents=True, exist_ok=True)
    return ensure_audio_fixtures(dest)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, test_root, audio_sources):
    home = test_root / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("NETMUSIC_PLAYER_CONFIG_DIR", raising=False)
    monkeypatch.delenv("NETMUSIC_PLAYER_SECURE_COOKIES", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)


@pytest.fixture
def test_root(request) -> Path:
    TMP_BASE.mkdir(parents=True, exist_ok=True)
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.nodeid)[-80:].strip("_")
    root = Path(tempfile.mkdtemp(prefix=label + "-", dir=TMP_BASE))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def config_dir(test_root, monkeypatch) -> Path:
    path = test_root / "config"
    monkeypatch.setenv("NETMUSIC_PLAYER_CONFIG_DIR", str(path))
    return path


@pytest.fixture
def audio(audio_sources, test_root) -> AudioGarage:
    return AudioGarage(audio_sources, test_root / "audio")


@pytest.fixture
def client(config_dir):
    with running_app(config_dir) as (test_client, _app):
        yield test_client


@pytest.fixture
def auth_client(client):
    setup_admin(client, ADMIN_PASSWORD)
    return client


@pytest.fixture
def run_app():
    return running_app
