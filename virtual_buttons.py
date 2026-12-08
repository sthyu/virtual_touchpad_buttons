"""
Platform-independent logic for the virtual touchpad buttons and optional
scroll wheel behavior.

Nothing in here touches Windows, so it can be unit-tested anywhere.
"""

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional


LEFT = "left"
MIDDLE = "middle"
RIGHT = "right"
ALL_BUTTONS = (LEFT, MIDDLE, RIGHT)

# One notch of a physical mouse wheel.
WHEEL_DELTA = 120

ROLE_LEFT = "left_button"
ROLE_MIDDLE = "middle_button"
ROLE_SCROLL = "scroll_wheel"
ROLE_RIGHT = "right_button"
ROLE_DEAD = "dead_zone"
ROLE_POINTER = "pointer"
ROLE_PALM = "palm"
# Debug-view only: the pointer finger while a virtual button is held down.
ROLE_DRAG = "click_drag"


DEFAULTS = {
    "BUTTON_LOCATION": "bottom",
    "BUTTON_MODE": "right_edge_scroll",
    "MIDDLE_ZONE_BEHAVIOR": "middle_click_and_scroll",
    "SCROLL_WHEEL_UNITS_PER_FULL_PAD_Y": 2400,
    "SCROLL_WHEEL_UNITS_PER_FULL_PAD_X": 2400,
    "SCROLL_DEADZONE": 0.0005,
    "SCROLL_DRAG_THRESHOLD": 0.002,
    "SCROLL_MAX_NOTCHES_PER_REPORT": 3,
    "SCROLL_HORIZONTAL_ENABLED": True,
    "LEFT_BUTTON_ZONE": {
        "x_min": 0.0,
        "x_max": 0.50,
        "y_min": 0.85,
        "y_max": 1.0,
    },
    "MIDDLE_BUTTON_ZONE": {
        "x_min": 0.4756,
        "x_max": 0.5244,
        "y_min": 0.85,
        "y_max": 1.0,
    },
    "RIGHT_BUTTON_ZONE": {
        "x_min": 0.50,
        "x_max": 1.0,
        "y_min": 0.85,
        "y_max": 1.0,
    },
    "RIGHT_SCROLL_ZONE": {
        "x_min": 0.9415,
        "x_max": 1.0,
        "y_min": 0.0,
        "y_max": 0.85,
    },
    "MOVE_POINTER_WITH_ONE_FINGER": True,
    "MOUSE_PIXELS_PER_FULL_PAD_X": 1200,
    "MOUSE_PIXELS_PER_FULL_PAD_Y": 800,
    "POINTER_SENSITIVITY": 1.0,
    "MOVEMENT_DEADZONE": 0.001,
    "MAX_STEP_PER_REPORT": 0.35,
    "IGNORE_PALM_CONTACTS": True,
    "MIN_CLICK_HOLD_SECONDS": 0.030,
    "SUPPRESS_NATIVE_INPUT": True,
    "NATIVE_SUPPRESS_GRACE_SECONDS": 0.25,
    "STALE_CONTACT_TIMEOUT_SECONDS": 3.0,
    "ZONE_TAP_CLICK_GUARD_SECONDS": 0.60,
    "FRAME_TIMEOUT_SECONDS": 0.05,
    "BLOCK_NON_VIRTUAL_CLICKS": False,
    "BLOCK_CLICK_GRACE_SECONDS": 0.30,
    "ALLOW_OTHER_INJECTED_INPUT": False,
    "ACCEPT_LOW_CONFIDENCE_IN_BUTTON_ZONES": False,
    "DEBUG": False,
}


@dataclass(frozen=True)
class Contact:
    """One finger as reported by the touchpad (coordinates normalized 0..1)."""

    id: int
    x: float
    y: float
    tip: bool = True
    confident: bool = True


def _setting(settings, name):
    return getattr(settings, name, DEFAULTS[name])


def _zones_overlap(a, b):
    return (
        min(a[1], b[1]) > max(a[0], b[0])
        and min(a[3], b[3]) > max(a[2], b[2])
    )


def validate_settings(settings):
    """Raise ValueError with a readable message if the configuration is bad."""
    mode = _setting(settings, "BUTTON_MODE")
    if mode not in ("left_right", "left_middle_right", "right_edge_scroll"):
        raise ValueError(
            "BUTTON_MODE must be 'left_right', 'left_middle_right', or 'right_edge_scroll'."
        )

    behavior = _setting(settings, "MIDDLE_ZONE_BEHAVIOR")
    if behavior not in ("middle_click", "scroll_wheel", "middle_click_and_scroll"):
        raise ValueError(
            "MIDDLE_ZONE_BEHAVIOR must be 'middle_click', 'scroll_wheel', or 'middle_click_and_scroll'."
        )

    zone_names = ["LEFT_BUTTON_ZONE", "RIGHT_BUTTON_ZONE"]
    if mode == "left_middle_right":
        zone_names.append("MIDDLE_BUTTON_ZONE")
    elif mode == "right_edge_scroll":
        zone_names.append("RIGHT_SCROLL_ZONE")

    zones = {}
    for name in zone_names:
        zone = _setting(settings, name)
        try:
            x0, x1, y0, y1 = (
                float(zone[key])
                for key in ("x_min", "x_max", "y_min", "y_max")
            )
        except (KeyError, TypeError, ValueError):
            raise ValueError(
                f"{name} must contain numeric x_min, x_max, y_min and y_max."
            ) from None

        if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
            raise ValueError(
                f"{name} must satisfy 0 <= min < max <= 1 on both axes."
            )

        zones[name] = (x0, x1, y0, y1)

    # In right_edge_scroll mode, left/right click buttons span full width along
    # the top/bottom bar while RIGHT_SCROLL_ZONE sits along the right edge above/below.
    if mode != "right_edge_scroll":
        zone_list = list(zones.items())
        for i in range(len(zone_list)):
            for j in range(i + 1, len(zone_list)):
                n1, z1 = zone_list[i]
                n2, z2 = zone_list[j]
                if _zones_overlap(z1, z2):
                    raise ValueError(f"{n1} and {n2} must not overlap.")
    else:
        for btn_name in ("LEFT_BUTTON_ZONE", "RIGHT_BUTTON_ZONE"):
            if _zones_overlap(zones[btn_name], zones["RIGHT_SCROLL_ZONE"]):
                raise ValueError(f"{btn_name} and RIGHT_SCROLL_ZONE must not overlap.")

    for name in (
        "MOUSE_PIXELS_PER_FULL_PAD_X",
        "MOUSE_PIXELS_PER_FULL_PAD_Y",
        "POINTER_SENSITIVITY",
        "MAX_STEP_PER_REPORT",
        "SCROLL_WHEEL_UNITS_PER_FULL_PAD_Y",
        "SCROLL_WHEEL_UNITS_PER_FULL_PAD_X",
        "SCROLL_MAX_NOTCHES_PER_REPORT",
    ):
        if not _setting(settings, name) > 0:
            raise ValueError(f"{name} must be greater than 0.")

    for name in (
        "MOVEMENT_DEADZONE",
        "SCROLL_DEADZONE",
        "SCROLL_DRAG_THRESHOLD",
        "MIN_CLICK_HOLD_SECONDS",
        "NATIVE_SUPPRESS_GRACE_SECONDS",
        "STALE_CONTACT_TIMEOUT_SECONDS",
        "BLOCK_CLICK_GRACE_SECONDS",
        "ZONE_TAP_CLICK_GUARD_SECONDS",
        "FRAME_TIMEOUT_SECONDS",
    ):
        if _setting(settings, name) < 0:
            raise ValueError(f"{name} must not be negative.")


def _in_range(value, low, high):
    if low <= value < high:
        return True
    return high >= 1.0 and low <= value <= high


def in_zone(x, y, zone):
    return (
        _in_range(x, zone["x_min"], zone["x_max"])
        and _in_range(y, zone["y_min"], zone["y_max"])
    )


class FrameAssembler:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 0.05,
    ):
        self._clock = clock
        self._timeout = timeout
        self._pending: List[Contact] = []
        self._remaining = 0
        self._started = 0.0

    def feed(self, count: int, slots: List[Contact]) -> Optional[List[Contact]]:
        now = self._clock()

        if self._remaining > 0 and now - self._started > self._timeout:
            self._pending = []
            self._remaining = 0

        if count > 0:
            self._started = now
            self._pending = []
            self._remaining = count
        elif self._remaining == 0:
            return []

        take = min(self._remaining, len(slots))
        if take == 0:
            return None

        self._pending.extend(slot for slot in slots[:take] if slot.tip)
        self._remaining -= take

        if self._remaining > 0:
            return None

        frame, self._pending = self._pending, []
        return frame


class _Finger:
    __slots__ = (
        "role",
        "x",
        "y",
        "start_x",
        "start_y",
        "rem_x",
        "rem_y",
        "scroll_rem_x",
        "scroll_rem_y",
        "scrolling",
        "cur_x",
        "cur_y",
    )

    def __init__(self, role, x, y):
        self.role = role
        self.x = x
        self.y = y
        # Latest raw position reported by the pad (for the debug view only;
        # x / y above are the movement-tracking position and may lag behind).
        self.cur_x = x
        self.cur_y = y
        self.start_x = x
        self.start_y = y
        self.rem_x = 0.0
        self.rem_y = 0.0
        self.scroll_rem_x = 0.0
        self.scroll_rem_y = 0.0
        self.scrolling = False


class VirtualButtonEngine:
    """Turns frames of touch contacts into mouse button, movement, and scroll calls."""

    def __init__(
        self,
        mouse,
        settings=None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if settings is None:
            import config as settings

        validate_settings(settings)

        self._mouse = mouse
        self._cfg = settings
        self._clock = clock
        self._lock = threading.RLock()

        self._fingers: Dict[int, _Finger] = {}
        self._button_finger = {LEFT: None, MIDDLE: None, RIGHT: None}
        self._scroll_finger_id: Optional[int] = None
        self._down = {LEFT: False, MIDDLE: False, RIGHT: False}
        self._pressed_at = {LEFT: 0.0, MIDDLE: 0.0, RIGHT: 0.0}
        self._release_at = {LEFT: None, MIDDLE: None, RIGHT: None}

        self._pointer_id = None
        self._grace_until = 0.0
        self._touch_grace_until = 0.0
        self._click_guard_until = 0.0
        self._last_update = clock()

    def _s(self, name):
        return _setting(self._cfg, name)

    def _log(self, message):
        if self._s("DEBUG"):
            print(f"[{self._clock():10.3f}] {message}")

    @property
    def left_down(self):
        return self._down[LEFT]

    @property
    def middle_down(self):
        return self._down[MIDDLE]

    @property
    def right_down(self):
        return self._down[RIGHT]

    def _button_held(self):
        return (
            any(finger_id is not None for finger_id in self._button_finger.values())
            or self._scroll_finger_id is not None
        )

    def _active_fingers(self):
        return [
            finger
            for finger in self._fingers.values()
            if finger.role != ROLE_PALM
        ]

    def _state_suppression(self):
        if self._button_held():
            return True

        return (
            not self._s("MOVE_POINTER_WITH_ONE_FINGER")
            and len(self._active_fingers()) > 0
        )

    def native_suppressed(self, now=None):
        if not self._s("SUPPRESS_NATIVE_INPUT"):
            return False

        with self._lock:
            if now is None:
                now = self._clock()

            return (
                self._state_suppression()
                or any(self._down.values())
                or now < self._grace_until
            )

    def native_click_guarded(self, now=None):
        with self._lock:
            if now is None:
                now = self._clock()

            return now < self._click_guard_until

    def native_click_blocked(self, now=None):
        if not self._s("BLOCK_NON_VIRTUAL_CLICKS"):
            return False

        with self._lock:
            if now is None:
                now = self._clock()

            return (
                len(self._active_fingers()) > 0
                or now < self._touch_grace_until
            )

    def _press(self, button, now):
        if not self._down[button]:
            self._mouse.press(button)
            self._down[button] = True
            self._pressed_at[button] = now
            self._release_at[button] = None
            self._log(f"{button} button pressed")

    def _schedule_release(self, button, now):
        if not self._down[button]:
            return

        minimum_release_time = (
            self._pressed_at[button]
            + self._s("MIN_CLICK_HOLD_SECONDS")
        )
        self._release_at[button] = max(now, minimum_release_time)

    def _do_release(self, button):
        if self._down[button]:
            self._mouse.release(button)
            self._down[button] = False
            self._release_at[button] = None
            self._log(f"{button} button released")

    def _cancel_press_without_click(self, button):
        if self._down[button]:
            self._mouse.release(button)
            self._down[button] = False
            self._release_at[button] = None
            self._log(f"{button} button cancelled for swipe scroll")

    def _has_middle_zone(self):
        return self._s("BUTTON_MODE") == "left_middle_right"

    def _has_right_scroll_zone(self):
        return self._s("BUTTON_MODE") == "right_edge_scroll"

    def _classify(self, contact):
        has_mid = self._has_middle_zone()
        has_right_scroll = self._has_right_scroll_zone()

        if not contact.confident and self._s("IGNORE_PALM_CONTACTS"):
            in_a_zone = (
                in_zone(contact.x, contact.y, self._s("LEFT_BUTTON_ZONE"))
                or in_zone(contact.x, contact.y, self._s("RIGHT_BUTTON_ZONE"))
                or (
                    has_mid
                    and in_zone(contact.x, contact.y, self._s("MIDDLE_BUTTON_ZONE"))
                )
                or (
                    has_right_scroll
                    and in_zone(contact.x, contact.y, self._s("RIGHT_SCROLL_ZONE"))
                )
            )

            if not (
                in_a_zone
                and self._s("ACCEPT_LOW_CONFIDENCE_IN_BUTTON_ZONES")
            ):
                if in_a_zone:
                    self._log(
                        f"ignored low-confidence contact {contact.id} "
                        "in a button zone"
                    )
                return ROLE_PALM

        if has_right_scroll and in_zone(contact.x, contact.y, self._s("RIGHT_SCROLL_ZONE")):
            return ROLE_SCROLL if self._scroll_finger_id is None else ROLE_DEAD

        if has_mid and in_zone(contact.x, contact.y, self._s("MIDDLE_BUTTON_ZONE")):
            behavior = self._s("MIDDLE_ZONE_BEHAVIOR")
            if behavior == "scroll_wheel":
                return ROLE_SCROLL if self._scroll_finger_id is None else ROLE_DEAD
            return ROLE_MIDDLE if self._button_finger[MIDDLE] is None else ROLE_DEAD

        if in_zone(contact.x, contact.y, self._s("LEFT_BUTTON_ZONE")):
            return ROLE_LEFT if self._button_finger[LEFT] is None else ROLE_DEAD

        if in_zone(contact.x, contact.y, self._s("RIGHT_BUTTON_ZONE")):
            return ROLE_RIGHT if self._button_finger[RIGHT] is None else ROLE_DEAD

        return ROLE_POINTER

    def _finger_down(self, contact, now):
        role = self._classify(contact)
        self._fingers[contact.id] = _Finger(role, contact.x, contact.y)

        self._log(
            f"finger {contact.id} down at "
            f"({contact.x:.3f}, {contact.y:.3f}) -> {role}"
        )

        if role == ROLE_LEFT:
            self._button_finger[LEFT] = contact.id
            self._press(LEFT, now)
        elif role == ROLE_MIDDLE:
            self._button_finger[MIDDLE] = contact.id
            if self._s("MIDDLE_ZONE_BEHAVIOR") == "middle_click":
                self._press(MIDDLE, now)
        elif role == ROLE_SCROLL:
            self._scroll_finger_id = contact.id
            self._fingers[contact.id].scrolling = True
        elif role == ROLE_RIGHT:
            self._button_finger[RIGHT] = contact.id
            self._press(RIGHT, now)

    def _finger_up(self, finger_id, now):
        finger = self._fingers.pop(finger_id)
        was_scrolling = finger.scrolling
        finger.scrolling = False
        finger.scroll_rem_x = 0.0
        finger.scroll_rem_y = 0.0
        self._log(f"finger {finger_id} up ({finger.role})")

        if finger.role != ROLE_PALM:
            self._touch_grace_until = now + self._s("BLOCK_CLICK_GRACE_SECONDS")

        if finger.role == ROLE_SCROLL:
            if self._scroll_finger_id == finger_id:
                self._scroll_finger_id = None
            self._grace_until = now + self._s("NATIVE_SUPPRESS_GRACE_SECONDS")
        elif finger.role == ROLE_MIDDLE:
            if self._button_finger[MIDDLE] == finger_id:
                self._button_finger[MIDDLE] = None
            if self._scroll_finger_id == finger_id:
                self._scroll_finger_id = None
            behavior = self._s("MIDDLE_ZONE_BEHAVIOR")
            if not was_scrolling:
                if behavior == "middle_click_and_scroll":
                    self._press(MIDDLE, now)
                    self._schedule_release(MIDDLE, now)
                    self._click_guard_until = now + self._s("ZONE_TAP_CLICK_GUARD_SECONDS")
                elif behavior == "middle_click" and self._down[MIDDLE]:
                    self._schedule_release(MIDDLE, now)
                    self._click_guard_until = now + self._s("ZONE_TAP_CLICK_GUARD_SECONDS")
            self._grace_until = now + self._s("NATIVE_SUPPRESS_GRACE_SECONDS")
        elif finger.role in (ROLE_LEFT, ROLE_RIGHT):
            button = LEFT if finger.role == ROLE_LEFT else RIGHT
            self._button_finger[button] = None
            self._schedule_release(button, now)
            self._grace_until = now + self._s("NATIVE_SUPPRESS_GRACE_SECONDS")
            self._click_guard_until = now + self._s("ZONE_TAP_CLICK_GUARD_SECONDS")

        if self._pointer_id == finger_id:
            self._pointer_id = None

    def _choose_pointer(self):
        current = self._fingers.get(self._pointer_id)
        if current is not None and current.role == ROLE_POINTER:
            return

        self._pointer_id = next(
            (
                finger_id
                for finger_id, finger in self._fingers.items()
                if finger.role == ROLE_POINTER
            ),
            None,
        )

    def _should_drive_pointer(self):
        if self._pointer_id is None or not self._state_suppression():
            return False

        return self._button_held() or len(self._active_fingers()) >= 2

    def _move(self, finger, contact):
        dx = contact.x - finger.x
        dy = contact.y - finger.y

        if (
            abs(dx) > self._s("MAX_STEP_PER_REPORT")
            or abs(dy) > self._s("MAX_STEP_PER_REPORT")
        ):
            finger.x = contact.x
            finger.y = contact.y
            finger.rem_x = 0.0
            finger.rem_y = 0.0
            return

        deadzone = self._s("MOVEMENT_DEADZONE")
        if abs(dx) < deadzone and abs(dy) < deadzone:
            return

        sensitivity = self._s("POINTER_SENSITIVITY")
        px = dx * self._s("MOUSE_PIXELS_PER_FULL_PAD_X") * sensitivity + finger.rem_x
        py = dy * self._s("MOUSE_PIXELS_PER_FULL_PAD_Y") * sensitivity + finger.rem_y

        step_x = int(px)
        step_y = int(py)

        finger.rem_x = px - step_x
        finger.rem_y = py - step_y

        finger.x = contact.x
        finger.y = contact.y

        if step_x or step_y:
            self._mouse.move_by(step_x, step_y)

    def _emit_scroll(self, h_delta, v_delta):
        if (h_delta or v_delta) and hasattr(self._mouse, "scroll_by"):
            self._mouse.scroll_by(h_delta, v_delta)

    def _wheel_notches(self, units, remainder):
        if units * remainder < 0:
            remainder = 0.0

        total = units + remainder
        notches = int(total / WHEEL_DELTA)

        cap = max(1, int(self._s("SCROLL_MAX_NOTCHES_PER_REPORT")))
        notches = max(-cap, min(cap, notches))

        remainder = total - notches * WHEEL_DELTA
        if abs(remainder) >= WHEEL_DELTA:
            remainder = 0.0

        return notches, remainder

    def _process_scroll_finger(self, finger, contact):
        if not contact.tip:
            finger.scrolling = False
            finger.scroll_rem_x = 0.0
            finger.scroll_rem_y = 0.0
            return

        dx = contact.x - finger.x
        dy = contact.y - finger.y

        if (
            abs(dx) > self._s("MAX_STEP_PER_REPORT")
            or abs(dy) > self._s("MAX_STEP_PER_REPORT")
        ):
            finger.x = contact.x
            finger.y = contact.y
            finger.scroll_rem_x = 0.0
            finger.scroll_rem_y = 0.0
            return

        if finger.role == ROLE_SCROLL:
            finger.scrolling = True
        elif finger.role == ROLE_MIDDLE and not finger.scrolling:
            dist = math.hypot(contact.x - finger.start_x, contact.y - finger.start_y)
            if dist >= self._s("SCROLL_DRAG_THRESHOLD"):
                finger.scrolling = True
                self._cancel_press_without_click(MIDDLE)
            else:
                return

        deadzone = self._s("SCROLL_DEADZONE")
        if abs(dx) < deadzone and abs(dy) < deadzone:
            return

        horizontal = (
            self._s("SCROLL_HORIZONTAL_ENABLED")
            and abs(dx) > 2.0 * abs(dy)
        )

        h_notches = 0
        v_notches = 0

        if horizontal:
            finger.scroll_rem_y = 0.0
            h_notches, finger.scroll_rem_x = self._wheel_notches(
                dx * self._s("SCROLL_WHEEL_UNITS_PER_FULL_PAD_X"),
                finger.scroll_rem_x,
            )
        else:
            finger.scroll_rem_x = 0.0
            v_notches, finger.scroll_rem_y = self._wheel_notches(
                (-dy) * self._s("SCROLL_WHEEL_UNITS_PER_FULL_PAD_Y"),
                finger.scroll_rem_y,
            )

        finger.x = contact.x
        finger.y = contact.y

        if h_notches or v_notches:
            self._emit_scroll(h_notches * WHEEL_DELTA, v_notches * WHEEL_DELTA)

    def update(self, contacts: Iterable[Contact]):
        with self._lock:
            now = self._clock()
            self._last_update = now

            present = {
                contact.id: contact
                for contact in contacts
                if contact.tip
            }

            lifted = [
                finger_id
                for finger_id in self._fingers
                if finger_id not in present
            ]
            for finger_id in lifted:
                self._finger_up(finger_id, now)

            for finger_id, contact in present.items():
                if finger_id not in self._fingers:
                    self._finger_down(contact, now)

            self._choose_pointer()
            drive = self._should_drive_pointer()

            for finger_id, finger in self._fingers.items():
                contact = present[finger_id]
                finger.cur_x = contact.x
                finger.cur_y = contact.y

                if finger.role == ROLE_SCROLL:
                    self._process_scroll_finger(finger, contact)
                elif finger.role == ROLE_MIDDLE and self._s("MIDDLE_ZONE_BEHAVIOR") == "middle_click_and_scroll":
                    self._process_scroll_finger(finger, contact)
                elif drive and finger_id == self._pointer_id:
                    self._move(finger, contact)
                else:
                    finger.x = contact.x
                    finger.y = contact.y

    def snapshot(self):
        """Read-only view of the fingers currently on the pad, for the debug
        window: a list of (id, x, y, role, scrolling) tuples."""
        with self._lock:
            dragging = any(
                self._button_finger[b] is not None and self._down[b]
                for b in ALL_BUTTONS
            )
            return [
                (
                    finger_id,
                    f.cur_x,
                    f.cur_y,
                    ROLE_DRAG
                    if dragging
                    and f.role == ROLE_POINTER
                    and finger_id == self._pointer_id
                    else f.role,
                    f.scrolling,
                )
                for finger_id, f in self._fingers.items()
            ]

    def tick(self, now=None):
        with self._lock:
            if now is None:
                now = self._clock()

            for button in ALL_BUTTONS:
                release_at = self._release_at[button]
                if release_at is not None and now >= release_at:
                    self._do_release(button)

            timeout = self._s("STALE_CONTACT_TIMEOUT_SECONDS")
            if timeout > 0 and self._fingers and now - self._last_update > timeout:
                self._log("touchpad went silent; releasing everything")
                self.release_all()

    def release_all(self):
        with self._lock:
            for button in ALL_BUTTONS:
                self._do_release(button)
                self._release_at[button] = None

            for finger in self._fingers.values():
                finger.scrolling = False
                finger.scroll_rem_x = 0.0
                finger.scroll_rem_y = 0.0

            self._fingers.clear()
            self._button_finger = {LEFT: None, MIDDLE: None, RIGHT: None}
            self._scroll_finger_id = None
            self._pointer_id = None


class NativeInputFilter:
    def __init__(
        self,
        engine: VirtualButtonEngine,
        settings=None,
    ):
        if settings is None:
            import config as settings

        self._engine = engine
        self._cfg = settings
        self._swallowed = set()
        self._lock = threading.Lock()

    def should_swallow(
        self,
        kind,
        button=None,
        ours=False,
        injected=False,
        now=None,
    ):
        if ours:
            return False

        if injected and _setting(self._cfg, "ALLOW_OTHER_INJECTED_INPUT"):
            return False

        if kind == "up":
            with self._lock:
                if button in self._swallowed:
                    self._swallowed.discard(button)
                    return True
            return False

        if kind == "down":
            swallow = (
                self._engine.native_suppressed(now)
                or self._engine.native_click_blocked(now)
                or self._engine.native_click_guarded(now)
            )
            with self._lock:
                if swallow:
                    self._swallowed.add(button)
                    return True
                self._swallowed.discard(button)
                return False

        return self._engine.native_suppressed(now)