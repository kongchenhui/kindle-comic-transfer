"""随包二进制（7-Zip、kindlemtp）的查找逻辑。"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from kindletool import tooling


@pytest.fixture
def clean_env(monkeypatch):
    for name in ("KINDLE_BIN_DIR", "KINDLE_7Z", "KINDLEMTP_HELPER"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _make_bin(directory, name: str) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"stub")
    if os.name != "nt":
        path.chmod(0o755)
    return str(path)


def test_dev_layout_finds_bundled_tools(tmp_path, clean_env):
    seven_name = "7z.exe" if os.name == "nt" else "7zz"
    helper_name = "kindlemtp.exe" if os.name == "nt" else "kindlemtp"
    seven = _make_bin(tmp_path / "bin", seven_name)
    helper = _make_bin(tmp_path / "bin", helper_name)

    clean_env.setattr(tooling, "__file__", str(tmp_path / "kindletool" / "tooling.py"))
    assert tooling.find_seven_zip() == seven
    assert tooling.find_mtp_helper() == helper


def test_env_overrides_win(tmp_path, clean_env):
    seven = _make_bin(tmp_path, "custom-7z")
    helper = _make_bin(tmp_path, "custom-helper")
    clean_env.setenv("KINDLE_7Z", seven)
    clean_env.setenv("KINDLEMTP_HELPER", helper)
    assert tooling.find_seven_zip() == seven
    assert tooling.find_mtp_helper() == helper


def test_bin_dir_is_searched_first(tmp_path, clean_env):
    seven_name = "7z.exe" if os.name == "nt" else "7zz"
    helper_name = "kindlemtp.exe" if os.name == "nt" else "kindlemtp"
    bin_dir = tmp_path / "override-bin"
    seven = _make_bin(bin_dir, seven_name)
    helper = _make_bin(bin_dir, helper_name)

    clean_env.setenv("KINDLE_BIN_DIR", str(bin_dir))
    clean_env.setattr(tooling, "__file__", str(tmp_path / "kindletool" / "tooling.py"))
    assert tooling.find_seven_zip() == seven
    assert tooling.find_mtp_helper() == helper


def test_windows_uses_exe_names(tmp_path, clean_env):
    """在 Windows 命名规则下会去找 7z.exe / kindlemtp.exe。"""
    seven = _make_bin(tmp_path / "bin", "7z.exe")
    helper = _make_bin(tmp_path / "bin", "kindlemtp.exe")

    clean_env.setattr(tooling, "os", SimpleNamespace(name="nt", environ=os.environ))
    clean_env.setattr(tooling, "__file__", str(tmp_path / "kindletool" / "tooling.py"))
    assert tooling.find_seven_zip() == seven
    assert tooling.find_mtp_helper() == helper
