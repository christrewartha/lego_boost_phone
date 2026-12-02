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
| Drive | WASD / arrows | Left stick (right stick X or D-pad also work) |
| Full speed | Shift | Right trigger |
| Tool motor | Q / E | LB / RB |
| Stop | Space | B |
| Arcade / tank mode | – | Start or Y |

If a track runs the wrong way use `--invert-left` / `--invert-right`; if left and
right are swapped use `--swap`. Set the hub address with `--mac` (`--mac ''` scans).
