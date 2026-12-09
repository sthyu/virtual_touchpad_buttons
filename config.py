# Button zones use normalized touchpad coordinates:
# (0, 0) = top-left, (1, 1) = bottom-right.
#
# A finger that LANDS inside a zone becomes a button for as long as it stays
# on the pad (even if it slides out). A zone never moves the pointer.
# The left edge of a zone is inclusive and the right edge is exclusive
# (except at 1.0), so the two zones can never both claim the same touch.
# The zones must not overlap.

# "bottom" or "top"
BUTTON_LOCATION = "bottom"

# "left_right", "left_middle_right", or "right_edge_scroll"
BUTTON_MODE = "right_edge_scroll"

# Middle zone behavior when BUTTON_MODE == "left_middle_right":
#   "middle_click"            -> acts as middle mouse button press/release
#   "scroll_wheel"            -> vertical/horizontal scroll wheel while finger is down
#   "middle_click_and_scroll" -> middle click on quick tap; scrolls (without clicking) on swipe
MIDDLE_ZONE_BEHAVIOR = "middle_click_and_scroll"

# Detected or fallback physical touchpad size in cm (updated automatically by driver
# when a Precision Touchpad exposes physical dimensions).
TOUCHPAD_WIDTH_CM = 20.5
TOUCHPAD_HEIGHT_CM = 12.5
TOUCHPAD_SIZE_DETECTED = False
MIN_TOUCHPAD_SIZE_CM = 3.0

# Target middle zone width and right-edge scroll bar width in cm
MIDDLE_ZONE_WIDTH_CM = 1.0
RIGHT_SCROLL_WIDTH_CM = 1.2

# Normalized zone height, split positions, and right-edge scroll width
BUTTON_ZONE_HEIGHT = 0.15
SPLIT_LEFT_X = 0.50
MIDDLE_ZONE_WIDTH = MIDDLE_ZONE_WIDTH_CM / TOUCHPAD_WIDTH_CM
RIGHT_SCROLL_WIDTH = min(0.30, max(0.03, RIGHT_SCROLL_WIDTH_CM / TOUCHPAD_WIDTH_CM))
# True once the user has chosen their own width (saved/resized in the UI).
MIDDLE_ZONE_WIDTH_USER_SET = False
RIGHT_SCROLL_WIDTH_USER_SET = False

# Scroll wheel sensitivity and responsiveness (lower units = less sensitive)
SCROLL_WHEEL_UNITS_PER_FULL_PAD_Y = 2400
SCROLL_WHEEL_UNITS_PER_FULL_PAD_X = 2400
SCROLL_DEADZONE = 0.0005

# How far (fraction of the pad) a finger in middle_click_and_scroll must travel
# before it counts as a scroll swipe instead of a middle-click tap. Dedicated
# scroll zones scroll immediately on movement.
SCROLL_DRAG_THRESHOLD = 0.002

# Wheel notches (1 notch = 120 units, like a physical wheel) sent per touchpad
# report at most. Keeps scrolling instant while guaranteeing it stops the moment
# the finger stops or lifts, and never floods the system with input.
SCROLL_MAX_NOTCHES_PER_REPORT = 3

# Allow sideways scrolling when the finger clearly moves horizontally.
SCROLL_HORIZONTAL_ENABLED = True

# Config window: snap button edges so buttons come out equal / symmetric.
SNAP_ENABLED = True

LEFT_BUTTON_ZONE = {
    "x_min": 0.00,
    "x_max": 0.50,
    "y_min": 0.85,
    "y_max": 1.00,
}

MIDDLE_BUTTON_ZONE = {
    "x_min": 0.50 - (MIDDLE_ZONE_WIDTH / 2.0),
    "x_max": 0.50 + (MIDDLE_ZONE_WIDTH / 2.0),
    "y_min": 0.85,
    "y_max": 1.00,
}

RIGHT_BUTTON_ZONE = {
    "x_min": 0.50,
    "x_max": 1.00,
    "y_min": 0.85,
    "y_max": 1.00,
}

RIGHT_SCROLL_ZONE = {
    "x_min": round(1.0 - RIGHT_SCROLL_WIDTH, 4),
    "x_max": 1.00,
    "y_min": 0.00,
    "y_max": 0.85,
}

SCROLL_WHEEL_ZONE = {
    "x_min": RIGHT_SCROLL_ZONE["x_min"],
    "x_max": RIGHT_SCROLL_ZONE["x_max"],
    "y_min": RIGHT_SCROLL_ZONE["y_min"],
    "y_max": RIGHT_SCROLL_ZONE["y_max"],
}


# ---------------------------------------------------------------------------
# Touchpad size sanity checks / unit resolution
# ---------------------------------------------------------------------------
# Some touchpads report their physical size in inches, some in cm, some in mm,
# and some label one unit while using another. The declared unit is trusted
# only if it gives a believable touchpad; otherwise the other units are tried.
PLAUSIBLE_PAD_WIDTH_CM = (6.0, 30.0)
PLAUSIBLE_PAD_HEIGHT_CM = (4.0, 20.0)
PLAUSIBLE_PAD_ASPECT = (1.0, 2.6)

# Optional manual override (width_cm, height_cm), e.g. (10.2, 6.6). Wins over
# detection. Leave as None to auto-detect.
TOUCHPAD_SIZE_OVERRIDE_CM = None


def has_valid_touchpad_size(width_cm=None, height_cm=None, detected=None):
    """Return True only when a size was detected and is at least 3cm x 3cm."""
    is_detected = TOUCHPAD_SIZE_DETECTED if detected is None else bool(detected)
    if not is_detected:
        return False

    w_val = TOUCHPAD_WIDTH_CM if width_cm is None else width_cm
    h_val = TOUCHPAD_HEIGHT_CM if height_cm is None else height_cm
    min_size = float(globals().get("MIN_TOUCHPAD_SIZE_CM", 3.0))

    try:
        w = float(w_val)
        h = float(h_val)
    except (TypeError, ValueError):
        return False

    return w >= min_size and h >= min_size


def size_is_plausible(width_cm, height_cm):
    try:
        w = float(width_cm)
        h = float(height_cm)
    except (TypeError, ValueError):
        return False
    if h <= 0:
        return False
    return (
        PLAUSIBLE_PAD_WIDTH_CM[0] <= w <= PLAUSIBLE_PAD_WIDTH_CM[1]
        and PLAUSIBLE_PAD_HEIGHT_CM[0] <= h <= PLAUSIBLE_PAD_HEIGHT_CM[1]
        and PLAUSIBLE_PAD_ASPECT[0] <= w / h <= PLAUSIBLE_PAD_ASPECT[1]
    )


def resolve_touchpad_size_cm(width_value, height_value, declared_cm_per_unit=1.0):
    """
    width_value / height_value: physical span already multiplied by the HID unit
    exponent, but still in the device's own (declared) unit.
    declared_cm_per_unit: 1.0 if the device says centimeters, 2.54 for inches.

    Returns (width_cm, height_cm, description) or None if no unit gives a
    plausible touchpad.
    """
    candidates = [("declared unit", declared_cm_per_unit)]
    for label, factor in (
        ("inches", 2.54),
        ("centimeters", 1.0),
        ("millimeters", 0.1),
        ("1/100 inch", 0.0254),
        ("decimeters", 10.0),
    ):
        if all(abs(factor - f) > 1e-9 for _l, f in candidates):
            candidates.append((label, factor))

    for label, factor in candidates:
        w = width_value * factor
        h = height_value * factor
        if size_is_plausible(w, h):
            return round(w, 2), round(h, 2), label
    return None


def set_touchpad_dimensions_cm(width_cm, height_cm, detected=True):
    """Store detected physical touchpad dimensions in cm and refresh layout."""
    global TOUCHPAD_WIDTH_CM, TOUCHPAD_HEIGHT_CM, TOUCHPAD_SIZE_DETECTED
    global MIDDLE_ZONE_WIDTH, RIGHT_SCROLL_WIDTH

    old_w = TOUCHPAD_WIDTH_CM
    w = float(width_cm)
    h = float(height_cm)
    if w > 0:
        TOUCHPAD_WIDTH_CM = round(w, 2)
    if h > 0:
        TOUCHPAD_HEIGHT_CM = round(h, 2)
    TOUCHPAD_SIZE_DETECTED = bool(detected)

    # Widths the user chose are stored as a fraction of the pad. When the pad
    # width changes (e.g. a wrong size is corrected), keep the same physical
    # width in cm instead of the same fraction.
    if old_w > 0 and TOUCHPAD_WIDTH_CM > 0 and abs(old_w - TOUCHPAD_WIDTH_CM) > 1e-6:
        ratio = old_w / TOUCHPAD_WIDTH_CM
        if MIDDLE_ZONE_WIDTH_USER_SET:
            MIDDLE_ZONE_WIDTH = min(0.40, max(0.02, MIDDLE_ZONE_WIDTH * ratio))
        if RIGHT_SCROLL_WIDTH_USER_SET:
            RIGHT_SCROLL_WIDTH = min(0.30, max(0.03, RIGHT_SCROLL_WIDTH * ratio))

    if not MIDDLE_ZONE_WIDTH_USER_SET:
        MIDDLE_ZONE_WIDTH = min(0.40, max(0.02, MIDDLE_ZONE_WIDTH_CM / TOUCHPAD_WIDTH_CM))
    if not RIGHT_SCROLL_WIDTH_USER_SET:
        RIGHT_SCROLL_WIDTH = min(0.30, max(0.03, RIGHT_SCROLL_WIDTH_CM / TOUCHPAD_WIDTH_CM))
    apply_button_layout()


def apply_button_layout(
    location=None,
    mode=None,
    zone_height=None,
    split_left_x=None,
    middle_width=None,
    right_scroll_width=None,
):
    """Update button zones and scroll zones."""
    global BUTTON_LOCATION, BUTTON_MODE, BUTTON_ZONE_HEIGHT, SPLIT_LEFT_X
    global MIDDLE_ZONE_WIDTH, RIGHT_SCROLL_WIDTH
    global MIDDLE_ZONE_WIDTH_USER_SET, RIGHT_SCROLL_WIDTH_USER_SET

    if middle_width is not None:
        MIDDLE_ZONE_WIDTH_USER_SET = True
    if right_scroll_width is not None:
        RIGHT_SCROLL_WIDTH_USER_SET = True

    loc = (BUTTON_LOCATION if location is None else location).lower()
    m = (BUTTON_MODE if mode is None else mode).lower()

    if loc not in ("bottom", "top"):
        raise ValueError("BUTTON_LOCATION must be 'bottom' or 'top'.")
    if m not in ("left_right", "left_middle_right", "right_edge_scroll"):
        raise ValueError(
            "BUTTON_MODE must be 'left_right', 'left_middle_right', or 'right_edge_scroll'."
        )

    zh = BUTTON_ZONE_HEIGHT if zone_height is None else float(zone_height)
    zh = max(0.05, min(0.50, zh))

    if loc == "top":
        y_min, y_max = 0.0, round(zh, 4)
        scroll_y_min, scroll_y_max = round(zh, 4), 1.0
    else:
        y_min, y_max = round(1.0 - zh, 4), 1.0
        scroll_y_min, scroll_y_max = 0.0, round(1.0 - zh, 4)

    sw = RIGHT_SCROLL_WIDTH if right_scroll_width is None else float(right_scroll_width)
    sw = max(0.03, min(0.30, sw))
    scroll_x0 = round(1.0 - sw, 4)

    if m == "left_middle_right":
        mw = MIDDLE_ZONE_WIDTH if middle_width is None else float(middle_width)
        mw = max(0.02, min(0.40, mw))
        center = 0.50 if split_left_x is None else float(split_left_x)
        center = max(mw / 2.0 + 0.10, min(1.0 - (mw / 2.0 + 0.10), center))
        mid_x0 = round(center - mw / 2.0, 4)
        mid_x1 = round(center + mw / 2.0, 4)

        LEFT_BUTTON_ZONE.update({"x_min": 0.0, "x_max": mid_x0, "y_min": y_min, "y_max": y_max})
        MIDDLE_BUTTON_ZONE.update({"x_min": mid_x0, "x_max": mid_x1, "y_min": y_min, "y_max": y_max})
        RIGHT_BUTTON_ZONE.update({"x_min": mid_x1, "x_max": 1.0, "y_min": y_min, "y_max": y_max})
        SCROLL_WHEEL_ZONE.update(dict(MIDDLE_BUTTON_ZONE))
        MIDDLE_ZONE_WIDTH = mw
        SPLIT_LEFT_X = center
    elif m == "right_edge_scroll":
        sx = SPLIT_LEFT_X if split_left_x is None else float(split_left_x)
        sx = max(0.15, min(0.85, sx))
        sx_r = round(sx, 4)

        # Left and right click buttons span the full touchpad width along the button bar.
        LEFT_BUTTON_ZONE.update({"x_min": 0.0, "x_max": sx_r, "y_min": y_min, "y_max": y_max})
        RIGHT_BUTTON_ZONE.update({"x_min": sx_r, "x_max": 1.0, "y_min": y_min, "y_max": y_max})
        RIGHT_SCROLL_ZONE.update({
            "x_min": scroll_x0,
            "x_max": 1.0,
            "y_min": scroll_y_min,
            "y_max": scroll_y_max,
        })
        SCROLL_WHEEL_ZONE.update(dict(RIGHT_SCROLL_ZONE))
        RIGHT_SCROLL_WIDTH = sw
        SPLIT_LEFT_X = sx_r
    else:
        sx = SPLIT_LEFT_X if split_left_x is None else float(split_left_x)
        sx = max(0.15, min(0.85, sx))
        sx_r = round(sx, 4)

        LEFT_BUTTON_ZONE.update({"x_min": 0.0, "x_max": sx_r, "y_min": y_min, "y_max": y_max})
        RIGHT_BUTTON_ZONE.update({"x_min": sx_r, "x_max": 1.0, "y_min": y_min, "y_max": y_max})
        SPLIT_LEFT_X = sx_r

    BUTTON_LOCATION = loc
    BUTTON_MODE = m
    BUTTON_ZONE_HEIGHT = round(zh, 4)


apply_button_layout(BUTTON_LOCATION, BUTTON_MODE)

# If True, one finger outside the button zones moves the pointer
# (Windows does this natively while no virtual button is held).
# If False, pointer movement requires a second finger.
MOVE_POINTER_WITH_ONE_FINGER = True

# Mouse movement sensitivity (used while a virtual button is held, when this
# program drives the pointer itself, e.g. during left-click + drag).
MOUSE_PIXELS_PER_FULL_PAD_X = 1200
MOUSE_PIXELS_PER_FULL_PAD_Y = 800

POINTER_SENSITIVITY = 1.0

# Ignore very small movements. Slow movement is NOT lost: it accumulates
# until it exceeds this threshold.
MOVEMENT_DEADZONE = 0.001

# A single report that jumps further than this (fraction of the pad) is
# treated as a glitch / contact-ID reuse and does not move the pointer.
MAX_STEP_PER_REPORT = 0.35

# Ignore contacts that the touchpad flags as palms (HID "Confidence" = 0).
IGNORE_PALM_CONTACTS = True

# Minimum time a virtual button stays down, so very quick taps still register
# as real clicks in applications that miss ultra-short presses.
MIN_CLICK_HOLD_SECONDS = 0.030

# Swallow the touchpad's own native mouse input (movement, scrolling, physical
# clicks, tap-to-click) while a virtual button is active, so the zones do not
# also act as a normal trackpad. Requires a low-level mouse hook.
SUPPRESS_NATIVE_INPUT = True

# Native input is still swallowed this long after a button finger lifts, to
# catch Windows' own tap-to-click that fires on finger lift.
NATIVE_SUPPRESS_GRACE_SECONDS = 0.25

# Safety net: if the touchpad stops reporting for this long while fingers are
# considered down (device disabled, sleep, lock screen...), release every
# button so nothing stays stuck. Set to 0 to disable.
STALE_CONTACT_TIMEOUT_SECONDS = 3.0

# ---------------------------------------------------------------------------
# OPTIONAL: block every click that does not come from a virtual button
# ---------------------------------------------------------------------------
BLOCK_NON_VIRTUAL_CLICKS = True

# How long after a finger lifts clicks are still blocked (tap-to-click fires
# on lift). Only used when BLOCK_NON_VIRTUAL_CLICKS is True.
BLOCK_CLICK_GRACE_SECONDS = 0.30

# ---------------------------------------------------------------------------
# Troubleshooting for the virtual buttons
# ---------------------------------------------------------------------------
ALLOW_OTHER_INJECTED_INPUT = False
ACCEPT_LOW_CONFIDENCE_IN_BUTTON_ZONES = False
ZONE_TAP_CLICK_GUARD_SECONDS = 0.60
FRAME_TIMEOUT_SECONDS = 0.05
DEBUG = False
TRACE = False