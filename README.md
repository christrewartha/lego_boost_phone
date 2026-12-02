# LEGO Boost MTR controller

Drive the LEGO Boost MTR4 (tracked rover) from a computer with keyboard or gamepad,
over Bluetooth via [pylgbst](https://github.com/undera/pylgbst), optionally watching
the view from a phone mounted on the rover.

```bash
uv run drive.py            # connect to the hub (press its green button) and drive
uv run drive.py --no-hub   # try the controls without a hub
uv run drive.py --help     # all options
```

## Phone camera

1. Install **IP Webcam** on the phone, set the video resolution to about 640x480, and
   tap *Start server*. It shows an address like `http://192.168.1.50:8080`.
2. Run `uv run drive.py --camera 192.168.1.50:8080`. The window shows the phone's view
   with the controls overlaid. Add `--rotate 90` (or 180/270) if the picture is sideways.
3. Turn off battery optimisation for IP Webcam, and enable its "prevent sleep" option,
   so Android doesn't stop the stream.

`--camera 0` uses the computer's own webcam instead, for testing without the phone.
The camera code is in `camera.py`, ready to reuse for vision experiments.

## Controls

| | Keyboard | Gamepad |
|---|---|---|
| Drive (stick mode) | WASD / arrows | Left stick: up/down = forward/back, left/right = turn |
| Drive (tank mode) | – | Left stick = left track, right stick = right track |
| Drive (either mode) | – | D-pad |
| Full speed | Shift | Right trigger |
| Tool motor | Q / E | LB / RB |
| Stop | Space | B |
| Switch stick / tank mode | M | Start / Options |
| Hide / show info box | H | – |

Start in tank mode with `--mode tank`. The window shows the current mode and the raw
stick values, so you can check the controller is being read.

If a track runs the wrong way use `--invert-left` / `--invert-right`; if left and
right are swapped use `--swap`. Set the hub address with `--mac` (`--mac ''` scans).
