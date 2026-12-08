"""
Debug window (shown when main.py is run with --debug).

Draws the touchpad with the virtual button zones outlined, and plots every
finger currently touching the pad together with how the engine classified it.
Each classification has its own color. Read-only: it only calls
engine.snapshot() and never affects input handling.
"""

import threading
import tkinter as tk

import config
from virtual_buttons import (
    ROLE_DEAD,
    ROLE_DRAG,
    ROLE_LEFT,
    ROLE_MIDDLE,
    ROLE_PALM,
    ROLE_POINTER,
    ROLE_RIGHT,
    ROLE_SCROLL,
)

# classification -> (color, label)
ROLE_STYLE = {
    ROLE_LEFT: ("#4da3ff", "LEFT BUTTON"),
    ROLE_RIGHT: ("#ff5c5c", "RIGHT BUTTON"),
    ROLE_MIDDLE: ("#4cd964", "MIDDLE BUTTON"),
    ROLE_SCROLL: ("#ffb020", "SCROLL"),
    ROLE_POINTER: ("#f2f2f2", "POINTER"),
    ROLE_DRAG: ("#fff200", "CLICK + DRAG"),
    ROLE_DEAD: ("#b36bff", "DEAD (ignored)"),
    ROLE_PALM: ("#ff4fd8", "PALM (ignored)"),
}

BG = "#1b1b1f"
PAD_BG = "#26262c"
REFRESH_MS = 16
MARGIN = 16
LEGEND_H = 34


def _zones_to_draw():
    """(config zone dict, title, color) for the zones active in this mode."""
    mode = config.BUTTON_MODE
    zones = [
        (config.LEFT_BUTTON_ZONE, "Left", ROLE_STYLE[ROLE_LEFT][0]),
        (config.RIGHT_BUTTON_ZONE, "Right", ROLE_STYLE[ROLE_RIGHT][0]),
    ]
    if mode == "left_middle_right":
        behavior = config.MIDDLE_ZONE_BEHAVIOR
        title = "Scroll" if behavior == "scroll_wheel" else "Middle"
        color = ROLE_STYLE[ROLE_SCROLL if behavior == "scroll_wheel" else ROLE_MIDDLE][0]
        zones.append((config.MIDDLE_BUTTON_ZONE, title, color))
    elif mode == "right_edge_scroll":
        zones.append((config.RIGHT_SCROLL_ZONE, "Scroll", ROLE_STYLE[ROLE_SCROLL][0]))
    return zones


class DebugTouchpadWindow:
    def __init__(self, engine):
        self._engine = engine
        self._thread = None
        self._stop_event = threading.Event()
        self._root = None
        self._canvas = None
        self._last_signature = None

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        # The Tk thread notices this flag and closes its own window.
        self._stop_event.set()

    # ------------------------------------------------------------------ UI

    def _run(self):
        # All Tk objects are created and used only on this thread.
        root = tk.Tk()
        self._root = root
        root.title("Touchpad Debug View")
        root.configure(bg=BG)
        root.attributes("-topmost", True)

        aspect = config.TOUCHPAD_WIDTH_CM / max(config.TOUCHPAD_HEIGHT_CM, 0.1)
        width = 640
        height = int(width / aspect) + 2 * MARGIN + LEGEND_H
        root.geometry(f"{width}x{height}")
        root.minsize(360, 260)

        self._canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Configure>", lambda _e: self._force_redraw())

        root.after(REFRESH_MS, self._tick)
        try:
            root.mainloop()
        except Exception:
            pass

    def _force_redraw(self):
        self._last_signature = None

    def _tick(self):
        root = self._root
        if self._stop_event.is_set():
            try:
                root.destroy()
            except Exception:
                pass
            return

        try:
            fingers = sorted(self._engine.snapshot())
            zones = _zones_to_draw()
            size = (self._canvas.winfo_width(), self._canvas.winfo_height())
            signature = (
                tuple((i, round(x, 4), round(y, 4), r, s) for i, x, y, r, s in fingers),
                tuple(
                    (t, z["x_min"], z["x_max"], z["y_min"], z["y_max"])
                    for z, t, _c in zones
                ),
                config.TOUCHPAD_WIDTH_CM,
                config.TOUCHPAD_HEIGHT_CM,
                size,
            )
            if signature != self._last_signature:
                self._last_signature = signature
                self._draw(fingers, zones, size)
        except Exception:
            pass  # a debug view must never disturb anything else

        root.after(REFRESH_MS, self._tick)

    def _draw(self, fingers, zones, size):
        canvas = self._canvas
        canvas.delete("all")
        cw, ch = size
        if cw < 50 or ch < 50:
            return

        # Largest pad rectangle with the real touchpad aspect ratio.
        aspect = config.TOUCHPAD_WIDTH_CM / max(config.TOUCHPAD_HEIGHT_CM, 0.1)
        avail_w = cw - 2 * MARGIN
        avail_h = ch - 2 * MARGIN - LEGEND_H
        pad_w = min(avail_w, avail_h * aspect)
        pad_h = pad_w / aspect
        x0 = (cw - pad_w) / 2
        y0 = MARGIN + (avail_h - pad_h) / 2

        def px(nx):
            return x0 + nx * pad_w

        def py(ny):
            return y0 + ny * pad_h

        canvas.create_rectangle(x0, y0, x0 + pad_w, y0 + pad_h,
                                fill=PAD_BG, outline="#6a6a74", width=2)

        # Zone borders + names
        for zone, title, color in zones:
            zx0, zx1 = px(zone["x_min"]), px(zone["x_max"])
            zy0, zy1 = py(zone["y_min"]), py(zone["y_max"])
            canvas.create_rectangle(zx0, zy0, zx1, zy1, outline=color, width=2, dash=(6, 3))
            if zx1 - zx0 > 40 and zy1 - zy0 > 16:
                canvas.create_text((zx0 + zx1) / 2, (zy0 + zy1) / 2, text=title,
                                   fill=color, font=("Segoe UI", 10, "bold"),
                                   angle=0 if zx1 - zx0 >= zy1 - zy0 else 90)

        # Touches
        for finger_id, x, y, role, scrolling in fingers:
            color, label = ROLE_STYLE.get(role, ("#ffffff", role))
            if role == ROLE_MIDDLE and scrolling:
                label += " (scrolling)"
            cx, cy = px(x), py(y)
            r = 13
            if role == ROLE_DRAG:
                canvas.create_oval(cx - r - 8, cy - r - 8, cx + r + 8, cy + r + 8,
                                   outline=color, width=2, dash=(4, 3))
            canvas.create_oval(cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4,
                               outline=color, width=1)
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline="white")
            text = f"#{finger_id}  {label}  ({x:.3f}, {y:.3f})"
            near_right = cx > x0 + pad_w * 0.6
            near_top = cy < y0 + 30
            canvas.create_text(
                cx + (-r - 8 if near_right else r + 8),
                cy + (18 if near_top else 0),
                text=text, fill=color, font=("Segoe UI", 10, "bold"),
                anchor="e" if near_right else "w",
            )

        if not fingers:
            canvas.create_text(x0 + pad_w / 2, y0 + pad_h / 2, text="Touch the touchpad",
                               fill="#6a6a74", font=("Segoe UI", 12))

        # Legend
        lx = MARGIN
        ly = ch - LEGEND_H / 2 - 4
        for role in (ROLE_POINTER, ROLE_DRAG, ROLE_LEFT, ROLE_RIGHT, ROLE_MIDDLE,
                     ROLE_SCROLL, ROLE_DEAD, ROLE_PALM):
            color, label = ROLE_STYLE[role]
            canvas.create_oval(lx, ly - 5, lx + 10, ly + 5, fill=color, outline="")
            item = canvas.create_text(lx + 14, ly, text=label, fill="#cfcfd6",
                                      font=("Segoe UI", 8), anchor="w")
            bbox = canvas.bbox(item)
            lx = bbox[2] + 12
