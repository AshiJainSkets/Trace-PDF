# The start-up theme: dark on a first run, a saved choice is always kept, an existing user without a saved theme stays light.
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the V2 folder, for "import desktop"
QtCore = pytest.importorskip("PySide6.QtCore")


def settings_in(folder):
    return QtCore.QSettings(str(folder / "trace.ini"), QtCore.QSettings.IniFormat)


def test_first_run_is_dark_and_saved(tmp_path):
    from desktop.widgets import initial_theme
    settings = settings_in(tmp_path)
    assert initial_theme(settings) == "dark"
    assert settings_in(tmp_path).value("theme") == "dark"     # saved, so an update never changes it


@pytest.mark.parametrize("saved", ["light", "dark"])
def test_saved_choice_is_kept(tmp_path, saved):
    from desktop.widgets import initial_theme
    settings = settings_in(tmp_path)
    settings.setValue("theme", saved)
    settings.setValue("last_dir", "C:/drawings")
    settings.sync()
    assert initial_theme(settings_in(tmp_path)) == saved


def test_existing_user_without_theme_stays_light(tmp_path):
    from desktop.widgets import initial_theme
    settings = settings_in(tmp_path)
    settings.setValue("last_dir", "C:/drawings")              # used the app before themes were saved: it was light
    settings.sync()
    assert initial_theme(settings_in(tmp_path)) == "light"
    assert settings_in(tmp_path).value("theme") == "light"


def test_unknown_value_falls_back(tmp_path):
    from desktop.widgets import initial_theme
    settings = settings_in(tmp_path)
    settings.setValue("theme", "purple")
    settings.sync()
    assert initial_theme(settings_in(tmp_path)) == "light"   # other settings exist (the bad value itself), so no forced dark
