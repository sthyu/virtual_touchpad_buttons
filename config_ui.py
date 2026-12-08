"""
Tkinter UI for configuring Virtual Touchpad Buttons on startup and on demand
via a button, with detected touchpad & button measurements, interactive
drag-to-resize on the diagram, lightweight non-lagging UI loop, and persistent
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

    if "TOUCHPAD_WIDTH_CM" in data and "TOUCHPAD_HEIGHT_CM" in data:
        config.set_touchpad_dimensions_cm(
            data["TOUCHPAD_WIDTH_CM"],
            data["TOUCHPAD_HEIGHT_CM"],
            detected=bool(data.get("TOUCHPAD_SIZE_DETECTED", False)),
        )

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

    def __init__(self, master, on_apply=None, initial_setup=False):
        super().__init__(master)
        self.title("Virtual Touchpad Buttons — Configuration")
        self.resizable(False, False)
        self.attributes("-topmost", True)

        self._on_apply = on_apply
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
        self._box_coords = (16, 14, 424, 154)
        self._middle_radios = []

        self.location_var.trace_add("write", lambda *_: self._on_option_change())
        self.mode_var.trace_add("write", lambda *_: self._on_option_change())
        self.middle_behavior_var.trace_add("write", lambda *_: self._on_option_change())

        self._build_ui()
        self._sync_disabled_options()
        self._redraw_diagram()
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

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
        pad = {"padx": 12, "pady": 5}
        container = ttk.Frame(self, padding=12)
        container.pack(fill="both", expand=True)

        header = ttk.Label(
            container,
            text="Touchpad Configuration",
            font=("Segoe UI", 12, "bold"),
        )
        header.pack(anchor="w", pady=(0, 6))

        vis_frame = ttk.LabelFrame(
            container,
            text="Touchpad Diagram",
            padding=8,
        )
        vis_frame.pack(fill="x", **pad)

        self.canvas = tk.Canvas(
            vis_frame,
            width=440,
            height=168,
            bg="#1e2229",
            highlightthickness=1,
            highlightbackground="#4a5568",
            cursor="hand2",
        )
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Motion>", self._on_canvas_motion)

        self.pad_size_label = ttk.Label(vis_frame, text="", font=("Segoe UI", 9, "bold"))
        self.pad_size_label.pack(anchor="w", pady=(6, 0))

        self.btn_size_label = ttk.Label(vis_frame, text="", font=("Segoe UI", 9))
        self.btn_size_label.pack(anchor="w", pady=(2, 0))

        ttk.Checkbutton(
            vis_frame,
            text="Snap: keep buttons symmertrical when possible",
            variable=self.snap_var,
        ).pack(anchor="w", pady=(6, 0))

        ttk.Label(
            vis_frame,
            text=(
                "Drag the yellow line to change button height.\n"
                "Drag a divider to resize.\n"
                "When Middle Click button enabled, drag the middle button or Shift+drag its left/right edge to change middle button size."
            ),
            font=("Segoe UI", 8),
            foreground="#4a5568",
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

        loc_frame = ttk.LabelFrame(container, text="1. Virtual Button Location", padding=8)
        loc_frame.pack(fill="x", **pad)

        ttk.Radiobutton(
            loc_frame,
            text="Bottom of touchpad",
            variable=self.location_var,
            value="bottom",
        ).pack(anchor="w", pady=1)

        ttk.Radiobutton(
            loc_frame,
            text="Top of touchpad",
            variable=self.location_var,
            value="top",
        ).pack(anchor="w", pady=1)

        mode_frame = ttk.LabelFrame(container, text="2. Virtual Button Layout", padding=8)
        mode_frame.pack(fill="x", **pad)

        ttk.Radiobutton(
            mode_frame,
            text="Left and Right click + Right scroll bar",
            variable=self.mode_var,
            value="right_edge_scroll",
        ).pack(anchor="w", pady=1)

        ttk.Radiobutton(
            mode_frame,
            text="Left and Right click only",
            variable=self.mode_var,
            value="left_right",
        ).pack(anchor="w", pady=1)

        ttk.Radiobutton(
            mode_frame,
            text="Left click, Middle click + Scroll wheel, and Right click",
            variable=self.mode_var,
            value="left_middle_right",
        ).pack(anchor="w", pady=1)

        scroll_frame = ttk.LabelFrame(container, text="Middle Click Behavior", padding=8)
        scroll_frame.pack(fill="x", **pad)

        self._middle_radios = []
        for text, val in (
            ("Middle click + Scroll wheel)", "middle_click_and_scroll"),
            ("Scroll wheel only", "scroll_wheel"),
            ("Middle click only", "middle_click"),
        ):
            rb = ttk.Radiobutton(
                scroll_frame,
                text=text,
                variable=self.middle_behavior_var,
                value=val,
            )
            rb.pack(anchor="w", pady=1)
            self._middle_radios.append(rb)

        block_frame = ttk.LabelFrame(
            container,
            text="3. Use only Virtual buttons to click",
            padding=8,
        )
        block_frame.pack(fill="x", **pad)

        ttk.Checkbutton(
            block_frame,
            text="Use only Virtual buttons to click (No other clicks will register)",
            variable=self.block_clicks_var,
        ).pack(anchor="w", pady=1)

        btn_row = ttk.Frame(container)
        btn_row.pack(fill="x", pady=(8, 0))

        save_label = "Save & Start" if self._initial_setup else "Save & Apply"
        ttk.Button(btn_row, text=save_label, command=self._on_save).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text="Cancel", command=self._on_cancel).pack(side="right")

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
        pad_x = 16
        pad_y = 14
        box_w = w - 2 * pad_x
        box_h = h - 2 * pad_y
        self._box_coords = (pad_x, pad_y, pad_x + box_w, pad_y + box_h)

        c.create_rectangle(
            pad_x, pad_y, pad_x + box_w, pad_y + box_h,
            fill="#2d3748", outline="#a0aec0", width=2,
        )

        pad_w_cm = float(getattr(config, "TOUCHPAD_WIDTH_CM", 20.5))
        pad_h_cm = float(getattr(config, "TOUCHPAD_HEIGHT_CM", 12.5))
        detected = bool(getattr(config, "TOUCHPAD_SIZE_DETECTED", False))

        zones = self._compute_zones_preview()
        mode = self.mode_var.get()
        loc = self.location_var.get()

        ref_z = zones["left"]
        zy0 = pad_y + ref_z[2] * box_h
        zy1 = pad_y + ref_z[3] * box_h

        pointer_y = zy1 + (pad_y + box_h - zy1) / 2 if loc == "top" else pad_y + (zy0 - pad_y) / 2
        c.create_text(
            pad_x + box_w / 2, pointer_y,
            text=f"Touchpad Area ({pad_w_cm:.1f} cm × {pad_h_cm:.1f} cm)",
            fill="#cbd5e0", font=("Segoe UI", 9),
        )

        lx0, lx1, ly0, ly1 = zones["left"]
        left_cm = (lx1 - lx0) * pad_w_cm
        btn_h_cm = (ly1 - ly0) * pad_h_cm
        c.create_rectangle(
            pad_x + lx0 * box_w, pad_y + ly0 * box_h,
            pad_x + lx1 * box_w, pad_y + ly1 * box_h,
            fill="#2b6cb0", outline="#90cdf4", width=1,
        )
        c.create_text(
            pad_x + ((lx0 + lx1) / 2) * box_w,
            pad_y + ((ly0 + ly1) / 2) * box_h,
            text=f"LEFT ({left_cm:.1f}cm)", fill="white", font=("Segoe UI", 8, "bold"),
        )

        mid_text = ""
        if mode == "left_middle_right":
            mx0, mx1, my0, my1 = zones["middle"]
            mid_cm = (mx1 - mx0) * pad_w_cm
            c.create_rectangle(
                pad_x + mx0 * box_w, pad_y + my0 * box_h,
                pad_x + mx1 * box_w, pad_y + my1 * box_h,
                fill="#d69e2e", outline="#fefcbf", width=1,
            )
            c.create_text(
                pad_x + ((mx0 + mx1) / 2) * box_w,
                pad_y + ((my0 + my1) / 2) * box_h,
                text=f"MID ({mid_cm:.1f}cm)", fill="#1a202c", font=("Segoe UI", 7, "bold"),
            )
            mid_text = f" | Middle: {mid_cm:.2f} × {btn_h_cm:.2f} cm"

        rx0, rx1, ry0, ry1 = zones["right"]
        right_cm = (rx1 - rx0) * pad_w_cm
        c.create_rectangle(
            pad_x + rx0 * box_w, pad_y + ry0 * box_h,
            pad_x + rx1 * box_w, pad_y + ry1 * box_h,
            fill="#2f855a", outline="#9ae6b4", width=1,
        )
        c.create_text(
            pad_x + ((rx0 + rx1) / 2) * box_w,
            pad_y + ((ry0 + ry1) / 2) * box_h,
            text=f"RIGHT ({right_cm:.1f}cm)", fill="white", font=("Segoe UI", 8, "bold"),
        )

        scroll_text = ""
        if mode == "right_edge_scroll":
            sx0, sx1, sy0, sy1 = zones["right_scroll"]
            sw_cm = (sx1 - sx0) * pad_w_cm
            sh_cm = (sy1 - sy0) * pad_h_cm
            c.create_rectangle(
                pad_x + sx0 * box_w, pad_y + sy0 * box_h,
                pad_x + sx1 * box_w, pad_y + sy1 * box_h,
                fill="#4a5568", outline="#e2e8f0", width=1,
            )
            c.create_text(
                pad_x + ((sx0 + sx1) / 2) * box_w,
                pad_y + ((sy0 + sy1) / 2) * box_h,
                text="SCROLL", fill="#f7fafc", font=("Segoe UI", 7, "bold"),
            )
            scroll_text = f" | Right Scroll: {sw_cm:.2f} × {sh_cm:.2f} cm"

        if self._snap_center_line:
            cx = pad_x + box_w / 2
            c.create_line(cx, pad_y, cx, pad_y + box_h, fill="#68d391", width=1, dash=(3, 3))
        if self._snap_msg:
            c.create_text(
                pad_x + box_w / 2, 7,
                text=self._snap_msg, fill="#68d391", font=("Segoe UI", 8, "bold"),
            )

        handle_y = zy1 if loc == "top" else zy0
        c.create_line(
            pad_x, handle_y, pad_x + box_w, handle_y,
            fill="#f6e05e", width=2, dash=(4, 2),
        )

        src_label = "Detected via HID" if detected else "Fallback default size"
        self.pad_size_label.config(
            text=f"Touchpad Size: {pad_w_cm:.2f} cm W × {pad_h_cm:.2f} cm H ({src_label})"
        )
        self.btn_size_label.config(
            text=(
                f"Button Size: Left {left_cm:.2f} cm | Right {right_cm:.2f} cm"
                f"{mid_text}{scroll_text} | Height {btn_h_cm:.2f} cm"
            )
        )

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

        self.destroy()

    def _on_cancel(self):
        self.saved = False
        self.destroy()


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

    def _show_dialog(self):
        if self._root is None:
            return
        if self._dialog is not None and self._dialog.winfo_exists():
            self._dialog.lift()
            self._dialog.focus_force()
            return

        self._dialog = ConfigDialog(
            self._root,
            on_apply=self._on_config_changed,
            initial_setup=False,
        )