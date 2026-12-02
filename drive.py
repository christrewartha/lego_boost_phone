# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["pylgbst", "bleak", "pygame-ce", "opencv-python-headless"]
# ///
"""
Drive the LEGO Boost MTR4 (tracked rover) with keyboard or gamepad.

    uv run drive.py                 # connect to the hub and drive
    uv run drive.py --no-hub        # try the controls without a hub
    uv run drive.py --camera 192.168.1.50:8080   # show the phone's IP Webcam feed

Keyboard (the pygame window must have focus):
    W/S or Up/Down      forward / back
    A/D or Left/Right   turn (spins on the spot when not moving)
    Shift               full speed
    Q/E                 tool motor (external motor, if attached)
    Space               stop
    M                   switch gamepad mode
    H                   hide / show the info box
    Esc                 quit

Gamepad (Xbox / PlayStation / most others via SDL's controller mapping).
Two driving modes, picked with --mode and switched live with Start/Options (or M):
    stick   left stick only: up/down = forward/back, left/right = turn
    tank    left stick up/down = left track, right stick up/down = right track
Both modes:
    D-pad               drive (digital)
    Right trigger       full speed
    LB / RB (L1 / R1)   tool motor
    B (Circle)          stop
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


MODES = ("stick", "tank")


def clamp(v):
    return max(-1.0, min(1.0, v))


def read_pad(pad, mode):
    """Returns (left, right, tool, boost) in -1..1."""
    b = pad.get_button
    tool = float(b(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER) - b(pygame.CONTROLLER_BUTTON_LEFTSHOULDER))
    boost = pad.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT) > 16000
    # D-pad works the same in both modes: up/down = forward/back, left/right = turn
    d_throttle = b(pygame.CONTROLLER_BUTTON_DPAD_UP) - b(pygame.CONTROLLER_BUTTON_DPAD_DOWN)
    d_turn = b(pygame.CONTROLLER_BUTTON_DPAD_RIGHT) - b(pygame.CONTROLLER_BUTTON_DPAD_LEFT)
    if d_throttle or d_turn:
        left, right = arcade_mix(d_throttle, d_turn)
    elif mode == "tank":
        left = -axis(pad, pygame.CONTROLLER_AXIS_LEFTY)
        right = -axis(pad, pygame.CONTROLLER_AXIS_RIGHTY)
    else:  # "stick": everything on the left stick
        throttle = -axis(pad, pygame.CONTROLLER_AXIS_LEFTY)
        turn = axis(pad, pygame.CONTROLLER_AXIS_LEFTX)
        left, right = arcade_mix(throttle, turn)
    return clamp(left), clamp(right), tool, boost


def pad_readout(pad):
    """Raw stick values, so it's obvious whether the controller is sending anything."""
    a = lambda which: pad.get_axis(which) / 32767
    return (f"LX {a(pygame.CONTROLLER_AXIS_LEFTX):+.2f}  LY {a(pygame.CONTROLLER_AXIS_LEFTY):+.2f}   "
            f"RX {a(pygame.CONTROLLER_AXIS_RIGHTX):+.2f}  RY {a(pygame.CONTROLLER_AXIS_RIGHTY):+.2f}")


# ---------------------------------------------------------------------------- ui

TEXT = (230, 230, 235)
DIM = (170, 170, 180)
ACCENT = (240, 200, 90)


def panel(screen, rect, alpha=150):
    """Translucent dark box so text stays readable over the video."""
    box = pygame.Surface(rect.size, pygame.SRCALPHA)
    box.fill((0, 0, 0, alpha))
    screen.blit(box, rect.topleft)


def draw_video(screen, font, cam):
    w, h = screen.get_size()
    frame, age = cam.latest() if cam else (None, None)
    if frame is None:
        msg = f"Camera: {cam.status}  ({cam.source})" if cam else \
            "No camera - run with --camera <phone-ip>:8080"
        text = font.render(msg, True, DIM)
        screen.blit(text, text.get_rect(center=(w // 2, h // 2)))
        return
    fh, fw = frame.shape[:2]
    surf = pygame.image.frombuffer(frame.tobytes(), (fw, fh), "RGB")
    scale = min(w / fw, h / fh)   # fit the window, keep aspect ratio
    size = (int(fw * scale), int(fh * scale))
    surf = pygame.transform.smoothscale(surf, size)
    screen.blit(surf, surf.get_rect(center=(w // 2, h // 2)))
    if age > 1.0:
        text = font.render(f"NO SIGNAL - last frame {age:.0f}s ago", True, (255, 120, 100))
        rect = text.get_rect(center=(w // 2, 80))
        panel(screen, rect.inflate(20, 10))
        screen.blit(text, rect)


def draw_bars(screen, font, left, right, tool):
    w, h = screen.get_size()
    bar_h, gap = 90, 56
    x0 = w - 3 * gap - 10
    mid = h - bar_h // 2 - 40
    panel(screen, pygame.Rect(x0 - 12, mid - bar_h // 2 - 10, 3 * gap + 16, bar_h + 44))
    for i, (label, v) in enumerate((("L", left), ("R", right), ("Tool", tool))):
        x = x0 + i * gap
        pygame.draw.rect(screen, (90, 90, 100), (x, mid - bar_h // 2, 30, bar_h), 1)
        bar = int(v * bar_h / 2)
        colour = (90, 200, 120) if v >= 0 else (220, 110, 90)
        if bar > 0:
            pygame.draw.rect(screen, colour, (x + 1, mid - bar, 28, bar))
        elif bar < 0:
            pygame.draw.rect(screen, colour, (x + 1, mid, 28, -bar))
        screen.blit(font.render(f"{label}", True, TEXT), (x, mid + bar_h // 2 + 6))


def draw(screen, font, big_font, cam, mode, left, right, tool, info_lines):
    screen.fill((18, 18, 22))
    draw_video(screen, font, cam)

    title, desc = ("TANK MODE", "left stick = left track, right stick = right track") if mode == "tank" \
        else ("STICK MODE", "left stick drives and steers")
    t, d = big_font.render(title, True, ACCENT), font.render(desc, True, TEXT)
    panel(screen, pygame.Rect(8, 8, max(t.get_width(), d.get_width()) + 20, 56))
    screen.blit(t, (18, 14))
    screen.blit(d, (18, 38))

    w, h = screen.get_size()
    lines = [font.render(line, True, DIM) for line in info_lines]
    box_h = 22 * len(lines) + 12
    panel(screen, pygame.Rect(8, h - box_h - 8, max(l.get_width() for l in lines) + 20, box_h))
    for i, line in enumerate(lines):
        screen.blit(line, (18, h - box_h + 22 * i))

    draw_bars(screen, font, left, right, tool)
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
    p.add_argument("--mode", choices=MODES, default="stick",
                   help="gamepad driving mode (switch live with Start/Options or M)")
    p.add_argument("--camera", metavar="URL",
                   help="phone camera, e.g. 192.168.1.50:8080 (IP Webcam app); '0' = local webcam")
    p.add_argument("--rotate", type=int, choices=(0, 90, 180, 270), default=0,
                   help="rotate the camera image clockwise")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)

    hub = None if args.no_hub else connect(args.mac or None)
    worker = MotorWorker(hub, args.invert_left, args.invert_right, args.swap)
    worker.start()

    cam = None
    if args.camera:
        from camera import Camera
        cam = Camera(args.camera, rotate=args.rotate)
        cam.start()

    pygame.init()
    sdl_controller.init()
    screen = pygame.display.set_mode((960, 720), pygame.RESIZABLE)
    pygame.display.set_caption("Boost MTR drive" + (" (no hub)" if hub is None else ""))
    font = pygame.font.SysFont(None, 22)
    big_font = pygame.font.SysFont(None, 24, bold=True)
    clock = pygame.time.Clock()

    pads = {}
    mode = args.mode
    show_info = True

    def toggle_mode():
        nonlocal mode
        mode = MODES[(MODES.index(mode) + 1) % len(MODES)]
        log.info("Gamepad mode: %s", mode)
    try:
        running = True
        while running:
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False
                elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_m:
                    toggle_mode()
                elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_h:
                    show_info = not show_info
                elif ev.type == pygame.CONTROLLERDEVICEADDED:
                    pad = sdl_controller.Controller(ev.device_index)
                    pads[pad.as_joystick().get_instance_id()] = pad
                    log.info("Gamepad connected: %s", pad.name)
                elif ev.type == pygame.CONTROLLERDEVICEREMOVED:
                    pad = pads.pop(ev.instance_id, None)
                    if pad:
                        log.info("Gamepad disconnected: %s", pad.name)
                elif ev.type == pygame.CONTROLLERBUTTONDOWN and ev.button == pygame.CONTROLLER_BUTTON_START:
                    toggle_mode()

            stop = pygame.key.get_pressed()[pygame.K_SPACE] or any(
                pad.get_button(pygame.CONTROLLER_BUTTON_B) for pad in pads.values())

            throttle, turn, tool, boost = read_keyboard()
            left, right = arcade_mix(throttle, turn)
            # gamepad wins if it's giving any input
            for pad in pads.values():
                pl, pr, pt, pb = read_pad(pad, mode)
                if pl or pr or pt:
                    left, right, tool, boost = pl, pr, pt, pb
                    break

            scale = 1.0 if boost else args.speed
            left, right, tool = left * scale, right * scale, tool * args.tool_speed
            if stop:
                left = right = tool = 0.0
            worker.set(left, right, tool)

            pad_names = ", ".join(p.name for p in pads.values()) or "none detected"
            first_pad = next(iter(pads.values()), None)
            cam_line = "Camera: off" if cam is None else \
                f"Camera: {cam.status}" + (f"  {cam.fps:.0f} fps" if cam.status == "ok" else "")
            status = [f"Hub: {'connected' if hub else 'not connected (--no-hub)'}", cam_line]
            help_lines = [
                f"Gamepad: {pad_names}",
                f"Sticks: {pad_readout(first_pad)}" if first_pad else "Sticks: -",
                "Keys: WASD/arrows drive, Shift fast, Q/E tool, Space stop",
                "M or Start/Options: switch mode   H: hide info   Esc: quit",
            ]
            draw(screen, font, big_font, cam, mode, left, right, tool,
                 status + help_lines if show_info else status)
            clock.tick(60)
    finally:
        if cam:
            cam.stop()
        worker.stop()
        worker.join(timeout=2)
        pygame.quit()
        if hub:
            hub.disconnect()


if __name__ == "__main__":
    main()
