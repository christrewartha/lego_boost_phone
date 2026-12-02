# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["pylgbst", "bleak", "pygame-ce"]
# ///
"""
Drive the LEGO Boost MTR4 (tracked rover) with keyboard or gamepad.

    uv run drive.py                 # connect to the hub and drive
    uv run drive.py --no-hub        # try the controls without a hub

Keyboard (the pygame window must have focus):
    W/S or Up/Down      forward / back
    A/D or Left/Right   turn (spins on the spot when not moving)
    Shift               full speed
    Q/E                 tool motor (external motor, if attached)
    Space               stop
    Esc                 quit

Gamepad (Xbox / PlayStation / most others via SDL's controller mapping):
    Left stick          drive (arcade: up = forward, sideways = turn)
    Right stick X       turn (alternative to left stick X)
    Right trigger       full speed
    LB / RB             tool motor
    Start (or Y)        toggle arcade <-> tank mode (tank: each stick drives one track)
    B                   stop
"""
import argparse
import logging
import threading
import time

import pygame
from pygame._sdl2 import controller as sdl_controller

HUB_MAC = "00:16:53:AA:C3:4D"
DEADZONE = 0.12
SEND_HZ = 20          # max motor updates per second over BLE
CHANGE_EPS = 0.03     # ignore speed changes smaller than this

log = logging.getLogger("drive")


# --------------------------------------------------------------------------- hub

class MotorWorker(threading.Thread):
    """Sends the latest requested speeds to the hub on its own thread, so slow
    BLE round-trips never make the input loop stutter. Only changes are sent."""

    def __init__(self, hub, invert_left, invert_right, swap):
        super().__init__(daemon=True)
        self.hub = hub
        self.invert_left = invert_left
        self.invert_right = invert_right
        self.swap = swap
        self._lock = threading.Lock()
        self._wanted = (0.0, 0.0, 0.0)
        self._sent = None
        self._running = True

    def set(self, left, right, tool):
        with self._lock:
            self._wanted = (left, right, tool)

    def stop(self):
        self._running = False

    def run(self):
        period = 1.0 / SEND_HZ
        while self._running:
            with self._lock:
                wanted = self._wanted
            if self._changed(wanted):
                try:
                    self._send(*wanted)
                    self._sent = wanted
                except Exception:
                    log.exception("Failed to send motor command")
            time.sleep(period)
        # always leave the rover stopped
        if self.hub:
            try:
                self._send(0.0, 0.0, 0.0)
            except Exception:
                pass

    def _changed(self, wanted):
        if self._sent is None:
            return True
        for w, s in zip(wanted, self._sent):
            # always send an exact stop, otherwise skip tiny jitter
            if (w == 0.0) != (s == 0.0) or abs(w - s) > CHANGE_EPS:
                return True
        return False

    def _send(self, left, right, tool):
        if self.invert_left:
            left = -left
        if self.invert_right:
            right = -right
        a, b = (right, left) if self.swap else (left, right)
        if self.hub is None:
            return
        # motor_AB drives both internal motors with a single BLE message
        if a == 0.0 and b == 0.0:
            self.hub.motor_AB.stop()
        else:
            self.hub.motor_AB.start_speed(a, b)
        ext = self.hub.motor_external
        if ext is not None:
            if tool == 0.0:
                ext.stop()
            else:
                ext.start_speed(tool)


def patch_bleak():
    """pylgbst 1.3 calls bleak.discover(), which bleak removed in 0.19.
    Put it back as a thin wrapper around BleakScanner.discover()."""
    import bleak
    if not hasattr(bleak, "discover"):
        async def discover(timeout=5.0, **kwargs):
            return await bleak.BleakScanner.discover(timeout=timeout, **kwargs)
        bleak.discover = discover


def connect(mac):
    patch_bleak()
    from pylgbst import get_connection_bleak
    from pylgbst.hub import MoveHub

    print(f"Connecting to Move Hub {mac or '(any)'} - press the green button on the hub...")
    # pylgbst needs a MAC or a name to match; the Boost hub advertises as "LEGO Move Hub"
    conn = get_connection_bleak(hub_mac=mac, hub_name=None if mac else MoveHub.DEFAULT_NAME)
    hub = MoveHub(conn)
    print("Connected.", "Tool motor found." if hub.motor_external else "No external motor.")
    return hub


# ------------------------------------------------------------------------- input

def deadzone(v):
    if abs(v) < DEADZONE:
        return 0.0
    # rescale so output starts at 0 just outside the deadzone
    return (abs(v) - DEADZONE) / (1 - DEADZONE) * (1 if v > 0 else -1)


def arcade_mix(throttle, turn):
    left, right = throttle + turn, throttle - turn
    m = max(1.0, abs(left), abs(right))
    return left / m, right / m


def axis(pad, which):
    return deadzone(pad.get_axis(which) / 32767)


def read_keyboard():
    k = pygame.key.get_pressed()
    throttle = (k[pygame.K_w] or k[pygame.K_UP]) - (k[pygame.K_s] or k[pygame.K_DOWN])
    turn = (k[pygame.K_d] or k[pygame.K_RIGHT]) - (k[pygame.K_a] or k[pygame.K_LEFT])
    tool = k[pygame.K_e] - k[pygame.K_q]
    boost = k[pygame.K_LSHIFT] or k[pygame.K_RSHIFT]
    return float(throttle), float(turn), float(tool), bool(boost)


def read_pad(pad, tank_mode):
    """Returns (left, right, tool, boost) in -1..1."""
    tool = float(pad.get_button(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER)
                 - pad.get_button(pygame.CONTROLLER_BUTTON_LEFTSHOULDER))
    boost = pad.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT) > 16000
    if tank_mode:
        left = -axis(pad, pygame.CONTROLLER_AXIS_LEFTY)
        right = -axis(pad, pygame.CONTROLLER_AXIS_RIGHTY)
        return left, right, tool, boost
    throttle = -axis(pad, pygame.CONTROLLER_AXIS_LEFTY)
    lx = axis(pad, pygame.CONTROLLER_AXIS_LEFTX)
    rx = axis(pad, pygame.CONTROLLER_AXIS_RIGHTX)
    turn = lx if abs(lx) > abs(rx) else rx
    # D-pad as digital fallback
    throttle += pad.get_button(pygame.CONTROLLER_BUTTON_DPAD_UP) - pad.get_button(pygame.CONTROLLER_BUTTON_DPAD_DOWN)
    turn += pad.get_button(pygame.CONTROLLER_BUTTON_DPAD_RIGHT) - pad.get_button(pygame.CONTROLLER_BUTTON_DPAD_LEFT)
    left, right = arcade_mix(max(-1, min(1, throttle)), max(-1, min(1, turn)))
    return left, right, tool, boost


# ---------------------------------------------------------------------------- ui

def draw(screen, font, left, right, tool, info_lines):
    screen.fill((24, 24, 28))
    w, h = screen.get_size()
    mid = h // 2 - 20
    for i, (label, v) in enumerate((("L", left), ("R", right), ("Tool", tool))):
        x = 60 + i * 110
        pygame.draw.rect(screen, (60, 60, 70), (x, mid - 100, 40, 200), 1)
        bar = int(v * 100)
        colour = (90, 200, 120) if v >= 0 else (220, 110, 90)
        if bar > 0:
            pygame.draw.rect(screen, colour, (x + 1, mid - bar, 38, bar))
        elif bar < 0:
            pygame.draw.rect(screen, colour, (x + 1, mid, 38, -bar))
        screen.blit(font.render(f"{label} {v:+.2f}", True, (220, 220, 220)), (x - 10, mid + 110))
    for i, line in enumerate(info_lines):
        screen.blit(font.render(line, True, (170, 170, 180)), (20, h - 22 * (len(info_lines) - i) - 8))
    pygame.display.flip()


# -------------------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--mac", default=HUB_MAC, help="hub MAC address ('' to scan for any hub)")
    p.add_argument("--no-hub", action="store_true", help="don't connect; just show what would be sent")
    p.add_argument("--speed", type=float, default=0.6, help="normal speed 0..1 (Shift / trigger = full)")
    p.add_argument("--tool-speed", type=float, default=0.5)
    p.add_argument("--invert-left", action="store_true", help="reverse the left track")
    p.add_argument("--invert-right", action="store_true", help="reverse the right track")
    p.add_argument("--swap", action="store_true", help="swap motors A and B (if left/right are mixed up)")
    p.add_argument("--tank", action="store_true", help="start the gamepad in tank mode")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)

    hub = None if args.no_hub else connect(args.mac or None)
    worker = MotorWorker(hub, args.invert_left, args.invert_right, args.swap)
    worker.start()

    pygame.init()
    sdl_controller.init()
    screen = pygame.display.set_mode((420, 380))
    pygame.display.set_caption("Boost MTR drive" + (" (no hub)" if hub is None else ""))
    font = pygame.font.SysFont(None, 22)
    clock = pygame.time.Clock()

    pads = {}
    tank_mode = args.tank
    try:
        running = True
        while running:
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False
                elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.type == pygame.CONTROLLERDEVICEADDED:
                    pad = sdl_controller.Controller(ev.device_index)
                    pads[pad.as_joystick().get_instance_id()] = pad
                    log.info("Gamepad connected: %s", pad.name)
                elif ev.type == pygame.CONTROLLERDEVICEREMOVED:
                    pad = pads.pop(ev.instance_id, None)
                    if pad:
                        log.info("Gamepad disconnected: %s", pad.name)
                elif ev.type == pygame.CONTROLLERBUTTONDOWN and ev.button in (
                        pygame.CONTROLLER_BUTTON_START, pygame.CONTROLLER_BUTTON_Y):
                    tank_mode = not tank_mode
                    log.info("Gamepad mode: %s", "tank" if tank_mode else "arcade")

            stop = pygame.key.get_pressed()[pygame.K_SPACE] or any(
                pad.get_button(pygame.CONTROLLER_BUTTON_B) for pad in pads.values())

            throttle, turn, tool, boost = read_keyboard()
            left, right = arcade_mix(throttle, turn)
            # gamepad wins if it's giving any input
            for pad in pads.values():
                pl, pr, pt, pb = read_pad(pad, tank_mode)
                if pl or pr or pt:
                    left, right, tool, boost = pl, pr, pt, pb
                    break

            scale = 1.0 if boost else args.speed
            left, right, tool = left * scale, right * scale, tool * args.tool_speed
            if stop:
                left = right = tool = 0.0
            worker.set(left, right, tool)

            pad_names = ", ".join(p.name for p in pads.values()) or "none"
            draw(screen, font, left, right, tool, [
                f"Hub: {'connected' if hub else 'not connected (--no-hub)'}",
                f"Gamepad: {pad_names}  [{'tank' if tank_mode else 'arcade'}]",
                "WASD/arrows drive, Shift fast, Q/E tool, Space stop, Esc quit",
            ])
            clock.tick(60)
    finally:
        worker.stop()
        worker.join(timeout=2)
        pygame.quit()
        if hub:
            hub.disconnect()


if __name__ == "__main__":
    main()
