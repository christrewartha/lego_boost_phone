# LEGO Boost MTR controller

Drive the LEGO Boost MTR4 (tracked rover) from a computer with keyboard or gamepad,
over Bluetooth via [pylgbst](https://github.com/undera/pylgbst).

```bash
uv run drive.py            # connect to the hub (press its green button) and drive
uv run drive.py --no-hub   # try the controls without a hub
uv run drive.py --help     # all options
```

| | Keyboard | Gamepad |
|---|---|---|
| Drive (stick mode) | WASD / arrows | Left stick: up/down = forward/back, left/right = turn |
| Drive (tank mode) | – | Left stick = left track, right stick = right track |
| Drive (either mode) | – | D-pad |
| Full speed | Shift | Right trigger |
| Tool motor | Q / E | LB / RB |
| Stop | Space | B |
| Switch stick / tank mode | M | Start / Options |

Start in tank mode with `--mode tank`. The window shows the current mode and the raw
stick values, so you can check the controller is being read.

If a track runs the wrong way use `--invert-left` / `--invert-right`; if left and
right are swapped use `--swap`. Set the hub address with `--mac` (`--mac ''` scans).
