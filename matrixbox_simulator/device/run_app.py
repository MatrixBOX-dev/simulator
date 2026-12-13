"""Runs a real matrixbox app, unmodified, under a CircuitPython hardware
shim, streaming its display output to any connected renderer over a local
WebSocket.

Usage:

    matrixbox app ~/git/matrixbox --app departures

Then, in another terminal:

    matrixbox simulator --connect ws://127.0.0.1:9191
"""

import argparse
import ast
import binascii
import builtins
import collections
import contextlib
import gc
import importlib.machinery
import json
import os
import select
import shutil
import signal
import sys
import threading
import traceback
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn, TextIO

from matrixbox_simulator.device import button_input, frame_bridge, local_repo
from matrixbox_simulator.sizes import (
    ROTATION_OVERRIDES,
    SIZE_CYCLE,
    SIZE_PRESETS,
    panel_count_for,
    size_name_for,
)

try:
    import termios
    import tty
except ImportError:
    # POSIX-only; the button simulation just won't work without them.
    termios = None  # ty: ignore[invalid-assignment]
    tty = None

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STUB_DIR = Path(__file__).resolve().parent / "cpstubs"  # bundled, read-only


def _default_sandbox_root() -> Path:
    if xdg_cache := os.environ.get("XDG_CACHE_HOME"):
        cache_root = Path(xdg_cache)
    elif sys.platform == "darwin":
        cache_root = Path.home() / "Library" / "Caches"
    elif sys.platform == "win32" and (local_app_data := os.environ.get("LOCALAPPDATA")):
        cache_root = Path(local_app_data)
    else:
        cache_root = Path.home() / ".cache"

    return cache_root / "matrixbox-simulator" / "sandbox_fs"


SANDBOX_ROOT = _default_sandbox_root()

# The matrixbox device profile this sim pretends to be. Only the board
# name has to match matrixbox's own board-detection logic; the pins it
# resolves to are never touched by real hardware here.
SIM_MACHINE = "Waveshare ESP32-S3-Zero with ESP32S3"


def _patch_stdlib() -> None:
    # CircuitPython-only gc extensions matrixbox's own tick-load tracking
    # relies on.
    gc.mem_free = lambda: 200_000  # ty: ignore[unresolved-attribute]
    gc.mem_alloc = lambda: 50_000  # ty: ignore[unresolved-attribute]

    uname_result = collections.namedtuple(
        "uname_result", "sysname nodename release version machine"
    )
    os.uname = lambda: uname_result(  # ty: ignore[invalid-assignment]
        "circuitpython-sim", "matrixbox-simulator", "10.1.4", "sim", SIM_MACHINE
    )

    # CircuitPython/MicroPython-only; matrixbox's own request handler uses
    # it as a last line of defense around each request.
    def print_exception(exc: BaseException, file: TextIO = sys.stderr) -> None:
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=file)

    sys.print_exception = print_exception  # ty: ignore[unresolved-attribute]

    # CircuitPython's binascii functions accept a bare str (implicitly
    # UTF-8-encoding it) where CPython's require real bytes-like input.
    # Patch the functions, not bytes/bytearray themselves — those are
    # fundamental types checked via isinstance() throughout the
    # interpreter and stdlib, and patching them breaks pathlib internals.
    def _lenient(fn: Callable[..., object]) -> Callable[..., object]:
        def wrapper(data: bytes | str, *args: object, **kwargs: object) -> object:
            if isinstance(data, str):
                data = data.encode("utf-8")

            return fn(data, *args, **kwargs)

        return wrapper

    binascii.hexlify = _lenient(binascii.hexlify)  # ty: ignore[invalid-assignment]
    binascii.unhexlify = _lenient(binascii.unhexlify)  # ty: ignore[invalid-assignment]
    binascii.a2b_base64 = _lenient(binascii.a2b_base64)  # ty: ignore[invalid-assignment]
    binascii.b2a_base64 = _lenient(binascii.b2a_base64)  # ty: ignore[invalid-assignment]


def _install_path_sandbox(root: Path) -> None:
    # App code reads/writes absolute paths (e.g. "/settings.txt",
    # os.listdir("/")) assuming they're the device's flash root. Redirect
    # any absolute path under `root` instead, so app code can't touch the
    # real machine's filesystem. `root` is the staged checkout, whose own
    # directory listing must see all its apps together.
    root.mkdir(parents=True, exist_ok=True)
    root_str = str(root)
    real_open = builtins.open
    real_rename = os.rename
    real_listdir = os.listdir
    real_remove = os.remove
    real_chdir = os.chdir
    real_stat = os.stat
    real_mkdir = os.mkdir
    real_rmdir = os.rmdir

    def resolve(path: Any) -> Any:
        # Idempotent: a path already inside root (e.g. a real filesystem
        # path our own code builds, not the simulated app's) is left
        # alone instead of getting root prepended a second time.
        if (
            isinstance(path, str)
            and path.startswith("/")
            and not path.startswith(root_str)
        ):
            return str(root / path.lstrip("/"))

        return path

    def sandboxed_open(path: Any, *args: Any, **kwargs: Any) -> object:
        return real_open(resolve(path), *args, **kwargs)

    def sandboxed_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        return real_rename(resolve(src), resolve(dst), *args, **kwargs)

    def sandboxed_listdir(path: Any = ".") -> list[str]:
        return real_listdir(resolve(path))

    def sandboxed_remove(path: Any, *args: Any, **kwargs: Any) -> None:
        return real_remove(resolve(path), *args, **kwargs)

    def sandboxed_chdir(path: Any) -> None:
        return real_chdir(resolve(path))

    def sandboxed_stat(path: Any, *args: Any, **kwargs: Any) -> object:
        return real_stat(resolve(path), *args, **kwargs)

    def sandboxed_mkdir(path: Any, *args: Any, **kwargs: Any) -> None:
        return real_mkdir(resolve(path), *args, **kwargs)

    def sandboxed_rmdir(path: Any, *args: Any, **kwargs: Any) -> None:
        return real_rmdir(resolve(path), *args, **kwargs)

    builtins.open = sandboxed_open  # ty: ignore[invalid-assignment]
    os.rename = sandboxed_rename  # ty: ignore[invalid-assignment]
    os.listdir = sandboxed_listdir  # ty: ignore[invalid-assignment]
    os.remove = sandboxed_remove  # ty: ignore[invalid-assignment]
    os.chdir = sandboxed_chdir  # ty: ignore[invalid-assignment]
    os.stat = sandboxed_stat  # ty: ignore[invalid-assignment]
    os.mkdir = sandboxed_mkdir  # ty: ignore[invalid-assignment]
    os.rmdir = sandboxed_rmdir  # ty: ignore[invalid-assignment]


class _BytesLiteralWrapper(ast.NodeTransformer):
    """Rewrites every bytes literal (b"...") into a call wrapping it in a
    bytes subclass that tolerates being concatenated with a str, since
    plain bytes can't be patched to allow that."""

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        if isinstance(node.value, bytes):
            call = ast.Call(
                func=ast.Attribute(
                    value=ast.Name(
                        id="__matrixbox_simulator_lenient_bytes__", ctx=ast.Load()
                    ),
                    attr="wrap",
                    ctx=ast.Load(),
                ),
                args=[node],
                keywords=[],
            )
            return ast.copy_location(call, node)

        return node


def _compile_with_lenient_bytes(source: str, path: str) -> types.CodeType:
    tree = ast.parse(source, filename=path)
    tree = _BytesLiteralWrapper().visit(tree)

    import_stmt = ast.Import(
        names=[
            ast.alias(
                name="matrixbox_simulator.device.lenient_bytes",
                asname="__matrixbox_simulator_lenient_bytes__",
            )
        ]
    )
    import_stmt.lineno = 1
    import_stmt.col_offset = 0
    tree.body.insert(0, import_stmt)
    ast.fix_missing_locations(tree)

    return compile(tree, path, "exec")


def _exec_as_main(source: str, path: Path) -> None:
    # Some app code does `from __main__ import *`, which resolves via
    # sys.modules["__main__"], a real module object, not whatever dict
    # exec() happens to use as globals. Swap in a real module for the
    # duration of the run so that pattern actually sees what this exec()
    # populates, matching how CircuitPython's own __main__ works.
    module = types.ModuleType("__main__")
    module.__file__ = str(path)
    previous = sys.modules.get("__main__")
    sys.modules["__main__"] = module

    try:
        exec(_compile_with_lenient_bytes(source, str(path)), module.__dict__)
    finally:
        if previous is not None:
            sys.modules["__main__"] = previous


class _LenientBytesLoader(importlib.machinery.SourceFileLoader):
    # Narrower than the real signature (which also accepts a readable
    # buffer or a pre-parsed ast module/expression) on purpose: this hook
    # only ever sees actual file contents, decoded, never a pre-parsed AST.
    # `fullname` is passed positionally by get_code() since Python 3.15;
    # it is optional so older interpreters, which omit it, still work.
    def source_to_code(  # ty: ignore[invalid-method-override]
        self,
        data: bytes | bytearray | str,
        path: str,
        fullname: str | None = None,
        *,
        _optimize: int = -1,
    ) -> types.CodeType:
        source = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data

        return _compile_with_lenient_bytes(source, path)


def _install_lenient_bytes_import_hook(root: Path) -> None:
    # Every .py file imported (not just exec'd) from within the staged
    # checkout goes through the same bytes-literal rewrite, since app files
    # reach the broken concat via a normal `import`, not the top-level exec
    # _exec_as_main handles. Scoped to `root` only: everything else (this
    # sim's own code, stdlib, and so on) imports completely normally.
    root_str = str(root)

    def hook(path: str) -> importlib.machinery.FileFinder:
        if path != root_str and not path.startswith(root_str + os.sep):
            raise ImportError("outside the sim's checkout sandbox")

        return importlib.machinery.FileFinder(
            path, (_LenientBytesLoader, importlib.machinery.SOURCE_SUFFIXES)
        )

    sys.path_hooks.insert(0, hook)
    sys.path_importer_cache.clear()


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}

    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _resolve_app_dir(app_arg: str, search_roots: list[Path]) -> Path:
    # A path is used as given; a bare name is looked up in each search
    # root in turn: the linked apps checkout, then the system's own apps/
    # (systems before the apps moved to their own repository).
    given = Path(app_arg).expanduser()
    if given.is_dir():
        return given.resolve()

    for search_root in search_roots:
        by_name = search_root / app_arg
        if by_name.is_dir():
            return by_name

    tried = ", ".join(str(search_root) for search_root in search_roots)
    raise SystemExit(
        f"--app: no such app: {app_arg!r} "
        f"(tried it as a path, and as a name under {tried})"
    )


def linked_apps_for(
    apps_root: Path | None, framework_root: Path, app_dir: Path | None = None
) -> list[Path]:
    """The app folders to copy into the sandbox's apps/ on boot: every app
    in the linked apps checkout, plus the launched app when the system
    checkout doesn't ship it, which wins over a linked one of its name."""
    linked = linked_app_dirs(apps_root) if apps_root is not None else []
    if app_dir is None or app_dir.parent == framework_root / "apps":
        return linked

    return [path for path in linked if path.name != app_dir.name] + [app_dir]


APPS_ENV = "MATRIXBOX_APPS"
FONTS_ENV = "MATRIXBOX_FONTS"


def linked_checkout(value: str | None, option: str, env_name: str) -> Path | None:
    """The checkout an option names, or its environment variable when the
    option is left out, so a fixed setup can live in a shell profile."""
    source = option
    if value is None:
        value = os.environ.get(env_name) or None
        source = env_name

    if value is None:
        return None

    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        raise SystemExit(f"{source}: no such directory: {path}")

    return path


def resolve_target(args: argparse.Namespace) -> tuple[Path, Path | None]:
    """The system checkout to boot and the app to start in it, if any, from
    the positional SYSTEM and --app. Resolves --apps and --fonts too."""
    args.apps = linked_checkout(args.apps, "--apps", APPS_ENV)
    args.fonts = linked_checkout(args.fonts, "--fonts", FONTS_ENV)

    system = Path(args.system).expanduser().resolve()
    if not _is_os_root(system):
        hint = f" (to start this app: SYSTEM --app {system})" if system.is_dir() else ""
        raise SystemExit(
            f"not a matrixbox system checkout, it has no main.py: {system}{hint}"
        )

    if args.app is None:
        return system, None

    search_roots = [root for root in (args.apps, system / "apps") if root is not None]

    return system, _resolve_app_dir(args.app, search_roots)


def _is_os_root(path: Path) -> bool:
    # Any checkout with its own main.py can be booted as a whole system
    # instead of one specific app: its home menu, installed-apps list, and
    # in-process app switching all become reachable, not just autostarted
    # straight into one app.
    return (path / "main.py").exists()


_SOURCE_FILE_SUFFIXES = {".py", ".mpy", ".html"}


def _is_version_file(path: Path) -> bool:
    # "v1.020", "v0.4": the marker a release renames. The old one has to
    # go like a renamed code file, or the staged system (and each app)
    # shows two versions and reports whichever it lists first.
    name = path.name
    return len(name) > 1 and name[0] == "v" and name[1].isdigit()


def _is_installed_content(src: Path, relative: Path) -> bool:
    # Apps and shared fonts on the device come from the store or a linked
    # checkout, not the system checkout. Only what src ships itself in
    # apps/ and fonts/ is src's to sweep; the rest survives like settings.
    parts = relative.parts
    if parts[0] == "fonts":
        return not (src / "fonts").is_dir()

    if parts[0] == "apps" and len(parts) > 2:
        return not (src / "apps" / parts[1] / "__init__.py").is_file()

    return False


def _sync_tree(src: Path, dst: Path, *, keep_installed: bool = False) -> None:
    # dirs_exist_ok merges instead of wiping: files present in src are
    # refreshed (so source edits still show up), but anything that only
    # exists in dst, like a settings.txt an app wrote at runtime, is left
    # alone. Matches real hardware, where reflashing code doesn't erase
    # flash-resident settings.
    #
    # That merge is one-directional, though: a file you delete or rename
    # in src has no way to take its old copy in dst down with it, so it
    # would otherwise sit there forever, stale, still importable by
    # anything that references its old name. Only code files are swept up
    # here, not "anything dst has that src doesn't" generally, since the
    # whole reason settings.txt survives a sync at all is that exact
    # asymmetry — sweeping broadly would delete it right back out again.
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", ".git"),
        dirs_exist_ok=True,
    )

    # Kernels before system 1.020 flatten apps/<name> to a top-level
    # sibling on every boot, but src's own apps/ layout never changes to
    # match (1.020 and later keep them in apps/, see
    # _unflatten_apps). From
    # the second boot on, dst has a flattened copy the copytree above
    # can't see at all, and the generic prune pass below would otherwise
    # find no source counterpart for its files and delete the whole thing
    # outright. Re-sync each already-flattened app directly against its
    # real source first, and have the generic pass skip what this
    # already covered.
    already_synced = set()
    apps_dir = src / "apps"
    if apps_dir.is_dir():
        for app_src in apps_dir.iterdir():
            flattened_dst = dst / app_src.name
            if app_src.is_dir() and flattened_dst.is_dir():
                _sync_tree(app_src, flattened_dst)
                already_synced.add(flattened_dst)

    for path in dst.rglob("*"):
        if path.is_dir() or not (
            path.suffix in _SOURCE_FILE_SUFFIXES or _is_version_file(path)
        ):
            continue

        if any(parent in already_synced for parent in path.parents):
            continue

        relative = path.relative_to(dst)
        if keep_installed and _is_installed_content(src, relative):
            continue

        if not (src / relative).exists():
            path.unlink()


def _kernel_keeps_apps_folder(framework_root: Path) -> bool:
    # System 1.020 and later keep apps in /apps (and move apps found in
    # the top folder there on boot); earlier kernels flatten them.
    try:
        return "APPS_DIR" in (framework_root / "lib" / "load_settings.py").read_text()
    except OSError:
        return False


def _unflatten_apps(framework_root: Path, dst: Path) -> None:
    # A sandbox staged by an older kernel has its apps flattened to the
    # top folder, with whatever settings they saved there. Move each one
    # back under apps/ before syncing, so those settings carry over.
    #
    # This has to happen here, not be left to the kernel: 1.020 treats an
    # app folder in the top folder as a newer copy put there by hand and
    # moves its files over the one in apps/, which would put this stale
    # flattened code over the fresh code the sync is about to stage. So
    # when apps/<name> exists too, only what it lacks (saved settings) is
    # taken from the flattened copy, and the rest of that copy is dropped.
    apps_src = framework_root / "apps"
    if not apps_src.is_dir():
        return

    for app_src in apps_src.iterdir():
        flattened = dst / app_src.name
        target = dst / "apps" / app_src.name
        if not (app_src.is_dir() and flattened.is_dir()):
            continue

        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            flattened.rename(target)
            continue

        for path in sorted(flattened.rglob("*")):
            kept = target / path.relative_to(flattened)
            if path.is_file() and not kept.exists():
                kept.parent.mkdir(parents=True, exist_ok=True)
                path.rename(kept)

        shutil.rmtree(flattened)


def linked_app_dirs(apps_root: Path) -> list[Path]:
    """Every app in an apps checkout (matrixbox-apps): each top folder
    with an `__init__.py`, the same test the kernel uses."""
    return sorted(
        path
        for path in apps_root.iterdir()
        if path.is_dir() and (path / "__init__.py").is_file()
    )


def _stage_linked_apps(app_dirs: list[Path], staged_root: Path) -> None:
    for app_src in app_dirs:
        _sync_tree(app_src, staged_root / "apps" / app_src.name)


def _stage_linked_fonts(fonts_root: Path, staged_root: Path) -> None:
    # Only the font modules: the checkout's README and licenses are not
    # something the installer ever puts in /fonts.
    fonts_dst = staged_root / "fonts"
    fonts_dst.mkdir(parents=True, exist_ok=True)
    for font in sorted(fonts_root.glob("*.py")):
        shutil.copy2(font, fonts_dst / font.name)


def _stage_checkout(
    framework_root: Path,
    *,
    reset: bool = False,
    linked_apps: list[Path] | None = None,
    linked_fonts: Path | None = None,
) -> Path:
    # The whole checkout, not just one app: booting expects apps reachable
    # relative to itself, flattened as siblings once the kernel picks one
    # to run, mirroring real firmware.
    #
    # Apps and fonts from linked checkouts are copied in on every boot, as
    # if installed from the store, so they're there without downloading.
    dst = SANDBOX_ROOT / "system" / framework_root.name
    if reset and dst.exists():
        shutil.rmtree(dst)

    if dst.exists() and _kernel_keeps_apps_folder(framework_root):
        _unflatten_apps(framework_root, dst)

    _sync_tree(framework_root, dst, keep_installed=True)
    _stage_linked_apps(linked_apps or [], dst)
    if linked_fonts is not None:
        _stage_linked_fonts(linked_fonts, dst)

    return dst


def _seed_settings(
    staged_root: Path,
    width: int,
    height: int,
    *,
    app_name: str | None = None,
    overwrite: bool = False,
    rotation: int | None = None,
) -> None:
    # Merge, don't overwrite: the app may have saved other keys here
    # (ssid, brightness, ...) on a previous run, and those carry over the
    # same way they would on real hardware.
    #
    # app_name is only set when launched with a single app to autostart,
    # or when an internal restart is resuming whatever was running.
    # Otherwise autostart is cleared: a fresh root boot always lands on
    # the home menu, regardless of whatever an earlier single-app launch
    # (or a previous root boot's own in-UI app pick) left saved here —
    # unlike real firmware, where
    # autostart is a sticky user preference, this is a dev sandbox and a
    # stale autostart from a different, unrelated launch shouldn't leak
    # into the next one.
    #
    # width/height are defaults, applied only when missing, unless the
    # caller explicitly picked a size this time (overwrite=True) — a human
    # picking a size right now means *this*, not whatever an earlier run
    # left in this sandbox.
    #
    # tiles is always 1, matching real firmware, which never tracks
    # multiple physical boards as a distinct setting. See sizes.py for
    # the sim-only panel count this displaces.
    settings_path = staged_root / "settings.txt"
    settings = _read_json(settings_path)
    settings["autostart"] = app_name if app_name is not None else 0

    if overwrite:
        settings["width"] = width
        settings["height"] = height
        if rotation is not None:
            settings["rotation"] = rotation
    else:
        settings.setdefault("width", width)
        settings.setdefault("height", height)

    settings.setdefault("tiles", 1)
    settings_path.write_text(json.dumps(settings))


def _install_chdir_path_tracking() -> None:
    # The kernel chdirs into whichever app it's launching, then does a
    # bare `import code` / `import __init__`. Real CircuitPython resolves
    # those against the current directory implicitly; desktop Python's
    # import system doesn't, so keep sys.path[0] in sync with cwd
    # ourselves on every chdir (it happens more than once: into an app,
    # then back to "/" on exit).
    real_chdir = os.chdir
    tracked_entry: str | None = None

    def tracked_chdir(path: Any) -> None:
        nonlocal tracked_entry
        real_chdir(path)
        if tracked_entry is not None:
            try:
                sys.path.remove(tracked_entry)
            except ValueError:
                pass

        tracked_entry = os.getcwd()
        sys.path.insert(0, tracked_entry)

    os.chdir = tracked_chdir  # ty: ignore[invalid-assignment]


_GEOMETRY_FLAGS = ("--size", "--width", "--height")


def _strip_geometry_flags(argv: list[str]) -> list[str]:
    # An internal restart (cycling size, a settings-UI change, 'r')
    # already wrote the new geometry to settings before restarting —
    # that's now authoritative. Replaying the original launch's own size/
    # width/height would fight that, since an explicit geometry value
    # always wins, overwriting the very change the restart exists to
    # apply.
    result = []
    skip_next = False
    for token in argv:
        if skip_next:
            skip_next = False
            continue

        if token in _GEOMETRY_FLAGS:
            skip_next = True
            continue

        if any(token.startswith(flag + "=") for flag in _GEOMETRY_FLAGS):
            continue

        result.append(token)

    return result


# Carries whichever app was on screen across an internal restart, so a
# size change or reload lands back in it rather than on the home menu.
# An environment variable, since that's all that survives os.execv.
RESUME_APP_ENV = "MATRIXBOX_SIMULATOR_RESUME_APP"

# Taken before the kernel chdirs into the sandbox (and before chdir itself
# is sandboxed), so relative paths in a replayed argv still resolve.
_LAUNCH_DIRECTORY = os.getcwd()
_REAL_CHDIR = os.chdir


def running_app_name() -> str | None:
    # The kernel's own record of what it launched, kept current across
    # every way of switching apps (button, web UI, screensaver).
    module = sys.modules.get("load_settings")
    running = getattr(module, "app_running", None)

    return running if isinstance(running, str) and running else None


def boot_app_name(app_dir: Path | None) -> str | None:
    """The app to autostart on this boot: whatever was running before an
    internal restart, otherwise the one launched directly, if any."""
    resumed = os.environ.pop(RESUME_APP_ENV, None)

    return resumed or (app_dir.name if app_dir is not None else None)


def restart_process(reason: str = "to apply the new panel geometry") -> NoReturn:
    # Real hardware only ever reads panel geometry at boot, and reboots
    # whenever it changes — pins and tile count can't reconfigure live.
    # A reboot is also the only way to pick up a core code change, not
    # just an app's, since staging only happens once at process start.
    #
    # os.execv replaces this process outright rather than spawning a
    # child, so there's no port double-binding to worry about: every
    # socket this process opened is non-inheritable by default (PEP 446),
    # so exec() closes them before the new process opens fresh ones. Only
    # the CLI args get replayed, not argv[0], so this works the same
    # regardless of how the process was originally launched.
    #
    # Re-enter via cli.py, not this module directly: sys.argv[1:] already
    # starts with the "app" subcommand token cli.py's parser expects, which
    # this module's own parser would instead misread as the app argument.
    running = running_app_name()
    if running is not None:
        os.environ[RESUME_APP_ENV] = running
    else:
        os.environ.pop(RESUME_APP_ENV, None)

    print(f"matrixbox-simulator: restarting {reason}...")
    _REAL_CHDIR(_LAUNCH_DIRECTORY)
    os.execv(
        sys.executable,
        [
            sys.executable,
            "-m",
            "matrixbox_simulator.cli",
            *_strip_geometry_flags(sys.argv[1:]),
        ],
    )


def _cycle_size(settings_path: Path) -> NoReturn:
    # Matches by width/height rather than a saved "size" name, since real
    # settings have no such field either — just width/height/tiles. An
    # unrecognized combination (a custom size, or the very first boot)
    # starts the cycle from the top.
    settings = _read_json(settings_path)
    current_name = size_name_for(settings.get("width"), settings.get("height"))
    next_index = (
        (SIZE_CYCLE.index(current_name) + 1) % len(SIZE_CYCLE)
        if current_name in SIZE_CYCLE
        else 0
    )
    next_name = SIZE_CYCLE[next_index]
    width, height, _panels = SIZE_PRESETS[next_name]

    settings["width"] = width
    settings["height"] = height
    settings["tiles"] = 1  # always, matching real firmware — see _seed_settings
    # Always assert the rotation this size needs (180 for XL's mount, 0
    # otherwise), not just setdefault it — the display compositor
    # compensates for XL's mount specifically, so a rotation left over
    # from a previous XL visit would render every other size upside down.
    settings["rotation"] = ROTATION_OVERRIDES.get(next_name, 0)

    settings_path.write_text(json.dumps(settings))

    print(f"matrixbox-simulator: size now {next_name} ({width}x{height})")
    restart_process()


_REFRESH_FPS_STEP = 1.25
_REFRESH_FPS_START = 10.0  # what '+' picks the first time, going from off


def _bump_refresh_fps(direction: int) -> None:
    # Reaches into the same module the running app imported, the same
    # way the running-app lookup reaches into the kernel's own state, so
    # this always affects whichever display instance is actually live.
    module = sys.modules.get("framebufferio")
    if module is None:
        print("matrixbox-simulator: nothing running yet to adjust")
        return

    current = module.get_refresh_fps()
    if direction > 0:
        new = _REFRESH_FPS_START if current == 0 else current * _REFRESH_FPS_STEP
    else:
        new = current / _REFRESH_FPS_STEP
        if new < 1:
            new = 0.0

    module.set_refresh_fps(new)
    label = "off" if new == 0 else f"{new:.1f}"
    print(f"matrixbox-simulator: refresh-fps now {label}")


_GAMMA_STEP = 0.2


def _bump_gamma(direction: int) -> None:
    # Same lookup as the refresh-fps bump, same reasoning: this is the
    # exact module instance the running app's own colors resolve through.
    module = sys.modules.get("displayio")
    if module is None:
        print("matrixbox-simulator: nothing running yet to adjust")
        return

    new = max(1.0, module.get_gamma() + direction * _GAMMA_STEP)
    module.set_gamma(new)

    # Force a recomposite right away rather than waiting for the app's
    # own next refresh() call. Otherwise gamma changes are invisible
    # whenever the app is idle (sitting at a menu, waiting on
    # network/input), since refresh() skips recompositing entirely when
    # nothing else has touched displayio state.
    framebufferio_module = sys.modules.get("framebufferio")
    if framebufferio_module is not None:
        framebufferio_module.force_redraw()

    label = "off" if new == 1.0 else f"{new:.1f}"
    print(f"matrixbox-simulator: gamma now {label}")


def _toggle_wifi() -> None:
    # Same reaching-into-sys.modules trick as the gamma/refresh-fps bumps,
    # to hit the exact wifi module instance the running app imported.
    module = sys.modules.get("wifi")
    if module is None:
        print("matrixbox-simulator: nothing running yet to adjust")
        return

    new = not module.radio.connected
    module.set_connected(new)
    print(f"matrixbox-simulator: wifi now {'connected' if new else 'disconnected'}")


# One name per thing a person can do to the running app, shared by the
# terminal's own keys and controls a renderer sends over the frame server.
CONTROL_KEYS: dict[str, str] = {
    "s": "short_press",
    "l": "long_press",
    "r": "reload",
    "+": "refresh_fps_up",
    "-": "refresh_fps_down",
    "]": "gamma_up",
    "[": "gamma_down",
    "z": "cycle_size",
    "n": "toggle_wifi",
}


def handle_control(name: str, cycle_size: Callable[[], None] | None = None) -> None:
    if name == "short_press":
        button_input.press(0.2)
        print("matrixbox-simulator: button, short press")
    elif name == "long_press":
        button_input.press(2.2)
        print("matrixbox-simulator: button, long press")
    elif name == "button_down":
        button_input.hold()
    elif name == "button_up":
        button_input.release()
    elif name == "reload":
        restart_process(reason="to reload app and core code")
    elif name == "refresh_fps_up":
        _bump_refresh_fps(1)
    elif name == "refresh_fps_down":
        _bump_refresh_fps(-1)
    elif name == "gamma_up":
        _bump_gamma(1)
    elif name == "gamma_down":
        _bump_gamma(-1)
    elif name == "cycle_size" and cycle_size is not None:
        cycle_size()
    elif name == "toggle_wifi":
        _toggle_wifi()
    else:
        print(f"matrixbox-simulator: ignoring unknown control {name!r}")


def handle_command(message: str, cycle_size: Callable[[], None] | None = None) -> None:
    """Runs a control a renderer sent, as {"control": "<name>"}."""
    try:
        name = json.loads(message)["control"]
    except (ValueError, KeyError, TypeError):
        print(f"matrixbox-simulator: ignoring malformed command {message!r}")
        return

    handle_control(str(name), cycle_size)


def _run_kernel(
    framework_root: Path, args: argparse.Namespace, app_dir: Path | None = None
) -> None:
    # Runs the kernel entrypoint itself, not one app's code directly.
    #
    # app_dir set: autostart straight into that one app, for quick
    # iteration. app_dir None: boot the checkout as a whole system, no
    # forced autostart, so its own home menu and app switching are
    # reachable, like booting real firmware with no app configured yet.
    staged_root = _stage_checkout(
        framework_root,
        reset=args.reset,
        linked_apps=linked_apps_for(args.apps, framework_root, app_dir),
        linked_fonts=args.fonts,
    )
    _install_path_sandbox(staged_root)
    _install_chdir_path_tracking()
    _install_lenient_bytes_import_hook(staged_root)
    boot_app = boot_app_name(app_dir)
    _seed_settings(
        staged_root,
        args.width,
        args.height,
        app_name=boot_app,
        overwrite=args.geometry_explicit,
        rotation=args.rotation_override,
    )

    sys.path.insert(0, str(REPO_ROOT))
    sys.path.insert(0, str(staged_root))
    sys.path.insert(0, str(staged_root / "lib"))
    sys.path.insert(0, str(STUB_DIR))
    # Shared fonts (system 1.020+): the kernel appends "/fonts" to
    # sys.path, which on this machine is not the sandbox; the staged copy
    # goes after lib/ the same way.
    sys.path.append(str(staged_root / "fonts"))
    _install_local_repositories(framework_root, staged_root, args)

    def cycle_size() -> NoReturn:
        _cycle_size(staged_root / "settings.txt")

    frame_bridge.bridge.start(
        args.ws_host,
        args.ws_port,
        on_command=lambda message: handle_command(message, cycle_size),
    )
    # Read back rather than trusting the launch values directly: after a
    # restart triggered by a settings-UI change or a size cycle, these
    # are whatever's actually now saved, which can differ from launch.
    final_settings = _read_json(staged_root / "settings.txt")
    final_width = final_settings.get("width", args.width)
    final_height = final_settings.get("height", args.height)
    frame_bridge.bridge.set_tiles(panel_count_for(final_width, final_height))
    frame_bridge.bridge.set_app_name(
        app_dir.name if app_dir is not None else framework_root.name
    )
    print(
        f"matrixbox-simulator: frame server listening on ws://{args.ws_host}:{args.ws_port}"
    )
    if app_dir is not None:
        print(
            f"matrixbox-simulator: running {app_dir} "
            f"({final_width}x{final_height}) via {framework_root.name}'s "
            "own kernel (autostart)"
        )
    elif boot_app is not None:
        print(
            f"matrixbox-simulator: running {framework_root} "
            f"({final_width}x{final_height}) via its own kernel, "
            f"resuming {boot_app!r}"
        )
    else:
        print(
            f"matrixbox-simulator: running {framework_root} "
            f"({final_width}x{final_height}) via its own kernel "
            "(system menu, no forced autostart)"
        )

    http_port = int(os.environ.get("MATRIXBOX_SIMULATOR_HTTP_PORT", "8080"))
    print(f"matrixbox-simulator: web UI at http://127.0.0.1:{http_port}/")
    if args.apps is not None:
        print(f"matrixbox-simulator: apps copied in from {args.apps}")

    if args.fonts is not None:
        print(f"matrixbox-simulator: fonts copied in from {args.fonts}")

    if args.no_wifi:
        print("matrixbox-simulator: booting with wifi disconnected (--no-wifi)")

    main_path = staged_root / "main.py"
    os.chdir(staged_root)  # goes through tracked_chdir, seeds sys.path[0]
    source = main_path.read_text()

    with _button_listener(cycle_size=cycle_size):
        try:
            _exec_as_main(source, main_path)
        except KeyboardInterrupt:
            print("\nmatrixbox-simulator: stopped")


def _wifi_connected() -> bool:
    module = sys.modules.get("wifi")

    return bool(getattr(getattr(module, "radio", None), "connected", True))


def _install_local_repositories(
    framework_root: Path, staged_root: Path, args: argparse.Namespace
) -> None:
    # Answers the Apps page's GitHub requests from local checkouts, so a
    # change shows up in the store without pushing it first. Linked apps
    # and fonts are deliberately not mapped: the page's list always comes
    # from GitHub, so serving their files locally would mix the two.
    main_repository = None
    if args.repo != "github":
        main_root = (
            framework_root if args.repo is None else Path(args.repo).expanduser()
        )
        if not main_root.is_dir():
            raise SystemExit(f"--repo: no such directory: {main_root}")

        main_repository = local_repo.LocalRepository(main_root)

    mapped_repositories = {}
    for key, path in args.repo_map:
        if not path.is_dir():
            raise SystemExit(f"--repo-map: no such directory: {path}")

        mapped_repositories[key] = local_repo.LocalRepository(path)

    if main_repository is None and not mapped_repositories:
        return

    settings_path = staged_root / "settings.txt"
    interceptor = local_repo.GitHubInterceptor(
        settings_path,
        main_repository,
        mapped_repositories,
        _wifi_connected,
    )

    # Patching the class, before main.py creates its session, covers every
    # session the device makes. It lives in the checkout, so only now importable.
    import adafruit_requests  # ty: ignore[unresolved-import]

    interceptor.install(adafruit_requests.Session)

    if main_repository is not None:
        identity = local_repo.repository_identity(interceptor.repository_url())
        name = "/".join(identity) if identity else "the main repo"
        print(
            f"matrixbox-simulator: serving {name} from {main_repository.root} "
            "(--repo github for real GitHub)"
        )

    for key, repository in mapped_repositories.items():
        print(f"matrixbox-simulator: serving {key} from {repository.root}")


def _repository_mapping(value: str) -> tuple[str, Path]:
    name, _, path = value.partition("=")
    owner, _, repo = name.partition("/")
    if not (owner and repo and path) or "/" in repo:
        raise argparse.ArgumentTypeError(f"expected OWNER/REPO=PATH, got {value!r}")

    return local_repo.repository_key(owner, repo), Path(path).expanduser()


# Set while stdin is in cbreak mode, so a SIGINT arriving mid-app can
# still put the terminal back the way it found it — the hard exit below
# can't rely on ordinary try/finally cleanup running.
_restore_terminal: Callable[[], None] | None = None


def _install_hard_sigint_handler() -> None:
    # Real app code is riddled with bare `except:` clauses — ordinary
    # embedded-firmware defensiveness against sensor/network errors — and
    # a bare except also catches KeyboardInterrupt, since it's "catch
    # anything at all", not an Exception subclass check. A plain SIGINT
    # can get silently swallowed by one of those, with the loop just
    # continuing, so Ctrl+C might never actually exit.
    #
    # A signal handler runs outside that exception machinery entirely:
    # it's invoked directly rather than raised into the app's own stack,
    # so nothing the app wrote can catch it. os._exit() (not sys.exit(),
    # which just raises a catchable SystemExit) skips the interpreter's
    # own cleanup too, so the terminal's cbreak mode is restored by hand
    # first.
    def handle_sigint(_signum: int, _frame: FrameType | None) -> None:
        if _restore_terminal is not None:
            _restore_terminal()

        print("\nmatrixbox-simulator: stopped")
        sys.stdout.flush()
        os._exit(0)

    signal.signal(signal.SIGINT, handle_sigint)


@contextlib.contextmanager
def _button_listener(
    *,
    cycle_size: Callable[[], None] | None = None,
) -> Iterator[None]:
    # Simulates the front-panel button from the terminal: 's' short press,
    # 'l' long press (usually exits the app). 'r' reloads by restarting
    # the whole process — staging always re-syncs the entire checkout
    # fresh on boot, so this alone picks up both app and core code
    # changes; no in-process reload path to keep in sync with it. No-ops
    # when stdin isn't a real terminal, or termios/tty aren't available
    # at all.
    if not sys.stdin.isatty() or termios is None:
        yield
        return

    global _restore_terminal

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    tty.setcbreak(fd)  # ty: ignore[unresolved-attribute]

    def restore() -> None:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    _restore_terminal = restore
    stop = threading.Event()

    def listen() -> None:
        while not stop.is_set():
            ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            if not ready:
                continue

            control = CONTROL_KEYS.get(sys.stdin.read(1))
            if control is not None:
                handle_control(control, cycle_size)

    thread = threading.Thread(target=listen, daemon=True)
    thread.start()

    try:
        yield
    finally:
        stop.set()
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        _restore_terminal = None


def build_parser(
    parser: argparse.ArgumentParser | None = None,
) -> argparse.ArgumentParser:
    if parser is None:
        parser = argparse.ArgumentParser(description=__doc__)

    add_target_arguments(parser, verb="start")
    parser.add_argument(
        "--size",
        choices=sorted(SIZE_PRESETS),
        default=None,
        help=(
            "real product size to simulate (sets width/height/tile count "
            "together). Overrides --width/--height if both are given"
        ),
    )
    parser.add_argument(
        "--width", type=int, default=None, help="panel width in pixels (see --size)"
    )
    parser.add_argument(
        "--height", type=int, default=None, help="panel height in pixels (see --size)"
    )
    parser.add_argument("--ws-host", default="127.0.0.1")
    parser.add_argument("--ws-port", type=int, default=9191)
    parser.add_argument(
        "--reset",
        action="store_true",
        help=(
            "wipe this app's staged state (settings.txt and anything else "
            "it wrote) before running it, for a fresh-install test"
        ),
    )
    parser.add_argument(
        "--refresh-fps",
        type=float,
        default=0.0,
        help=(
            "give display.refresh() a small, roughly-constant per-call cost "
            "(1/this many seconds), approximating real hardware's own "
            "bit-banging cost. Off (0) by default: some apps rely on this "
            "cost for their own animation pacing and run too fast without "
            "it, but others call refresh() many times per logical step and "
            "get proportionally slower, so there's no one right value yet — "
            "this is an experimental knob, not a verified default"
        ),
    )
    parser.add_argument(
        "--gamma",
        type=float,
        default=1.0,
        help=(
            "gamma-correct every color an app draws, boosting dim values "
            "more than bright ones. Off (1.0) by default. matrixbox's "
            "colors are often tuned by eye against the real LED panel, not "
            "a monitor (its shared 'white' palette entry is literally "
            "(20,20,20), commented 'grey' in its own source) — a raw PWM-"
            "driven LED at low values reads brighter in person than the "
            "same RGB triplet does on a screen. No verified correct value; "
            "try 1.8-2.8 and adjust live with '['/']'"
        ),
    )
    parser.add_argument(
        "--no-wifi",
        action="store_true",
        help=(
            "boot with wifi already disconnected, to test an app's offline "
            "behavior from the first frame rather than toggling it live "
            "with 'n' after boot. Stays offline for the whole run"
        ),
    )
    parser.add_argument(
        "--repo",
        default=None,
        metavar="PATH|github",
        help=(
            "where the main repo's GitHub requests (store, system update) are "
            "answered from: a local checkout, including uncommitted changes. "
            "Defaults to the checkout being run. `github` uses real GitHub"
        ),
    )
    parser.add_argument(
        "--repo-map",
        type=_repository_mapping,
        action="append",
        default=[],
        metavar="OWNER/REPO=PATH",
        help=(
            "answer GitHub requests for another repo, such as a third-party "
            "app, from a local directory. Repeatable"
        ),
    )
    return parser


def add_target_arguments(parser: argparse.ArgumentParser, *, verb: str) -> None:
    """What to boot, the same for every command that boots the system."""
    parser.add_argument(
        "system",
        metavar="SYSTEM",
        help="the matrixbox system checkout to boot (the folder with main.py)",
    )
    parser.add_argument(
        "--app",
        default=None,
        metavar="NAME|PATH",
        help=(
            f"app to {verb}: a path to its folder, or a name looked up in --apps "
            "and then the system's own apps/. Left out: the home menu"
        ),
    )
    parser.add_argument(
        "--apps",
        default=None,
        metavar="PATH",
        help=(
            "a matrixbox-apps checkout: every app in it is copied into the "
            "sandbox's /apps on each boot, as if installed. Defaults to "
            f"${APPS_ENV}"
        ),
    )
    parser.add_argument(
        "--fonts",
        default=None,
        metavar="PATH",
        help=(
            "a matrixbox-fonts checkout: its fonts are copied into the "
            f"sandbox's /fonts on each boot. Defaults to ${FONTS_ENV}"
        ),
    )


def run(args: argparse.Namespace) -> None:
    _install_hard_sigint_handler()

    # Explicit right now beats whatever's already saved in this sandbox:
    # picking a size means *this*, not whatever an unrelated earlier run
    # left behind. An internal restart never reaches here carrying an
    # explicit size at all (see _strip_geometry_flags), so it falls back
    # to whatever's already on disk instead.
    args.geometry_explicit = (
        args.size is not None or args.width is not None or args.height is not None
    )
    # 0 by default, not None: picking a named size means "this is the
    # whole device now", so a leftover rotation from a previous, different
    # size has to be reset along with width/height. A bare width/height
    # doesn't name a real product, so there's no known-correct rotation
    # to assert — leave it alone.
    args.rotation_override = (
        ROTATION_OVERRIDES.get(args.size, 0) if args.size is not None else None
    )

    if args.size is not None:
        args.width, args.height, _panels = SIZE_PRESETS[args.size]
    else:
        args.width = args.width if args.width is not None else 128
        args.height = args.height if args.height is not None else 32

    os.environ["MATRIXBOX_SIMULATOR_REFRESH_FPS"] = str(args.refresh_fps)
    os.environ["MATRIXBOX_SIMULATOR_GAMMA"] = str(args.gamma)
    os.environ["MATRIXBOX_SIMULATOR_NO_WIFI"] = "1" if args.no_wifi else "0"
    framework_root, app_dir = resolve_target(args)

    _patch_stdlib()
    _run_kernel(framework_root, args, app_dir=app_dir)


def main() -> None:
    run(build_parser().parse_args())


if __name__ == "__main__":
    main()
