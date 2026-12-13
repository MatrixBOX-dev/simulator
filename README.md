# matrixbox-simulator

[![CI](https://github.com/MatrixBOX-dev/simulator/actions/workflows/ci.yml/badge.svg)](https://github.com/MatrixBOX-dev/simulator/actions/workflows/ci.yml)
![PyPI Version](https://img.shields.io/pypi/v/matrixbox-simulator)

A desktop simulator for [matrixbox][matrixbox], the [CircuitPython][circuitpython]
app that drives an LED matrix on a Waveshare ESP32-S3-Zero. Runs an app's
real, unmodified code on your desktop Python interpreter and streams what
it draws to a browser (or terminal) renderer, no hardware needed.

![demo](https://raw.githubusercontent.com/MatrixBOX-dev/simulator/refs/heads/main/asset/sim-image-web.png)

## Installation

```sh
pip install matrixbox-simulator
```

Or, as a tool with [uv][uv]:

```sh
uv tool install matrixbox-simulator
```

## Requirements

- Python 3.11+
- A local checkout of [matrixbox][matrixbox-source], the system, pointed
  at explicitly (see below).
- Optionally, checkouts of [matrixbox-apps] and [matrixbox-fonts], where
  the apps and shared fonts live since system 1.021.

## Quick start

Terminal 1, point it at your [matrixbox][matrixbox-source] checkout to
boot the whole system and pick an app from its home menu:

```sh
matrixbox app /path/to/matrixbox
```

Add `--app` to start straight into one app, and `--apps`/`--fonts` to
have your [matrixbox-apps] and [matrixbox-fonts] checkouts installed on
every boot (see "Apps and fonts" below):

```sh
matrixbox app /path/to/matrixbox --app departures --apps /path/to/matrixbox-apps --fonts /path/to/matrixbox-fonts
```

Terminal 2, watch it:

```sh
matrixbox simulator
```

and open `http://127.0.0.1:8081/` (`--open` does that for you, `--port`
picks another port). The panel is drawn as round, glowing LEDs, either
flat or mounted in a mock enclosure you can drag around to rotate.

Prefer staying in the terminal? `matrixbox simulator terminal` draws it
with half-block characters instead. `matrixbox simulator web` is the same
as leaving the renderer out.

Either one connects to `ws://127.0.0.1:9191` by default, matching
`matrixbox app`'s own default port — use `--connect <url>` if you changed
it. The renderer
waits for the simulator if it isn't up yet, and reconnects automatically
if you stop it to switch apps, so you can just leave it running.

While an app is running, its real settings page is served too, at
`http://127.0.0.1:8080/` (override with `MATRIXBOX_SIMULATOR_HTTP_PORT`).

No app running yet? `matrixbox simulator --demo` draws an animated demo
pattern instead, a quick way to check it's working.

## Panel sizes

`matrixbox app --size {XS,X,XL,2X}` picks a real product size (width and
height together). `matrixbox simulator --device {XS,X,XL,2X}` sizes the
demo pattern and the placeholder box to match; combining it with
`--width`/`--height` is an error, since they'd conflict.

| Size | Dimensions | Panels |
| ---- | ---------- | ------ |
| `XS` | 64x32      | 1      |
| `X`  | 128x32     | 2      |
| `XL` | 192x32     | 3      |
| `2X` | 128x64     | 1      |

Panel count is a display-only idea, for the renderer's tile-seam overlay
— real firmware always saves `tiles: 1` regardless of size, and so does
this sim. `--width`/`--height` work directly for any other size, with no
seam overlay.

Real hardware only reads panel geometry from `settings.txt` at boot and
reboots whenever it changes, since the wiring can't reconfigure live.
This sim does the same: changing width/height from the settings UI, or
`z` cycling through sizes from the `matrixbox app` terminal, both reboot
the process. Whatever an app already saved survives the restart either
way, and it boots straight back into whichever app was running rather
than the home menu.

Selecting XL also rotates the panel 180°, matching real firmware — it
doesn't reset the rotation back when you switch away from XL either,
also matching real firmware.

## Controls

Typed into whichever terminal is running `matrixbox app` (needs a real
terminal, not a redirected or piped one):

- `s` / `l`: short or long front-panel button press. Long usually exits
  the app, same as holding the real button.
- `r`: reload by restarting the whole process, picking up any code
  change (app or core), then boots straight back into whatever was
  running.
- `+` / `-`: adjust refresh pacing live. See "Animation speed" below.
- `[` / `]`: adjust color gamma live. See "Colors" below.
- `z`: cycle through panel sizes live. See "Panel sizes" above.
- `n`: toggle wifi on/off, to test how an app behaves offline. See
  "Wifi" below.

The same keys also work typed into the simulator page in the browser,
which passes them on to the app. On the device mockup you can also use
the button on top: a click is a short press, holding it past 0.8 seconds
a long one, just like the real button. A click always registers, even
when an app only checks the button now and then.

Only for the browser page itself:

- `v`: switch between the flat panel and the device mockup.
- Auto / Light / Dark in the toolbar: follow the OS theme, or pin one.
  Remembered per browser, and `?theme=light` or `?theme=dark` in the
  URL works too.
- `t`: toggle a guide line at each panel seam (see "Panel sizes"). Off
  by default.
- Drag the device to rotate it, double-click to reset the angle.

Or, with `matrixbox simulator terminal`, typed into its terminal:

- `t`: toggle the seam guide lines, as above.

A reference for both sets of controls is always shown under the panel,
in the browser and in the `matrixbox simulator terminal` window alike —
the `matrixbox app` terminal's own controls hint, printed once at
startup, otherwise scrolls out of view under the app's own logs.

## Animation speed

Real hardware paces itself: `display.refresh()` takes real time to
bit-bang pixels out over GPIO. This sim's `refresh()` is close to free,
so an app that relies on that cost for its own pacing runs faster than
real hardware unless you give it back.

`--refresh-fps <n>` (live: `+`/`-`) gives `refresh()` a small, roughly
constant per-call cost. Off (0) by default — most apps don't need it.
Known-good values:

| App                       | `--refresh-fps` |
| ------------------------- | --------------- |
| `departures`              | 120             |
| `screensaver` (aquarium)  | 20              |
| `screensaver` (fireworks) | 60              |
| `screensaver` (rain)      | 24              |
| `screensaver` (space)     | 90-100          |
| `screensaver` (starcloud) | 90-100          |

`screensaver` picks which saver runs from its own settings, so the right
value depends on which one is active. Everything else, `lastfm`
included, looks right left alone.

## Colors

Some apps look dimmer here than on real hardware: colors are tuned by
eye against a raw LED panel, which reads brighter than the same RGB
value does on a screen.

`--gamma <n>` (live: `[`/`]`) corrects for this, boosting dim values
more than bright ones. Off (1.0) by default; per-app, since how much
correction looks right depends on which part of the color range an app
leans on. Known-good values:

| App                      | `--gamma` |
| ------------------------ | --------- |
| `departures`             | 3.0       |
| `screensaver` (aquarium) | 2.4       |

For anything not listed, start around 5.0 and adjust live with `[`/`]`.

## Wifi

The sim's host machine is assumed to already have real network access,
so `matrixbox app` starts connected by default and reports a fixed,
reasonably strong signal — there's no real association to measure.

To test how an app behaves with no internet: `--no-wifi` boots already
disconnected and stays that way for the whole run (the wifi setup
page's own Connect button fails outright rather than faking success,
same as there being no real network for it to join), or toggle it live
with `n`.

## Apps and fonts

Every command that boots the system takes the same arguments:

```sh
matrixbox app        SYSTEM [--app NAME|PATH] [--apps PATH] [--fonts PATH]
matrixbox screenshot SYSTEM [--app NAME|PATH] [--apps PATH] [--fonts PATH]
```

- `SYSTEM` is the [matrixbox][matrixbox-source] checkout, the folder
  with `main.py`.
- `--app` starts straight into one app. A path is used as given; a name
  is looked up in `--apps`, then in the system's own `apps/` (systems
  from before the apps moved out). Without it you get the home menu.
- `--apps` points at a [matrixbox-apps] checkout and `--fonts` at a
  [matrixbox-fonts] checkout. On every boot (including `r` and size
  changes) every app in it is copied into the sandbox's `/apps`, and every
  font into `/fonts`, where the installer would put them. So they're
  installed from the first frame, an edit shows up with `r`, and settings
  an app saved are kept.

To skip typing the last two, set them once in your shell profile; an
option on the command line still wins:

```sh
export MATRIXBOX_APPS=/path/to/matrixbox-apps
export MATRIXBOX_FONTS=/path/to/matrixbox-fonts

matrixbox app /path/to/matrixbox --app departures
```

An `--app` path is copied in too, over a linked app of the same name, so
an app that isn't in [matrixbox-apps] (a scratch copy, a third-party app)
runs the same way. Apps and fonts installed from the Apps page are kept
between restarts as well, like on a real board after a system update.

Linking only installs: the Apps page still lists and downloads apps and
fonts from GitHub, like a real board. See below for serving it locally.

## Testing the Apps page without pushing

The Apps page (store, System update, third-party apps) reads its file
list and files from GitHub. By default `matrixbox app` answers those
requests from the checkout being run instead, so the store shows that
checkout as if it were pushed: uncommitted edits and new untracked files
are served, `.gitignore`d and deleted files are not. Which repo counts
as "the checkout" follows `repository_url` in the device's settings.
Every other request still goes to the real network, and all of them fail
while wifi is off.

```sh
matrixbox app /path/to/matrixbox                     # store served from this checkout
matrixbox app /path/to/matrixbox --repo github       # real GitHub
matrixbox app /path/to/matrixbox --repo /path/to/matrixbox-feature
```

`--repo-map OWNER/REPO=PATH` does the same for any other GitHub repo, such
as a third-party app you're working on. It can be given more than once:

```sh
matrixbox app /path/to/matrixbox --repo-map user/app=/path/to/app
```

The ref in a request is ignored: whatever branch the device asks for, it
gets the working tree.

Since the move, apps and fonts are their own repos, so by default the
Apps page installs them from real GitHub. Map them to install your local
copies instead:

```sh
matrixbox app /path/to/matrixbox --repo-map MatrixBOX-dev/matrixbox-apps=/path/to/matrixbox-apps
```

That only covers what the board downloads, though. The list of apps on
the page, and the release notes it shows, are fetched by your browser
straight from GitHub, which this can't intercept: an app only in your
checkout isn't listed, and a file only on GitHub fails to install. To
just run your local apps, `--apps` is the simpler way.

## Screenshots

For CI, PR previews, or anywhere else a terminal isn't available:

```sh
matrixbox screenshot /path/to/matrixbox --app departures --apps /path/to/matrixbox-apps -o departures.png
```

Boots the system headlessly, straight into the app (or on the home menu
without `--app`, saved as `<system folder name>.png` by default), waits
for it to draw, writes the result to a PNG, and exits. It takes the
same `SYSTEM`, `--app`, `--apps` and `--fonts` as `matrixbox app`, the
environment variables included.

`--settings <path>` seeds the app with a settings file before boot: a
bare filename resolves inside the app's own directory (e.g. `--settings
ci.json` for `departures/ci.json`), anything else is used as given; omit
it to boot with plain defaults. It needs `--app`. It's staged under its
own filename unless `--rename-settings <name>` says otherwise — handy for
screenshotting the same app under a few different configurations:

```sh
matrixbox screenshot /path/to/matrixbox --app departures --settings settings-one.txt --rename-settings settings.txt -o one.png
matrixbox screenshot /path/to/matrixbox --app departures --settings settings-two.txt --rename-settings settings.txt -o two.png
```

Always starts from a clean, reset state, regardless of anything an
earlier `matrixbox app` run against the same app saved.

By default it captures as soon as one frame is drawn, waiting up to 5
seconds; `--after-frames <n>` and `--timeout <seconds>` adjust both. An
app that never draws in time, or raises while starting up, exits
non-zero with the error printed. `--scale <n>` sets the output PNG's
pixel scale factor (default 8). `--size` / `--width` / `--height` pick
the panel size, same as `matrixbox app`.

`--style` picks how the frame is drawn:

- `pixels` (default): the raw frame, each pixel an NxN block.
- `panel`: glowing round LEDs in a dark housing, on a transparent
  background, exactly like the browser renderer's panel view.
- `device`: the browser renderer's device mockup, cropped to the device.

```sh
matrixbox screenshot /path/to/matrixbox --app departures --style device -o departures.png
```

For `panel` and `device`, `--scale` is the size of one LED in pixels.
`panel` is drawn with Pillow alone, no browser needed. `device` renders
through the real web page in a headless browser, so it needs
[Playwright][playwright] (`pip install 'matrixbox-simulator[screenshot]'`).
An installed Chrome is used if there is one, otherwise run
`playwright install chromium` once. `--theme {dark,light}` picks the
backdrop and cable color behind the device (default dark).

## Sandbox

Every `matrixbox app`/`screenshot` run stages a fresh copy of the
system checkout (and any linked apps and fonts) into a per-user cache
directory, never inside this package's own install — a global install's site-packages often isn't
writable at all, and installed code should stay read-only regardless.
That's also where saved settings (brightness, Wi-Fi, whatever an app
writes to `settings.txt`) persist between runs.

Location, in priority order:

1. `$XDG_CACHE_HOME/matrixbox-simulator/sandbox_fs`, if set.
2. `~/Library/Caches/matrixbox-simulator/sandbox_fs` on macOS.
3. `%LOCALAPPDATA%\matrixbox-simulator\sandbox_fs` on Windows.
4. `~/.cache/matrixbox-simulator/sandbox_fs` otherwise.

Nothing precious lives there — it's all re-derived from the real
checkout on the next run. Inspect or clear it with:

```sh
matrixbox sandbox info   # prints its location and on-disk size
matrixbox sandbox clean  # deletes it entirely
```

## Limitations

- `Group(scale=...)` is accepted but not honored: nothing renders
  upscaled. Position (`x`/`y`), visibility (`hidden`), and palette
  transparency (`make_transparent`) are all composited correctly, at any
  nesting depth.
- `bitmaptools.alphablend` only supports the `RGB565_SWAPPED` colorspace,
  which is what the `gif` app uses. Other colorspaces raise
  `NotImplementedError`.

## Development

```sh
uv run ruff format .  # format
uv run ruff check .   # lint and fix
uv run ty check .     # type check
```

## Demo

https://github.com/user-attachments/assets/d0655003-ce85-4c79-b668-5602e9f14155

[matrixbox]: https://www.matrixbox.app
[matrixbox-source]: https://github.com/MatrixBOX-dev/matrixbox
[matrixbox-apps]: https://github.com/MatrixBOX-dev/matrixbox-apps
[matrixbox-fonts]: https://github.com/MatrixBOX-dev/matrixbox-fonts
[circuitpython]: https://circuitpython.org/
[uv]: https://docs.astral.sh/uv/
[playwright]: https://playwright.dev/python/
