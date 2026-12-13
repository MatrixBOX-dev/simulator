import argparse
from pathlib import Path

import pytest

from matrixbox_simulator.device import run_app


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)

    return path


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "sandbox"
    monkeypatch.setattr(run_app, "SANDBOX_ROOT", root)

    return root


@pytest.fixture
def system(tmp_path: Path) -> Path:
    root = tmp_path / "matrixbox"
    write(root / "main.py")
    write(root / "lib" / "load_settings.py", 'APPS_DIR = "/apps"\n')

    return root


@pytest.fixture
def apps(tmp_path: Path) -> Path:
    root = tmp_path / "matrixbox-apps"
    write(root / "README.md")
    write(root / "time" / "__init__.py")
    write(root / "time" / "code.py", "print('time')\n")
    write(root / "weather" / "__init__.py")
    write(root / "notes" / "draft.md")

    return root


@pytest.fixture
def fonts(tmp_path: Path) -> Path:
    root = tmp_path / "matrixbox-fonts"
    write(root / "font_bold.py", "font_bold = 1\n")
    write(root / "README.md")

    return root


@pytest.mark.usefixtures("sandbox")
def test_linked_apps_and_fonts_are_copied_in_on_boot(
    system: Path, apps: Path, fonts: Path
) -> None:
    staged = run_app._stage_checkout(
        system,
        linked_apps=run_app.linked_apps_for(apps, system),
        linked_fonts=fonts,
    )

    assert sorted(path.name for path in (staged / "apps").iterdir()) == [
        "time",
        "weather",
    ]
    assert (staged / "apps" / "time" / "code.py").read_text() == "print('time')\n"
    assert sorted(path.name for path in (staged / "fonts").iterdir()) == [
        "font_bold.py"
    ]


@pytest.mark.usefixtures("sandbox")
def test_installed_apps_and_fonts_survive_a_restage(system: Path) -> None:
    staged = run_app._stage_checkout(system)
    installed_app = write(staged / "apps" / "news" / "code.py")
    installed_font = write(staged / "fonts" / "font_tall.py")

    run_app._stage_checkout(system)

    assert installed_app.exists()
    assert installed_font.exists()


@pytest.mark.usefixtures("sandbox")
def test_linked_app_edits_reach_the_sandbox_and_settings_stay(
    system: Path, apps: Path
) -> None:
    write(apps / "time" / "old.py")
    staged = run_app._stage_checkout(
        system, linked_apps=run_app.linked_apps_for(apps, system)
    )
    settings = write(staged / "apps" / "time" / "settings.txt", "{}")
    (apps / "time" / "old.py").unlink()
    write(apps / "time" / "code.py", "print('new')\n")

    run_app._stage_checkout(system, linked_apps=run_app.linked_apps_for(apps, system))

    assert not (staged / "apps" / "time" / "old.py").exists()
    assert (staged / "apps" / "time" / "code.py").read_text() == "print('new')\n"
    assert settings.exists()


@pytest.mark.usefixtures("sandbox")
def test_removed_system_files_are_still_swept(system: Path) -> None:
    removed = write(system / "lib" / "gone.py")
    staged = run_app._stage_checkout(system)
    removed.unlink()

    run_app._stage_checkout(system)

    assert not (staged / "lib" / "gone.py").exists()


def test_launched_app_outside_the_system_wins_over_a_linked_one(
    tmp_path: Path, system: Path, apps: Path
) -> None:
    scratch = tmp_path / "scratch" / "time"
    write(scratch / "__init__.py")

    linked = run_app.linked_apps_for(apps, system, scratch)

    assert linked == [apps / "weather", scratch]


def test_launched_app_shipped_by_the_system_is_not_linked(system: Path) -> None:
    app_dir = system / "apps" / "clock"

    assert run_app.linked_apps_for(None, system, app_dir) == []


def target(system: Path, **options: object) -> argparse.Namespace:
    values: dict[str, object] = {"app": None, "apps": None, "fonts": None}
    values.update(options)

    return argparse.Namespace(system=str(system), **values)


@pytest.fixture
def no_linked_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(run_app.APPS_ENV, raising=False)
    monkeypatch.delenv(run_app.FONTS_ENV, raising=False)


@pytest.mark.usefixtures("no_linked_env")
def test_system_without_an_app_boots_the_home_menu(system: Path) -> None:
    assert run_app.resolve_target(target(system)) == (system, None)


@pytest.mark.usefixtures("no_linked_env")
def test_app_name_is_looked_up_in_the_linked_apps_first(
    system: Path, apps: Path
) -> None:
    write(system / "apps" / "time" / "__init__.py")

    _system, app_dir = run_app.resolve_target(
        target(system, app="time", apps=str(apps))
    )

    assert app_dir == apps / "time"


@pytest.mark.usefixtures("no_linked_env")
def test_app_name_falls_back_to_the_systems_own_apps(system: Path) -> None:
    write(system / "apps" / "clock" / "__init__.py")

    _system, app_dir = run_app.resolve_target(target(system, app="clock"))

    assert app_dir == system / "apps" / "clock"


@pytest.mark.usefixtures("no_linked_env")
def test_app_path_is_used_as_given(system: Path, apps: Path) -> None:
    _system, app_dir = run_app.resolve_target(target(system, app=str(apps / "time")))

    assert app_dir == apps / "time"


def test_linked_checkouts_default_to_the_environment(
    monkeypatch: pytest.MonkeyPatch, system: Path, apps: Path, fonts: Path
) -> None:
    monkeypatch.setenv(run_app.APPS_ENV, str(apps))
    monkeypatch.setenv(run_app.FONTS_ENV, str(fonts))
    args = target(system)

    run_app.resolve_target(args)

    assert (args.apps, args.fonts) == (apps, fonts)


def test_linked_checkout_option_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, system: Path, apps: Path
) -> None:
    monkeypatch.setenv(run_app.APPS_ENV, str(tmp_path / "nowhere"))
    args = target(system, apps=str(apps))

    run_app.resolve_target(args)

    assert args.apps == apps


@pytest.mark.usefixtures("no_linked_env")
def test_missing_linked_checkout_names_where_it_came_from(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, system: Path
) -> None:
    monkeypatch.setenv(run_app.APPS_ENV, str(tmp_path / "nowhere"))

    with pytest.raises(SystemExit, match=run_app.APPS_ENV):
        run_app.resolve_target(target(system))


@pytest.mark.usefixtures("no_linked_env")
def test_an_app_folder_is_not_a_system(apps: Path) -> None:
    with pytest.raises(SystemExit, match="--app"):
        run_app.resolve_target(target(apps / "time"))


@pytest.mark.usefixtures("no_linked_env")
def test_unknown_app_name_is_an_error(system: Path, apps: Path) -> None:
    with pytest.raises(SystemExit, match="no such app"):
        run_app.resolve_target(target(system, app="nope", apps=str(apps)))
