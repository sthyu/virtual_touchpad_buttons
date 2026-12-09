"""
Windows driver: reads Precision Touchpad HID reports via Raw Input, detects
touchpad physical dimensions when available, feeds frames to VirtualButtonEngine,
and turns decisions into real mouse input without lagging the system.
"""

import atexit
import ctypes
import signal
import time
from ctypes import wintypes

import config
from config_ui import ConfigButtonController, load_saved_state, save_saved_state
from virtual_buttons import (
    WHEEL_DELTA,
    Contact,
    FrameAssembler,
    NativeInputFilter,
    VirtualButtonEngine,
    validate_settings,
)


# ============================================================
# Windows constants
# ============================================================

WM_INPUT = 0x00FF
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_TIMER = 0x0113

RID_INPUT = 0x10000003
RIDI_PREPARSEDDATA = 0x20000005

RIDEV_INPUTSINK = 0x00000100

RIM_TYPEHID = 2

HIDP_INPUT = 0
HIDP_STATUS_SUCCESS = 0x00110000

HID_USAGE_PAGE_GENERIC = 0x01
HID_USAGE_PAGE_DIGITIZER = 0x0D

HID_USAGE_GENERIC_X = 0x30
HID_USAGE_GENERIC_Y = 0x31

HID_USAGE_DIGITIZER_TIP_SWITCH = 0x42
HID_USAGE_DIGITIZER_CONFIDENCE = 0x47
HID_USAGE_DIGITIZER_CONTACT_ID = 0x51
HID_USAGE_DIGITIZER_CONTACT_COUNT = 0x54
HID_USAGE_DIGITIZER_TOUCHPAD = 0x05

HID_UNIT_NONE = 0x00
HID_UNIT_SI_LINEAR_CM = 0x01
HID_UNIT_ENGLISH_LINEAR_INCH = 0x03
CM_PER_INCH = 2.54

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000

WH_MOUSE_LL = 14
HC_ACTION = 0
LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E

BUTTON_DOWN_MESSAGES = {
    WM_LBUTTONDOWN: "left",
    WM_RBUTTONDOWN: "right",
    WM_MBUTTONDOWN: "middle",
}
BUTTON_UP_MESSAGES = {
    WM_LBUTTONUP: "left",
    WM_RBUTTONUP: "right",
    WM_MBUTTONUP: "middle",
}
SWALLOWABLE_MESSAGES = (
    {WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_MOUSEHWHEEL}
    | set(BUTTON_DOWN_MESSAGES)
    | set(BUTTON_UP_MESSAGES)
)

INJECTION_MARKER = 0x56425442  # "VBTB"

TIMER_ID = 1
TIMER_INTERVAL_MS = 25

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
HANDLE = wintypes.HANDLE
HWND = wintypes.HWND
USHORT = wintypes.WORD
USAGE = wintypes.WORD
ULONG = wintypes.DWORD
LONG = wintypes.LONG
NTSTATUS = wintypes.LONG

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
hid = ctypes.WinDLL("hid.dll")


# ============================================================
# Structures
# ============================================================

class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", USHORT),
        ("UsagePage", USHORT),
        ("InputReportByteLength", USHORT),
        ("OutputReportByteLength", USHORT),
        ("FeatureReportByteLength", USHORT),
        ("Reserved", USHORT * 17),
        ("NumberLinkCollectionNodes", USHORT),
        ("NumberInputButtonCaps", USHORT),
        ("NumberInputValueCaps", USHORT),
        ("NumberInputDataIndices", USHORT),
        ("NumberOutputButtonCaps", USHORT),
        ("NumberOutputValueCaps", USHORT),
        ("NumberOutputDataIndices", USHORT),
        ("NumberFeatureButtonCaps", USHORT),
        ("NumberFeatureValueCaps", USHORT),
        ("NumberFeatureDataIndices", USHORT),
    ]


class HIDP_CAPS_RANGE(ctypes.Structure):
    _fields_ = [
        ("UsageMin", USHORT),
        ("UsageMax", USHORT),
        ("StringMin", USHORT),
        ("StringMax", USHORT),
        ("DesignatorMin", USHORT),
        ("DesignatorMax", USHORT),
        ("DataIndexMin", USHORT),
        ("DataIndexMax", USHORT),
    ]


class HIDP_CAPS_NOT_RANGE(ctypes.Structure):
    _fields_ = [
        ("Usage", USHORT),
        ("Reserved1", USHORT),
        ("StringIndex", USHORT),
        ("Reserved2", USHORT),
        ("DesignatorIndex", USHORT),
        ("Reserved3", USHORT),
        ("DataIndex", USHORT),
        ("Reserved4", USHORT),
    ]


class HIDP_CAPS_UNION(ctypes.Union):
    _fields_ = [
        ("Range", HIDP_CAPS_RANGE),
        ("NotRange", HIDP_CAPS_NOT_RANGE),
    ]


class HIDP_VALUE_CAPS(ctypes.Structure):
    _anonymous_ = ("Data",)

    _fields_ = [
        ("UsagePage", USHORT),
        ("ReportID", ctypes.c_ubyte),
        ("IsAlias", ctypes.c_ubyte),
        ("BitField", USHORT),
        ("LinkCollection", USHORT),
        ("LinkUsage", USHORT),
        ("LinkUsagePage", USHORT),
        ("IsRange", ctypes.c_ubyte),
        ("IsStringRange", ctypes.c_ubyte),
        ("IsDesignatorRange", ctypes.c_ubyte),
        ("IsAbsolute", ctypes.c_ubyte),
        ("HasNull", ctypes.c_ubyte),
        ("Reserved", ctypes.c_ubyte),
        ("BitSize", USHORT),
        ("ReportCount", USHORT),
        ("Reserved2", USHORT * 5),
        ("UnitsExp", ULONG),
        ("Units", ULONG),
        ("LogicalMin", LONG),
        ("LogicalMax", LONG),
        ("PhysicalMin", LONG),
        ("PhysicalMax", LONG),
        ("Data", HIDP_CAPS_UNION),
    ]


class HIDP_BUTTON_CAPS(ctypes.Structure):
    _anonymous_ = ("Data",)

    _fields_ = [
        ("UsagePage", USHORT),
        ("ReportID", ctypes.c_ubyte),
        ("IsAlias", ctypes.c_ubyte),
        ("BitField", USHORT),
        ("LinkCollection", USHORT),
        ("LinkUsage", USHORT),
        ("LinkUsagePage", USHORT),
        ("IsRange", ctypes.c_ubyte),
        ("IsStringRange", ctypes.c_ubyte),
        ("IsDesignatorRange", ctypes.c_ubyte),
        ("IsAbsolute", ctypes.c_ubyte),
        ("Reserved", ULONG * 10),
        ("Data", HIDP_CAPS_UNION),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", HANDLE),
        ("wParam", ULONG_PTR),
    ]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", USHORT),
        ("usUsage", USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", HWND),
    ]


class WNDCLASSW(ctypes.Structure):
    pass


WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
)

WNDCLASSW._fields_ = [
    ("style", wintypes.UINT),
    ("lpfnWndProc", WNDPROC),
    ("cbClsExtra", ctypes.c_int),
    ("cbWndExtra", ctypes.c_int),
    ("hInstance", HANDLE),
    ("hIcon", HANDLE),
    ("hCursor", HANDLE),
    ("hbrBackground", HANDLE),
    ("lpszMenuName", wintypes.LPCWSTR),
    ("lpszClassName", wintypes.LPCWSTR),
]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class INPUT(ctypes.Structure):
    class _Union(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _Union)]


HOOKPROC = ctypes.WINFUNCTYPE(
    LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM,
)


# ============================================================
# Windows API declarations
# ============================================================

user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = USHORT

user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    HWND, HANDLE, HANDLE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = HWND

user32.RegisterRawInputDevices.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT,
]
user32.RegisterRawInputDevices.restype = wintypes.BOOL

user32.GetMessageW.argtypes = [
    ctypes.POINTER(MSG), HWND, wintypes.UINT, wintypes.UINT,
]
user32.GetMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]

user32.DefWindowProcW.argtypes = [
    HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
]
user32.DefWindowProcW.restype = LRESULT

user32.DestroyWindow.argtypes = [HWND]
user32.DestroyWindow.restype = wintypes.BOOL

user32.PostQuitMessage.argtypes = [ctypes.c_int]

user32.PostMessageW.argtypes = [
    HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
]
user32.PostMessageW.restype = wintypes.BOOL

user32.SetTimer.argtypes = [
    HWND, ULONG_PTR, wintypes.UINT, ctypes.c_void_p,
]
user32.SetTimer.restype = ULONG_PTR

user32.KillTimer.argtypes = [HWND, ULONG_PTR]
user32.KillTimer.restype = wintypes.BOOL

user32.GetRawInputData.argtypes = [
    HANDLE, wintypes.UINT, ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT), wintypes.UINT,
]
user32.GetRawInputData.restype = wintypes.UINT

user32.GetRawInputDeviceInfoW.argtypes = [
    HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT),
]
user32.GetRawInputDeviceInfoW.restype = wintypes.UINT

user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, HOOKPROC, HANDLE, wintypes.DWORD,
]
user32.SetWindowsHookExW.restype = HANDLE

user32.CallNextHookEx.argtypes = [
    HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM,
]
user32.CallNextHookEx.restype = LRESULT

user32.UnhookWindowsHookEx.argtypes = [HANDLE]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL

user32.SendInput.argtypes = [
    wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int,
]
user32.SendInput.restype = wintypes.UINT

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = HANDLE

hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
hid.HidP_GetCaps.restype = NTSTATUS

hid.HidP_GetValueCaps.argtypes = [
    ctypes.c_int, ctypes.POINTER(HIDP_VALUE_CAPS),
    ctypes.POINTER(USHORT), ctypes.c_void_p,
]
hid.HidP_GetValueCaps.restype = NTSTATUS

hid.HidP_GetButtonCaps.argtypes = [
    ctypes.c_int, ctypes.POINTER(HIDP_BUTTON_CAPS),
    ctypes.POINTER(USHORT), ctypes.c_void_p,
]
hid.HidP_GetButtonCaps.restype = NTSTATUS

hid.HidP_MaxUsageListLength.argtypes = [
    ctypes.c_int, USHORT, ctypes.c_void_p,
]
hid.HidP_MaxUsageListLength.restype = ULONG

hid.HidP_GetUsages.argtypes = [
    ctypes.c_int, USHORT, USHORT, ctypes.POINTER(USAGE),
    ctypes.POINTER(ULONG), ctypes.c_void_p, ctypes.c_char_p, ULONG,
]
hid.HidP_GetUsages.restype = NTSTATUS

hid.HidP_GetUsageValue.argtypes = [
    ctypes.c_int, USHORT, USHORT, USHORT, ctypes.POINTER(ULONG),
    ctypes.c_void_p, ctypes.c_char_p, ULONG,
]
hid.HidP_GetUsageValue.restype = NTSTATUS


def trace(message):
    if getattr(config, "TRACE", False):
        print(f"[{time.monotonic():10.3f}] {message}")


def _to_dword_delta(value):
    return ctypes.c_uint32(int(value)).value


def _unit_exponent_to_scale(units_exp):
    nibble = int(units_exp) & 0x0F
    if nibble >= 0x08:
        exp = nibble - 0x10
    else:
        exp = nibble
    return 10.0 ** exp


def _declared_axis_value(physical_min, physical_max, units, units_exp):
    """
    Physical span of one axis in the device's DECLARED unit, with the HID unit
    exponent applied. Returns (value, cm_per_unit_declared, unit_name) or None.

    HID 'Unit' layout: low nibble = unit system (1 = SI linear -> cm,
    3 = English linear -> inch), next nibble = length exponent.
    """
    p_span = abs(int(physical_max) - int(physical_min))
    if p_span <= 0:
        return None

    system = int(units) & 0x0F
    if system == HID_UNIT_SI_LINEAR_CM:
        cm_per_unit, name = 1.0, "cm"
    elif system == HID_UNIT_ENGLISH_LINEAR_INCH:
        cm_per_unit, name = CM_PER_INCH, "inch"
    else:
        # Unspecified / unusual unit: assume cm; the plausibility check in
        # config.resolve_touchpad_size_cm tries other units if that is wrong.
        cm_per_unit, name = 1.0, f"unspecified(0x{int(units) & 0xFFFFFFFF:X})"

    return p_span * _unit_exponent_to_scale(units_exp), cm_per_unit, name


class WindowsMouse:
    _BUTTON_FLAGS = {
        ("left", True): MOUSEEVENTF_LEFTDOWN,
        ("left", False): MOUSEEVENTF_LEFTUP,
        ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
        ("middle", False): MOUSEEVENTF_MIDDLEUP,
        ("right", True): MOUSEEVENTF_RIGHTDOWN,
        ("right", False): MOUSEEVENTF_RIGHTUP,
    }

    def __init__(self):
        self._warned = False

    @staticmethod
    def _make_event(dx, dy, flags, mouse_data=0):
        event = INPUT()
        event.type = INPUT_MOUSE
        event.mi = MOUSEINPUT(
            int(dx),
            int(dy),
            _to_dword_delta(mouse_data),
            int(flags),
            0,
            INJECTION_MARKER,
        )
        return event

    def _send_events(self, events):
        if not events:
            return

        array = (INPUT * len(events))(*events)
        sent = user32.SendInput(len(events), array, ctypes.sizeof(INPUT))

        if sent != len(events) and not self._warned:
            self._warned = True
            print(
                "WARNING: Windows refused injected mouse input "
                f"(error {ctypes.get_last_error()}). If the target window "
                "is running as administrator, run this program as "
                "administrator too."
            )

    def _send(self, dx, dy, flags, mouse_data=0):
        self._send_events([self._make_event(dx, dy, flags, mouse_data)])

    def press(self, button):
        trace(f"SendInput {button} DOWN")
        self._send(0, 0, self._BUTTON_FLAGS[(button, True)])

    def release(self, button):
        trace(f"SendInput {button} UP")
        self._send(0, 0, self._BUTTON_FLAGS[(button, False)])

    def move_by(self, dx, dy):
        if dx or dy:
            self._send(int(dx), int(dy), MOUSEEVENTF_MOVE)

    def scroll_by(self, h_delta, v_delta):
        """
        Send wheel input exactly like a physical wheel: one 120-unit event per
        notch, all in a single SendInput call (one system call, no lag).
        """
        events = []

        for flag, delta, name in (
            (MOUSEEVENTF_WHEEL, int(v_delta), "WHEEL v"),
            (MOUSEEVENTF_HWHEEL, int(h_delta), "HWHEEL h"),
        ):
            if not delta:
                continue

            trace(f"SendInput {name}={delta}")
            step = WHEEL_DELTA if delta > 0 else -WHEEL_DELTA
            count, leftover = divmod(abs(delta), WHEEL_DELTA)

            for _ in range(count):
                events.append(self._make_event(0, 0, flag, step))
            if leftover:
                events.append(
                    self._make_event(0, 0, flag, leftover if delta > 0 else -leftover)
                )

        self._send_events(events)


class TouchpadDriver:

    def __init__(self):
        load_saved_state()
        validate_settings(config)

        self.mouse = WindowsMouse()
        self.engine = VirtualButtonEngine(self.mouse, config)
        self.filter = NativeInputFilter(self.engine, config)
        self.ui_controller = ConfigButtonController(
            on_config_changed=self.reload_config,
            on_quit=self.request_stop,
        )

        self.hwnd = None
        self.hinstance = None
        self.window_class = None
        self.window_proc = None

        self.hook = None
        self.hook_proc = None

        self.device_cache = {}
        self.assemblers = {}

        self._stopped = False
        self._timer_started = False

        atexit.register(self.engine.release_all)

    def reload_config(self):
        validate_settings(config)
        self.engine.release_all()
        if not self.hook and (
            config.SUPPRESS_NATIVE_INPUT or config.BLOCK_NON_VIRTUAL_CLICKS
        ):
            self.install_hook()

    @staticmethod
    def win_error(message):
        error = ctypes.get_last_error()
        return RuntimeError(f"{message}. Windows error: {error}")

    def create_window(self):
        self.hinstance = kernel32.GetModuleHandleW(None)
        self.window_class = "VirtualTouchpadButtonsWindow"
        self.window_proc = WNDPROC(self.window_callback)

        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self.window_proc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = self.hinstance
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = self.window_class

        if not user32.RegisterClassW(ctypes.byref(wc)):
            raise self.win_error("RegisterClassW failed")

        self.hwnd = user32.CreateWindowExW(
            0, self.window_class, "Virtual Touchpad Buttons",
            0, 0, 0, 0, 0, None, None, self.hinstance, None,
        )

        if not self.hwnd:
            raise self.win_error("CreateWindowExW failed")

    def register_touchpad(self):
        device = RAWINPUTDEVICE()
        device.usUsagePage = HID_USAGE_PAGE_DIGITIZER
        device.usUsage = HID_USAGE_DIGITIZER_TOUCHPAD
        device.dwFlags = RIDEV_INPUTSINK
        device.hwndTarget = self.hwnd

        if not user32.RegisterRawInputDevices(
            ctypes.byref(device), 1, ctypes.sizeof(RAWINPUTDEVICE)
        ):
            raise self.win_error("RegisterRawInputDevices failed")

        print("Registered for Windows touchpad Raw Input.")

    def install_hook(self):
        if not (
            config.SUPPRESS_NATIVE_INPUT
            or config.BLOCK_NON_VIRTUAL_CLICKS
        ):
            return

        self.hook_proc = HOOKPROC(self.hook_callback)

        self.hook = user32.SetWindowsHookExW(
            WH_MOUSE_LL, self.hook_proc, self.hinstance, 0
        )

        if not self.hook:
            self.hook = None
            print(
                "WARNING: could not install the mouse hook "
                f"(error {ctypes.get_last_error()}). The button zones will "
                "work, but Windows may also treat them as a normal "
                "trackpad (cursor movement, tap-to-click)."
            )

    def remove_hook(self):
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None

    def hook_callback(self, n_code, w_param, l_param):
        if n_code == HC_ACTION and w_param in SWALLOWABLE_MESSAGES:
            try:
                if self.should_swallow(w_param, l_param):
                    return 1
            except Exception:
                pass

        return user32.CallNextHookEx(self.hook, n_code, w_param, l_param)

    def should_swallow(self, message, l_param):
        info = ctypes.cast(
            l_param, ctypes.POINTER(MSLLHOOKSTRUCT)
        ).contents

        ours = info.dwExtraInfo == INJECTION_MARKER
        injected = bool(
            info.flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)
        )

        if message in BUTTON_DOWN_MESSAGES:
            kind, button = "down", BUTTON_DOWN_MESSAGES[message]
        elif message in BUTTON_UP_MESSAGES:
            kind, button = "up", BUTTON_UP_MESSAGES[message]
        elif message == WM_MOUSEMOVE:
            kind, button = "move", None
        else:
            kind, button = "wheel", None

        return self.filter.should_swallow(
            kind, button, ours=ours, injected=injected
        )

    def get_preparsed_data(self, device_handle):
        size = wintypes.UINT(0)

        result = user32.GetRawInputDeviceInfoW(
            device_handle, RIDI_PREPARSEDDATA, None, ctypes.byref(size),
        )

        if result == 0xFFFFFFFF:
            raise self.win_error("Could not get HID preparsed data size")

        if size.value == 0:
            raise RuntimeError("Windows returned empty HID preparsed data.")

        buffer = ctypes.create_string_buffer(size.value)

        result = user32.GetRawInputDeviceInfoW(
            device_handle, RIDI_PREPARSEDDATA, buffer, ctypes.byref(size),
        )

        if result == 0xFFFFFFFF:
            raise self.win_error("Could not read HID preparsed data")

        return buffer

    def get_device_info(self, device_handle):
        key = int(device_handle or 0)

        if key in self.device_cache:
            return self.device_cache[key]

        try:
            info = self._parse_device(device_handle)
        except Exception as error:
            print(f"Ignoring HID device that is not a usable touchpad: {error}")
            info = None

        self.device_cache[key] = info
        return info

    def _parse_device(self, device_handle):
        preparsed = self.get_preparsed_data(device_handle)
        preparsed_ptr = ctypes.cast(preparsed, ctypes.c_void_p)

        caps = HIDP_CAPS()

        status = hid.HidP_GetCaps(preparsed_ptr, ctypes.byref(caps))

        if status != HIDP_STATUS_SUCCESS:
            raise RuntimeError(f"HidP_GetCaps failed: 0x{status & 0xFFFFFFFF:08X}")

        value_count = caps.NumberInputValueCaps

        if value_count == 0:
            raise RuntimeError("no HID input value capabilities")

        value_caps = (HIDP_VALUE_CAPS * value_count)()
        actual_count = USHORT(value_count)

        status = hid.HidP_GetValueCaps(
            HIDP_INPUT, value_caps, ctypes.byref(actual_count), preparsed_ptr,
        )

        if status != HIDP_STATUS_SUCCESS:
            raise RuntimeError(
                f"HidP_GetValueCaps failed: 0x{status & 0xFFFFFFFF:08X}"
            )

        slots = {}
        contact_count_link = None
        raw_w = None  # first X axis found: (value, cm_per_unit, unit_name, info)
        raw_h = None

        for cap in value_caps[:actual_count.value]:
            if cap.IsRange or not cap.IsAbsolute:
                continue

            link = int(cap.LinkCollection)
            usage = int(cap.NotRange.Usage)
            page = int(cap.UsagePage)

            slot = slots.setdefault(link, {
                "link": link,
                "has_id": False,
                "has_x": False,
                "has_y": False,
                "has_confidence": False,
                "x_min": 0, "x_max": 65535,
                "y_min": 0, "y_max": 65535,
            })

            if page == HID_USAGE_PAGE_GENERIC:
                if usage == HID_USAGE_GENERIC_X:
                    slot["has_x"] = True
                    slot["x_min"] = int(cap.LogicalMin)
                    slot["x_max"] = int(cap.LogicalMax)
                    axis = _declared_axis_value(
                        cap.PhysicalMin, cap.PhysicalMax, cap.Units, cap.UnitsExp
                    )
                    if axis is not None and raw_w is None:
                        raw_w = axis + (
                            f"phys={cap.PhysicalMin}..{cap.PhysicalMax} "
                            f"units=0x{int(cap.Units):X} exp={int(cap.UnitsExp) & 0xF}",
                        )

                elif usage == HID_USAGE_GENERIC_Y:
                    slot["has_y"] = True
                    slot["y_min"] = int(cap.LogicalMin)
                    slot["y_max"] = int(cap.LogicalMax)
                    axis = _declared_axis_value(
                        cap.PhysicalMin, cap.PhysicalMax, cap.Units, cap.UnitsExp
                    )
                    if axis is not None and raw_h is None:
                        raw_h = axis + (
                            f"phys={cap.PhysicalMin}..{cap.PhysicalMax} "
                            f"units=0x{int(cap.Units):X} exp={int(cap.UnitsExp) & 0xF}",
                        )

            elif page == HID_USAGE_PAGE_DIGITIZER:
                if usage == HID_USAGE_DIGITIZER_CONTACT_ID:
                    slot["has_id"] = True
                elif usage == HID_USAGE_DIGITIZER_CONTACT_COUNT:
                    contact_count_link = link

        override = getattr(config, "TOUCHPAD_SIZE_OVERRIDE_CM", None)
        if override:
            config.set_touchpad_dimensions_cm(override[0], override[1], detected=True)
            save_saved_state()
        elif raw_w is not None and raw_h is not None:
            resolved = config.resolve_touchpad_size_cm(
                raw_w[0], raw_h[0], declared_cm_per_unit=raw_w[1]
            )
            if config.DEBUG:
                print(
                    f"Touchpad size raw: X[{raw_w[3]}] Y[{raw_h[3]}] "
                    f"declared as {raw_w[2]} -> "
                    f"{raw_w[0] * raw_w[1]:.2f} x {raw_h[0] * raw_h[1]:.2f} cm"
                )
            if resolved is not None:
                width_cm, height_cm, how = resolved
                if config.DEBUG and how != "declared unit":
                    print(f"Declared unit gave an implausible size; using {how} instead.")
                config.set_touchpad_dimensions_cm(width_cm, height_cm, detected=True)
                save_saved_state()
            else:
                print(
                    "Could not determine a plausible touchpad size from the device "
                    f"(raw {raw_w[0]:.2f} x {raw_h[0]:.2f}). Using the fallback size; "
                    "set TOUCHPAD_SIZE_OVERRIDE_CM in config.py to fix it manually."
                )

        button_count = caps.NumberInputButtonCaps

        if button_count:
            button_caps = (HIDP_BUTTON_CAPS * button_count)()
            actual_buttons = USHORT(button_count)

            status = hid.HidP_GetButtonCaps(
                HIDP_INPUT, button_caps,
                ctypes.byref(actual_buttons), preparsed_ptr,
            )

            if status == HIDP_STATUS_SUCCESS:
                for cap in button_caps[:actual_buttons.value]:
                    if int(cap.UsagePage) != HID_USAGE_PAGE_DIGITIZER:
                        continue

                    if cap.IsRange:
                        found = (
                            cap.Range.UsageMin
                            <= HID_USAGE_DIGITIZER_CONFIDENCE
                            <= cap.Range.UsageMax
                        )
                    else:
                        found = (
                            cap.NotRange.Usage
                            == HID_USAGE_DIGITIZER_CONFIDENCE
                        )

                    link = int(cap.LinkCollection)

                    if found and link in slots:
                        slots[link]["has_confidence"] = True

        slot_list = sorted(
            (
                s for s in slots.values()
                if s["has_id"] and s["has_x"] and s["has_y"]
            ),
            key=lambda s: s["link"],
        )

        if not slot_list:
            raise RuntimeError("no valid touch contacts in the HID descriptor")

        if contact_count_link is None:
            raise RuntimeError("the HID descriptor does not expose Contact Count")

        max_usages = hid.HidP_MaxUsageListLength(
            HIDP_INPUT, HID_USAGE_PAGE_DIGITIZER, preparsed_ptr,
        )

        info = {
            "preparsed": preparsed,
            "preparsed_ptr": preparsed_ptr,
            "slots": slot_list,
            "contact_count_link": contact_count_link,
            "max_usages": int(max_usages),
        }

        print(
            f"Touchpad HID descriptor parsed: {len(slot_list)} contact "
            f"slot(s) per report. Size: {config.TOUCHPAD_WIDTH_CM:.1f}x"
            f"{config.TOUCHPAD_HEIGHT_CM:.1f} cm."
        )

        return info

    @staticmethod
    def get_usage_value(info, report, usage_page, link, usage):
        value = ULONG(0)

        status = hid.HidP_GetUsageValue(
            HIDP_INPUT, usage_page, link, usage, ctypes.byref(value),
            info["preparsed_ptr"], report, len(report),
        )

        if status != HIDP_STATUS_SUCCESS:
            return None

        return int(value.value)

    @staticmethod
    def get_pressed_usages(info, report, link):
        max_usages = info["max_usages"]

        if max_usages == 0:
            return None

        usages = (USAGE * max_usages)()
        usage_count = ULONG(max_usages)

        status = hid.HidP_GetUsages(
            HIDP_INPUT, HID_USAGE_PAGE_DIGITIZER, link, usages,
            ctypes.byref(usage_count), info["preparsed_ptr"],
            report, len(report),
        )

        if status != HIDP_STATUS_SUCCESS:
            return None

        return set(usages[:usage_count.value])

    @staticmethod
    def normalize(value, minimum, maximum):
        if maximum <= minimum:
            return 0.0

        normalized = (value - minimum) / (maximum - minimum)
        return max(0.0, min(1.0, normalized))

    def decode_report(self, device_handle, report):
        info = self.get_device_info(device_handle)

        if info is None:
            return None

        count = self.get_usage_value(
            info, report, HID_USAGE_PAGE_DIGITIZER,
            info["contact_count_link"], HID_USAGE_DIGITIZER_CONTACT_COUNT,
        )

        if count is None:
            return None

        slots = []

        for slot in info["slots"]:
            link = slot["link"]

            contact_id = self.get_usage_value(
                info, report, HID_USAGE_PAGE_DIGITIZER,
                link, HID_USAGE_DIGITIZER_CONTACT_ID,
            )
            x = self.get_usage_value(
                info, report, HID_USAGE_PAGE_GENERIC,
                link, HID_USAGE_GENERIC_X,
            )
            y = self.get_usage_value(
                info, report, HID_USAGE_PAGE_GENERIC,
                link, HID_USAGE_GENERIC_Y,
            )
            usages = self.get_pressed_usages(info, report, link)

            if None in (contact_id, x, y) or usages is None:
                slots.append(Contact(-1, 0.0, 0.0, tip=False))
                continue

            confident = (
                HID_USAGE_DIGITIZER_CONFIDENCE in usages
                if slot["has_confidence"]
                else True
            )

            slots.append(Contact(
                id=contact_id,
                x=self.normalize(x, slot["x_min"], slot["x_max"]),
                y=self.normalize(y, slot["y_min"], slot["y_max"]),
                tip=HID_USAGE_DIGITIZER_TIP_SWITCH in usages,
                confident=confident,
            ))

        return count, slots

    def read_raw_input(self, raw_handle):
        size = wintypes.UINT(0)
        header_size = ctypes.sizeof(RAWINPUTHEADER)

        result = user32.GetRawInputData(
            raw_handle, RID_INPUT, None, ctypes.byref(size), header_size,
        )

        if result == 0xFFFFFFFF or size.value == 0:
            return

        buffer = ctypes.create_string_buffer(size.value)

        result = user32.GetRawInputData(
            raw_handle, RID_INPUT, buffer, ctypes.byref(size), header_size,
        )

        if result == 0xFFFFFFFF:
            return

        header = ctypes.cast(buffer, ctypes.POINTER(RAWINPUTHEADER)).contents

        if header.dwType != RIM_TYPEHID:
            return

        device_handle = header.hDevice
        raw_address = ctypes.addressof(buffer) + header_size

        if size.value < header_size + 8:
            return

        size_hid = ctypes.c_uint32.from_address(raw_address).value
        count = ctypes.c_uint32.from_address(raw_address + 4).value

        if size_hid == 0 or count == 0:
            return

        available = (size.value - header_size - 8) // size_hid
        count = min(count, available)

        reports_address = raw_address + 8
        key = int(device_handle or 0)

        for index in range(count):
            report = ctypes.string_at(
                reports_address + index * size_hid, size_hid
            )

            try:
                decoded = self.decode_report(device_handle, report)

                if decoded is None:
                    continue

                assembler = self.assemblers.get(key)

                if assembler is None:
                    assembler = FrameAssembler(
                        timeout=config.FRAME_TIMEOUT_SECONDS
                    )
                    self.assemblers[key] = assembler

                frame = assembler.feed(*decoded)

                if frame is not None:
                    self.engine.update(frame)

            except Exception as error:
                if config.DEBUG:
                    print("HID report error:", error)

    def window_callback(self, hwnd, message, wparam, lparam):
        if message == WM_INPUT:
            try:
                self.read_raw_input(lparam)
            except Exception as error:
                if config.DEBUG:
                    print("Raw Input error:", error)
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        if message == WM_TIMER:
            try:
                self.engine.tick()
            except Exception as error:
                if config.DEBUG:
                    print("Timer error:", error)
            return 0

        if message == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0

        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0

        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def request_stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def start(self):
        self.create_window()
        self.register_touchpad()
        self.install_hook()

        user32.SetTimer(self.hwnd, TIMER_ID, TIMER_INTERVAL_MS, None)
        self._timer_started = True

        self.ui_controller.start()

        previous_handlers = {}

        def on_signal(signum, frame):
            self.request_stop()

        for name in ("SIGINT", "SIGBREAK"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    previous_handlers[sig] = signal.signal(sig, on_signal)
                except ValueError:
                    pass

        print()
        print("Virtual Touchpad Buttons is running.")
        print(
            f"Location: {config.BUTTON_LOCATION} | Mode: {config.BUTTON_MODE} "
            f"| Middle behavior: {config.MIDDLE_ZONE_BEHAVIOR}"
        )
        print("Use the 'Config' button window or press Ctrl+C to exit.")
        print()

        message = MSG()

        try:
            while True:
                result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                if result == -1:
                    raise self.win_error("GetMessageW failed")
                if result == 0:
                    break
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))

        finally:
            for sig, handler in previous_handlers.items():
                try:
                    signal.signal(sig, handler)
                except (ValueError, TypeError):
                    pass

            self.stop()

    def stop(self):
        if self._stopped:
            return

        self._stopped = True

        self.ui_controller.stop()
        self.engine.release_all()
        self.remove_hook()

        if self.hwnd:
            try:
                if self._timer_started:
                    user32.KillTimer(self.hwnd, TIMER_ID)
                user32.DestroyWindow(self.hwnd)
            except Exception:
                pass
            self.hwnd = None

        print("Touchpad listener stopped.")
