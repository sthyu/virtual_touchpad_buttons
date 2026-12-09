"""
Tkinter UI for configuring Virtual Touchpad Buttons on startup and on demand
via a button, with detected touchpad & button measurements, interactive
drag-to-resize on the touchpad diagram, lightweight non-lagging UI loop, and persistent
user configuration storage.
"""

import json
import os
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import config
from virtual_buttons import validate_settings

SHIFT_MASK = 0x0001   # Tk event.state bit for Shift
EDGE_TOLERANCE_PX = 8
SNAP_DISTANCE_PX = 8
DIAGRAM_BASE_WIDTH = 440
DIAGRAM_BASE_HEIGHT = 144

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "user_config.json")


def save_saved_state():
    """Persist chosen config options to user_config.json so they preselect next time."""
    payload = {
        "BUTTON_LOCATION": config.BUTTON_LOCATION,
        "BUTTON_MODE": config.BUTTON_MODE,
        "MIDDLE_ZONE_BEHAVIOR": config.MIDDLE_ZONE_BEHAVIOR,
        "BLOCK_NON_VIRTUAL_CLICKS": bool(config.BLOCK_NON_VIRTUAL_CLICKS),
        "BUTTON_ZONE_HEIGHT": float(config.BUTTON_ZONE_HEIGHT),
        "SPLIT_LEFT_X": float(config.SPLIT_LEFT_X),
        "MIDDLE_ZONE_WIDTH": float(config.MIDDLE_ZONE_WIDTH),
        "RIGHT_SCROLL_WIDTH": float(getattr(config, "RIGHT_SCROLL_WIDTH", 1.2 / 20.5)),
        "SNAP_ENABLED": bool(getattr(config, "SNAP_ENABLED", True)),
        "TOUCHPAD_WIDTH_CM": float(config.TOUCHPAD_WIDTH_CM),
        "TOUCHPAD_HEIGHT_CM": float(config.TOUCHPAD_HEIGHT_CM),
        "TOUCHPAD_SIZE_DETECTED": bool(config.TOUCHPAD_SIZE_DETECTED),
    }
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
    except OSError:
        pass


def load_saved_state():
    """Load previously chosen config options into config module if present."""
    if not os.path.exists(STATE_FILE):
        return False
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False

    if not isinstance(data, dict):
        return False

    loc = data.get("BUTTON_LOCATION", config.BUTTON_LOCATION)
    mode = data.get("BUTTON_MODE", config.BUTTON_MODE)
    mid_beh = data.get("MIDDLE_ZONE_BEHAVIOR", config.MIDDLE_ZONE_BEHAVIOR)
    block = data.get("BLOCK_NON_VIRTUAL_CLICKS", config.BLOCK_NON_VIRTUAL_CLICKS)
    zh = data.get("BUTTON_ZONE_HEIGHT", config.BUTTON_ZONE_HEIGHT)
    sx = data.get("SPLIT_LEFT_X", config.SPLIT_LEFT_X)
    mw = data.get("MIDDLE_ZONE_WIDTH", config.MIDDLE_ZONE_WIDTH)
    rsw = data.get("RIGHT_SCROLL_WIDTH", getattr(config, "RIGHT_SCROLL_WIDTH", 1.2 / 20.5))

    saved_w = data.get("TOUCHPAD_WIDTH_CM")
    saved_h = data.get("TOUCHPAD_HEIGHT_CM")
    saved_detected = bool(data.get("TOUCHPAD_SIZE_DETECTED", False))
    if saved_w is not None and saved_h is not None:
        if config.size_is_plausible(saved_w, saved_h):
            config.set_touchpad_dimensions_cm(
                saved_w, saved_h,
                detected=saved_detected,
            )
        else:
            # A previously saved size came from a wrong unit guess. Ignore it,
            # and also ignore the zone widths saved against it (they were
            # fractions of the wrong size); the cm-based defaults are used.
            mw = None
            rsw = None

    config.MIDDLE_ZONE_BEHAVIOR = mid_beh
    config.BLOCK_NON_VIRTUAL_CLICKS = bool(block)
    config.SNAP_ENABLED = bool(data.get("SNAP_ENABLED", getattr(config, "SNAP_ENABLED", True)))
    config.apply_button_layout(
        location=loc,
        mode=mode,
        zone_height=zh,
        split_left_x=sx,
        middle_width=mw,
        right_scroll_width=rsw,
    )
    return True


class ConfigDialog(tk.Toplevel):
    """
    Configuration window with live touchpad & button measurements,
    interactive drag-to-resize on the touchpad diagram, and preselected saved options.
    """

    def __init__(self, master, on_apply=None, initial_setup=False, on_close=None):
        super().__init__(master)
        self.title("Virtual Touchpad Buttons — Configuration")
        self.resizable(True, True)
        self.minsize(280, 260)
        self.attributes("-topmost", True)

        self._on_apply = on_apply
        self._on_close = on_close
        self._initial_setup = initial_setup
        self.saved = False

        self.location_var = tk.StringVar(value=getattr(config, "BUTTON_LOCATION", "bottom"))
        self.mode_var = tk.StringVar(value=getattr(config, "BUTTON_MODE", "right_edge_scroll"))
        self.middle_behavior_var = tk.StringVar(
            value=getattr(config, "MIDDLE_ZONE_BEHAVIOR", "middle_click_and_scroll")
        )
        self.block_clicks_var = tk.BooleanVar(
            value=bool(getattr(config, "BLOCK_NON_VIRTUAL_CLICKS", True))
        )

        self._zone_height = float(getattr(config, "BUTTON_ZONE_HEIGHT", 0.15))
        self._split_x = float(getattr(config, "SPLIT_LEFT_X", 0.50))
        self._mid_width = float(getattr(config, "MIDDLE_ZONE_WIDTH", 1.0 / 20.5))
        self._right_scroll_width = float(getattr(config, "RIGHT_SCROLL_WIDTH", 1.2 / 20.5))

        self.snap_var = tk.BooleanVar(value=bool(getattr(config, "SNAP_ENABLED", True)))

        self._drag_target = None
        self._grab_offset = 0.0
        self._drag_mid_width = 0.0
        self._drag_fixed_left = 0.0
        self._drag_fixed_right = 0.0
        self._snap_msg = ""
        self._snap_center_line = False
        self._redraw_scheduled = False
        self._box_coords = (16, 12, DIAGRAM_BASE_WIDTH - 16, DIAGRAM_BASE_HEIGHT - 12)
        self._middle_radios = []
        self._wrapped_widgets = []

        self.location_var.trace_add("write", lambda *_: self._on_option_change())
        self.mode_var.trace_add("write", lambda *_: self._on_option_change())
        self.middle_behavior_var.trace_add("write", lambda *_: self._on_option_change())

        self._build_ui()
        self._sync_disabled_options()
        self._fit_to_screen()
        self._update_wrap_lengths(int(self._scroll_canvas.cget("width")))
        self._redraw_diagram()
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

    def _has_valid_size(self):
        pad_w_cm = float(getattr(config, "TOUCHPAD_WIDTH_CM", 0.0))
        pad_h_cm = float(getattr(config, "TOUCHPAD_HEIGHT_CM", 0.0))
        detected = bool(getattr(config, "TOUCHPAD_SIZE_DETECTED", False))
        if hasattr(config, "has_valid_touchpad_size"):
            return config.has_valid_touchpad_size(pad_w_cm, pad_h_cm, detected=detected)
        return detected and pad_w_cm >= 3.0 and pad_h_cm >= 3.0

    def _update_wrap_lengths(self, available_w):
        wrap = max(180, available_w - 48)
        for widget in self._wrapped_widgets:
            try:
                widget.configure(wraplength=wrap)
            except tk.TclError:
                pass

    def _fit_to_screen(self):
        self.update_idletasks()
        max_w = max(300, self.winfo_screenwidth() - 48)
        max_h = max(320, self.winfo_screenheight() - 64)

        bbox = self._scroll_canvas.bbox("all")
        content_w = bbox[2] if bbox else self.winfo_reqwidth()
        content_h = bbox[3] if bbox else self.winfo_reqheight()

        btn_h = self._btn_row.winfo_reqheight() + 18
        # Reserve space for scrollbars when needed.
        sb_pad = 24
        canvas_w = min(max(260, content_w), max_w - sb_pad)
        canvas_h = min(max(180, content_h), max(180, max_h - btn_h - sb_pad))

        self._scroll_canvas.configure(width=canvas_w, height=canvas_h)
        self.update_idletasks()
        win_w = min(self.winfo_reqwidth(), max_w)
        win_h = min(self.winfo_reqheight(), max_h)
        pos_x = max(0, (self.winfo_screenwidth() - win_w) // 2)
        pos_y = max(0, (self.winfo_screenheight() - win_h) // 2 - 8)
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")

    def _on_option_change(self):
        self._sync_disabled_options()
        self._schedule_redraw()

    def _sync_disabled_options(self):
        """Gray out options that are invalid for the currently selected mode."""
        is_middle_mode = self.mode_var.get() == "left_middle_right"
        target_state = "normal" if is_middle_mode else "disabled"
        for rb in self._middle_radios:
            rb.configure(state=target_state)

    def _build_ui(self):
        pad = {"padx": 8, "pady": 3}
        outer = ttk.Frame(self, padding=(8, 8, 8, 8))
        outer.pack(fill="both", expand=True)

        self._btn_row = ttk.Frame(outer)
        self._btn_row.pack(side="bottom", fill="x", pady=(6, 0))

        save_label = "Save & Start" if self._initial_setup else "Save & Apply"
        ttk.Button(self._btn_row, text=save_label, command=self._on_save).pack(side="right", padx=(6, 0))
        ttk.Button(self._btn_row, text="Cancel", command=self._on_cancel).pack(side="right")

        scroll_host = ttk.Frame(outer)
        scroll_host.pack(side="top", fill="both", expand=True)
        scroll_host.rowconfigure(0, weight=1)
        scroll_host.columnconfigure(0, weight=1)

        self._scroll_canvas = tk.Canvas(scroll_host, highlightthickness=0)
        v_scrollbar = ttk.Scrollbar(scroll_host, orient="vertical", command=self._scroll_canvas.yview)
        h_scrollbar = ttk.Scrollbar(scroll_host, orient="horizontal", command=self._scroll_canvas.xview)
        self._scroll_canvas.configure(
            yscrollcommand=v_scrollbar.set,
            xscrollcommand=h_scrollbar.set,
        )

        self._scroll_canvas.grid(row=0, column=0, sticky="nsew")
        v_scrollbar.grid(row=0, column=1, sticky="ns")
        h_scrollbar.grid(row=1, column=0, sticky="ew")

        container = ttk.Frame(self._scroll_canvas, padding=(2, 2, 6, 2))
        window_id = self._scroll_canvas.create_window((0, 0), window=container, anchor="nw")

        def _on_container_configure(_event):
            self._scroll_canvas.configure(scrollregion=self._scroll_canvas.bbox("all"))

        def _on_canvas_configure(event):
            bbox = self._scroll_canvas.bbox("all")
            req_w = bbox[2] if bbox else event.width
            self._scroll_canvas.itemconfigure(window_id, width=max(event.width, req_w))
            self._update_wrap_lengths(event.width)
            self._resize_diagram_to_width(event.width - 36)

        def _on_mousewheel(event):
            if not self.winfo_exists() or self.focus_get() is None:
                return
            if event.state & SHIFT_MASK:
                self._scroll_canvas.xview_scroll(int(-1 * (event.delta / 120)), "units")
            elif event.delta:
                self._scroll_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        container.bind("<Configure>", _on_container_configure)
        self._scroll_canvas.bind("<Configure>", _on_canvas_configure)
        self.bind("<MouseWheel>", _on_mousewheel, add="+")

        header = ttk.Label(
            container,
            text="Touchpad Configuration",
            font=("Segoe UI", 11, "bold"),
        )
        header.pack(anchor="w", pady=(0, 4))

        vis_frame = ttk.LabelFrame(
            container,
            text="Touchpad Diagram",
            padding=6,
        )
        vis_frame.pack(fill="x", **pad)

        self.canvas = tk.Canvas(
            vis_frame,
            width=DIAGRAM_BASE_WIDTH,
            height=DIAGRAM_BASE_HEIGHT,
            bg="#1e2229",
            highlightthickness=1,
            highlightbackground="#4a5568",
            cursor="hand2",
        )
        self.canvas.pack(fill="x")
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Motion>", self._on_canvas_motion)

        self.pad_size_label = ttk.Label(vis_frame, text="", font=("Segoe UI", 9, "bold"))
        self._wrapped_widgets.append(self.pad_size_label)
        if self._has_valid_size():
            self.pad_size_label.pack(anchor="w", pady=(4, 0))

        self.btn_size_label = ttk.Label(vis_frame, text="", font=("Segoe UI", 9))
        self.btn_size_label.pack(anchor="w", pady=(2 if not self._has_valid_size() else 1, 0))
        self._wrapped_widgets.append(self.btn_size_label)

        snap_cb = ttk.Checkbutton(
            vis_frame,
            text="Snap: keep buttons symmetrical when possible",
            variable=self.snap_var,
        )
        snap_cb.pack(anchor="w", pady=(4, 0))
        self._wrapped_widgets.append(snap_cb)

        help_lbl = ttk.Label(
            vis_frame,
            text=(
                "Drag the yellow line to change button height. Drag a divider to resize. "
                "In Middle Click mode, drag middle zone or Shift+drag its edge to resize."
            ),
            font=("Segoe UI", 8),
            foreground="#4a5568",
            justify="left",
        )
        help_lbl.pack(anchor="w", pady=(2, 0))
        self._wrapped_widgets.append(help_lbl)

        loc_frame = ttk.LabelFrame(container, text="1. Virtual Button Location", padding=6)
        loc_frame.pack(fill="x", **pad)

        for text, val in (("Bottom of touchpad", "bottom"), ("Top of touchpad", "top")):
            rb = ttk.Radiobutton(
                loc_frame,
                text=text,
                variable=self.location_var,
                value=val,
            )
            rb.pack(anchor="w")
            self._wrapped_widgets.append(rb)

        mode_frame = ttk.LabelFrame(container, text="2. Virtual Button Layout", padding=6)
        mode_frame.pack(fill="x", **pad)

        for text, val in (
            ("Left and Right click + Right scroll bar", "right_edge_scroll"),
            ("Left and Right click only", "left_right"),
            ("Left click, Middle click + Scroll wheel, and Right click", "left_middle_right"),
        ):
            rb = ttk.Radiobutton(
                mode_frame,
                text=text,
                variable=self.mode_var,
                value=val,
            )
            rb.pack(anchor="w")
            self._wrapped_widgets.append(rb)

        scroll_frame = ttk.LabelFrame(container, text="Middle Click Behavior", padding=6)
        scroll_frame.pack(fill="x", **pad)

        self._middle_radios = []
        for text, val in (
            ("Middle click + Scroll wheel", "middle_click_and_scroll"),
            ("Scroll wheel only", "scroll_wheel"),
            ("Middle click only", "middle_click"),
        ):
            rb = ttk.Radiobutton(
                scroll_frame,
                text=text,
                variable=self.middle_behavior_var,
                value=val,
            )
            rb.pack(anchor="w")
            self._middle_radios.append(rb)
            self._wrapped_widgets.append(rb)

        block_frame = ttk.LabelFrame(
            container,
            text="3. Use only Virtual buttons to click",
            padding=6,
        )
        block_frame.pack(fill="x", **pad)

        block_cb = ttk.Checkbutton(
            block_frame,
            text="Use only Virtual buttons to click (No other clicks will register)",
            variable=self.block_clicks_var,
        )
        block_cb.pack(anchor="w")
        self._wrapped_widgets.append(block_cb)

    def _resize_diagram_to_width(self, target_w):
        clamped_w = max(220, int(target_w))
        clamped_h = max(96, int(round(DIAGRAM_BASE_HEIGHT * (clamped_w / DIAGRAM_BASE_WIDTH))))
        if int(self.canvas.cget("width")) != clamped_w or int(self.canvas.cget("height")) != clamped_h:
            self.canvas.configure(width=clamped_w, height=clamped_h)
            self._schedule_redraw()

    def _schedule_redraw(self):
        if not self._redraw_scheduled:
            self._redraw_scheduled = True
            self.after(16, self._flush_redraw)

    def _flush_redraw(self):
        self._redraw_scheduled = False
        if self.winfo_exists():
            self._redraw_diagram()

    def _compute_zones_preview(self):
        loc = self.location_var.get()
        mode = self.mode_var.get()
        zh = max(0.05, min(0.50, self._zone_height))

        if loc == "top":
            y0, y1 = 0.0, zh
            sy0, sy1 = zh, 1.0
        else:
            y0, y1 = 1.0 - zh, 1.0
            sy0, sy1 = 0.0, 1.0 - zh

        if mode == "left_middle_right":
            mw = max(0.02, min(0.40, self._mid_width))
            center = max(mw / 2.0 + 0.10, min(1.0 - (mw / 2.0 + 0.10), self._split_x))
            mx0 = center - mw / 2.0
            mx1 = center + mw / 2.0
            return {
                "left": (0.0, mx0, y0, y1),
                "middle": (mx0, mx1, y0, y1),
                "right": (mx1, 1.0, y0, y1),
            }
        elif mode == "right_edge_scroll":
            sw = max(0.03, min(0.30, self._right_scroll_width))
            sx0 = 1.0 - sw
            sx = max(0.15, min(0.85, self._split_x))
            return {
                "left": (0.0, sx, y0, y1),
                "right": (sx, 1.0, y0, y1),
                "right_scroll": (sx0, 1.0, sy0, sy1),
            }
        else:
            sx = max(0.15, min(0.85, self._split_x))
            return {
                "left": (0.0, sx, y0, y1),
                "right": (sx, 1.0, y0, y1),
            }

    def _hit_test(self, event):
        """Return which draggable part is under the pointer (or None)."""
        bx0, by0, bx1, by1 = self._box_coords
        bw = bx1 - bx0
        bh = by1 - by0
        if bw <= 0 or bh <= 0:
            return None

        zones = self._compute_zones_preview()
        loc = self.location_var.get()
        mode = self.mode_var.get()
        shift = bool(event.state & SHIFT_MASK)
        tol = EDGE_TOLERANCE_PX

        edge_px = by0 + (zones["left"][3] * bh if loc == "top" else zones["left"][2] * bh)

        if mode == "left_middle_right":
            mx0 = bx0 + zones["middle"][0] * bw
            mx1 = bx0 + zones["middle"][1] * bw
            zy0 = by0 + zones["middle"][2] * bh
            zy1 = by0 + zones["middle"][3] * bh

            in_x = mx0 - tol <= event.x <= mx1 + tol
            in_body = in_x and (zy0 + 4) <= event.y <= (zy1 - 4)
        else:
            in_x = in_body = False

        if mode == "right_edge_scroll":
            rs_x0 = bx0 + zones["right_scroll"][0] * bw
            rs_y0 = by0 + zones["right_scroll"][2] * bh
            rs_y1 = by0 + zones["right_scroll"][3] * bh
            if abs(event.x - rs_x0) <= tol and rs_y0 <= event.y <= rs_y1:
                return "right_scroll_resize"

        if not in_body and abs(event.y - edge_px) <= tol and bx0 <= event.x <= bx1:
            return "height_edge"

        if mode == "left_middle_right":
            if in_x and (zy0 - tol) <= event.y <= (zy1 + tol):
                if shift:
                    if abs(event.x - mx0) <= abs(event.x - mx1):
                        return "mid_left_resize"
                    return "mid_right_resize"
                return "mid_slide"
        else:
            split_x = bx0 + zones["left"][1] * bw
            if abs(event.x - split_x) <= tol:
                return "split_x"

        return None

    def _on_canvas_motion(self, event):
        if self._drag_target:
            return
        target = self._hit_test(event)
        if target in ("mid_left_resize", "mid_right_resize", "right_scroll_resize"):
            cursor = "sb_h_double_arrow"
        elif target in ("mid_slide", "split_x"):
            cursor = "fleur"
        elif target == "height_edge":
            cursor = "sb_v_double_arrow"
        else:
            cursor = "hand2"
        if str(self.canvas.cget("cursor")) != cursor:
            self.canvas.config(cursor=cursor)

    def _on_canvas_press(self, event):
        bx0, _by0, bx1, _by1 = self._box_coords
        bw = bx1 - bx0
        if bw <= 0:
            return

        self._drag_target = self._hit_test(event)
        self._snap_msg = ""
        self._snap_center_line = False

        zones = self._compute_zones_preview()
        if self._drag_target in ("mid_slide", "mid_left_resize", "mid_right_resize"):
            m0, m1 = zones["middle"][0], zones["middle"][1]
            self._drag_mid_width = m1 - m0
            self._drag_fixed_left = m0
            self._drag_fixed_right = m1
            norm_x = (event.x - bx0) / bw
            self._grab_offset = norm_x - (m0 + m1) / 2.0

    def _snap_to(self, value, targets, lo, hi, threshold):
        if not self.snap_var.get():
            return value

        candidates = [
            (abs(value - t), t, label)
            for t, label in targets
            if lo <= t <= hi and abs(value - t) <= threshold
        ]
        if not candidates:
            return value

        candidates.sort(key=lambda c: c[0])
        best_t = candidates[0][1]
        labels = []
        for _dist, t, label in candidates:
            if abs(t - best_t) < 1e-4 and label not in labels:
                labels.append(label)

        self._snap_msg = "Snapped: " + "  /  ".join(labels)
        if any("symmetric" in label for label in labels):
            self._snap_center_line = True
        return best_t

    def _on_canvas_drag(self, event):
        if not self._drag_target:
            return

        bx0, by0, bx1, by1 = self._box_coords
        bw = bx1 - bx0
        bh = by1 - by0
        if bw <= 0 or bh <= 0:
            return

        loc = self.location_var.get()
        norm_x = (event.x - bx0) / bw
        threshold = SNAP_DISTANCE_PX / bw

        self._snap_msg = ""
        self._snap_center_line = False
        target = self._drag_target

        if target == "height_edge":
            norm_y = (event.y - by0) / bh
            if loc == "top":
                self._zone_height = max(0.05, min(0.50, norm_y))
            else:
                self._zone_height = max(0.05, min(0.50, 1.0 - norm_y))

        elif target == "right_scroll_resize":
            self._right_scroll_width = max(0.03, min(0.30, 1.0 - norm_x))

        elif target == "split_x":
            value = max(0.15, min(0.85, norm_x))
            value = self._snap_to(
                value, [(0.5, "Left = Right (symmetric)")], 0.15, 0.85, threshold
            )
            self._split_x = value

        elif target == "mid_slide":
            mw = self._drag_mid_width
            lo = mw / 2.0 + 0.10
            hi = 1.0 - lo
            center = max(lo, min(hi, norm_x - self._grab_offset))
            center = self._snap_to(
                center,
                [
                    (0.5, "Left = Right (symmetric)"),
                    (1.5 * mw, "Left = Middle"),
                    (1.0 - 1.5 * mw, "Right = Middle"),
                ],
                lo, hi, threshold,
            )
            self._split_x = center
            self._mid_width = mw

        elif target == "mid_left_resize":
            r = self._drag_fixed_right
            lo = max(0.10, r - 0.40)
            hi = r - 0.02
            new_left = max(lo, min(hi, norm_x))
            new_left = self._snap_to(
                new_left,
                [
                    (1.0 - r, "Left = Right (symmetric)"),
                    (r / 2.0, "Left = Middle"),
                    (2.0 * r - 1.0, "Middle = Right"),
                ],
                lo, hi, threshold,
            )
            self._mid_width = r - new_left
            self._split_x = (new_left + r) / 2.0

        elif target == "mid_right_resize":
            l = self._drag_fixed_left
            lo = l + 0.02
            hi = min(0.90, l + 0.40)
            new_right = max(lo, min(hi, norm_x))
            new_right = self._snap_to(
                new_right,
                [
                    (1.0 - l, "Left = Right (symmetric)"),
                    (2.0 * l, "Left = Middle"),
                    ((1.0 + l) / 2.0, "Middle = Right"),
                ],
                lo, hi, threshold,
            )
            self._mid_width = new_right - l
            self._split_x = (l + new_right) / 2.0

        self._schedule_redraw()

    def _on_canvas_release(self, _event):
        self._drag_target = None
        self._snap_msg = ""
        self._snap_center_line = False
        self._schedule_redraw()

    def _redraw_diagram(self):
        c = self.canvas
        c.delete("all")

        w = int(c["width"])
        h = int(c["height"])
        scale = min(w / DIAGRAM_BASE_WIDTH, h / DIAGRAM_BASE_HEIGHT)
        pad_x = max(8, int(round(12 * scale)))
        pad_y = max(8, int(round(12 * scale)))
        box_w = max(40, w - 2 * pad_x)
        box_h = max(40, h - 2 * pad_y)
        self._box_coords = (pad_x, pad_y, pad_x + box_w, pad_y + box_h)

        border_w = max(1, int(round(2 * scale)))
        zone_border_w = max(1, int(round(1 * scale)))
        pad_font_size = max(7, min(13, int(round(8 * scale))))
        btn_font_size = max(7, min(13, int(round(8 * scale))))
        mid_font_size = max(6, min(12, int(round(7 * scale))))

        c.create_rectangle(
            pad_x, pad_y, pad_x + box_w, pad_y + box_h,
            fill="#2d3748", outline="#a0aec0", width=border_w,
        )

        pad_w_cm = float(getattr(config, "TOUCHPAD_WIDTH_CM", 20.5))
        pad_h_cm = float(getattr(config, "TOUCHPAD_HEIGHT_CM", 12.5))
        detected = bool(getattr(config, "TOUCHPAD_SIZE_DETECTED", False))
        show_cm = self._has_valid_size()

        zones = self._compute_zones_preview()
        mode = self.mode_var.get()
        loc = self.location_var.get()

        ref_z = zones["left"]
        zy0 = pad_y + ref_z[2] * box_h
        zy1 = pad_y + ref_z[3] * box_h

        pointer_y = zy1 + (pad_y + box_h - zy1) / 2 if loc == "top" else pad_y + (zy0 - pad_y) / 2
        if show_cm:
            c.create_text(
                pad_x + box_w / 2, pointer_y,
                text=f"Touchpad ({pad_w_cm:.1f} × {pad_h_cm:.1f} cm)",
                fill="#cbd5e0", font=("Segoe UI", pad_font_size),
            )
        else:
            c.create_text(
                pad_x + box_w / 2, pointer_y,
                text="Touchpad",
                fill="#cbd5e0", font=("Segoe UI", pad_font_size),
            )

        lx0, lx1, ly0, ly1 = zones["left"]
        left_frac = lx1 - lx0
        btn_h_frac = ly1 - ly0
        left_cm = left_frac * pad_w_cm
        btn_h_cm = btn_h_frac * pad_h_cm
        c.create_rectangle(
            pad_x + lx0 * box_w, pad_y + ly0 * box_h,
            pad_x + lx1 * box_w, pad_y + ly1 * box_h,
            fill="#2b6cb0", outline="#90cdf4", width=zone_border_w,
        )
        left_tag = f"{left_cm:.1f}cm" if show_cm else f"{left_frac * 100:.0f}%"
        c.create_text(
            pad_x + ((lx0 + lx1) / 2) * box_w,
            pad_y + ((ly0 + ly1) / 2) * box_h,
            text=f"LEFT ({left_tag})", fill="white", font=("Segoe UI", btn_font_size, "bold"),
        )

        mid_text = ""
        if mode == "left_middle_right":
            mx0, mx1, my0, my1 = zones["middle"]
            mid_frac = mx1 - mx0
            mid_h_frac = my1 - my0
            mid_cm = mid_frac * pad_w_cm
            mid_h_cm = mid_h_frac * pad_h_cm
            c.create_rectangle(
                pad_x + mx0 * box_w, pad_y + my0 * box_h,
                pad_x + mx1 * box_w, pad_y + my1 * box_h,
                fill="#d69e2e", outline="#fefcbf", width=zone_border_w,
            )
            mid_tag = f"{mid_cm:.1f}cm" if show_cm else f"{mid_frac * 100:.0f}%"
            c.create_text(
                pad_x + ((mx0 + mx1) / 2) * box_w,
                pad_y + ((my0 + my1) / 2) * box_h,
                text=f"MID ({mid_tag})", fill="#1a202c", font=("Segoe UI", mid_font_size, "bold"),
            )
            if show_cm:
                mid_text = f" | Middle: {mid_cm:.2f} × {btn_h_cm:.2f} cm"
            else:
                mid_text = f" | Middle: {mid_frac * 100:.1f}% × {mid_h_frac * 100:.1f}%"

        rx0, rx1, ry0, ry1 = zones["right"]
        right_frac = rx1 - rx0
        right_cm = right_frac * pad_w_cm
        c.create_rectangle(
            pad_x + rx0 * box_w, pad_y + ry0 * box_h,
            pad_x + rx1 * box_w, pad_y + ry1 * box_h,
            fill="#2f855a", outline="#9ae6b4", width=zone_border_w,
        )
        right_tag = f"{right_cm:.1f}cm" if show_cm else f"{right_frac * 100:.0f}%"
        c.create_text(
            pad_x + ((rx0 + rx1) / 2) * box_w,
            pad_y + ((ry0 + ry1) / 2) * box_h,
            text=f"RIGHT ({right_tag})", fill="white", font=("Segoe UI", btn_font_size, "bold"),
        )

        scroll_text = ""
        if mode == "right_edge_scroll":
            sx0, sx1, sy0, sy1 = zones["right_scroll"]
            sw_frac = sx1 - sx0
            sh_frac = sy1 - sy0
            sw_cm = sw_frac * pad_w_cm
            sh_cm = sh_frac * pad_h_cm
            c.create_rectangle(
                pad_x + sx0 * box_w, pad_y + sy0 * box_h,
                pad_x + sx1 * box_w, pad_y + sy1 * box_h,
                fill="#4a5568", outline="#e2e8f0", width=zone_border_w,
            )
            c.create_text(
                pad_x + ((sx0 + sx1) / 2) * box_w,
                pad_y + ((sy0 + sy1) / 2) * box_h,
                text="SCROLL", fill="#f7fafc", font=("Segoe UI", mid_font_size, "bold"),
            )
            if show_cm:
                scroll_text = f" | Right Scroll: {sw_cm:.2f} × {sh_cm:.2f} cm"
            else:
                scroll_text = f" | Right Scroll: {sw_frac * 100:.1f}% × {sh_frac * 100:.1f}%"

        if self._snap_center_line:
            cx = pad_x + box_w / 2
            c.create_line(cx, pad_y, cx, pad_y + box_h, fill="#68d391", width=zone_border_w, dash=(3, 3))
        if self._snap_msg:
            c.create_text(
                pad_x + box_w / 2, max(6, pad_y // 2),
                text=self._snap_msg, fill="#68d391", font=("Segoe UI", pad_font_size, "bold"),
            )

        handle_y = zy1 if loc == "top" else zy0
        c.create_line(
            pad_x, handle_y, pad_x + box_w, handle_y,
            fill="#f6e05e", width=border_w, dash=(4, 2),
        )

        if show_cm:
            src_label = "Detected via HID" if detected else "Fallback default size"
            if not self.pad_size_label.winfo_manager():
                self.pad_size_label.pack(anchor="w", pady=(4, 0), before=self.btn_size_label)
            self.pad_size_label.config(
                text=f"Touchpad Size: {pad_w_cm:.2f} cm W × {pad_h_cm:.2f} cm H ({src_label})"
            )
            self.btn_size_label.config(
                text=(
                    f"Button Size: Left {left_cm:.2f} cm | Right {right_cm:.2f} cm"
                    f"{mid_text}{scroll_text} | Height {btn_h_cm:.2f} cm"
                )
            )
        else:
            if self.pad_size_label.winfo_manager():
                self.pad_size_label.pack_forget()
            self.btn_size_label.config(
                text=(
                    f"Button Size: Left {left_frac * 100:.1f}% | Right {right_frac * 100:.1f}%"
                    f"{mid_text}{scroll_text} | Height {btn_h_frac * 100:.1f}%"
                )
            )

    def _finish_close(self):
        if callable(self._on_close):
            self._on_close(self)
        self.destroy()

    def _on_save(self):
        loc = self.location_var.get()
        mode = self.mode_var.get()
        mid_behavior = self.middle_behavior_var.get()
        block = bool(self.block_clicks_var.get())

        config.MIDDLE_ZONE_BEHAVIOR = mid_behavior
        config.BLOCK_NON_VIRTUAL_CLICKS = block
        config.SNAP_ENABLED = bool(self.snap_var.get())
        config.apply_button_layout(
            location=loc,
            mode=mode,
            zone_height=self._zone_height,
            split_left_x=self._split_x,
            middle_width=self._mid_width,
            right_scroll_width=self._right_scroll_width,
        )

        try:
            validate_settings(config)
        except ValueError as err:
            messagebox.showerror("Invalid Configuration", str(err), parent=self)
            return

        save_saved_state()
        self.saved = True

        if callable(self._on_apply):
            self._on_apply()

        self._finish_close()

    def _on_cancel(self):
        self.saved = False
        self._finish_close()


def prompt_initial_config():
    """
    Show the configuration UI on initial setup before starting the driver.
    Preselects previously saved options if present.
    """
    load_saved_state()
    root = tk.Tk()
    root.withdraw()

    dialog = ConfigDialog(root, initial_setup=True)
    root.wait_window(dialog)
    saved = dialog.saved
    root.destroy()
    return saved


class ConfigButtonController:
    """
    Runs a lightweight floating "Config" button window in a daemon thread with
    low overhead so it never causes system lag.
    """

    def __init__(self, on_config_changed=None, on_quit=None):
        self._on_config_changed = on_config_changed
        self._on_quit = on_quit
        self._thread = None
        self._root = None
        self._dialog = None
        self._stop_event = threading.Event()

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run_ui, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._root is not None:
            try:
                self._root.after(0, self._root.quit)
            except Exception:
                pass

    def open_menu(self):
        if self._root is not None:
            try:
                self._root.after(0, self._show_dialog)
            except Exception:
                pass

    def _run_ui(self):
        load_saved_state()
        root = tk.Tk()
        self._root = root
        root.title("Touchpad Controls")
        root.attributes("-topmost", True)
        root.resizable(False, False)

        frame = ttk.Frame(root, padding=8)
        frame.pack()

        ttk.Button(frame, text="Config", command=self._show_dialog).pack(side="left", padx=(0, 6))
        if callable(self._on_quit):
            ttk.Button(frame, text="Quit", command=self._on_quit).pack(side="left")

        root.protocol("WM_DELETE_WINDOW", self._show_dialog)

        def _poll_stop():
            if self._stop_event.is_set():
                try:
                    root.destroy()
                except Exception:
                    pass
                return
            root.after(250, _poll_stop)

        root.after(250, _poll_stop)
        root.mainloop()

    def _on_dialog_closed(self, dialog):
        if self._dialog is dialog:
            self._dialog = None

    def _show_dialog(self):
        if self._root is None:
            return
        if self._dialog is not None and self._dialog.winfo_exists():
            self._dialog._redraw_diagram()
            self._dialog.lift()
            self._dialog.focus_force()
            return

        self._dialog = ConfigDialog(
            self._root,
            on_apply=self._on_config_changed,
            initial_setup=False,
            on_close=self._on_dialog_closed,
        )