# ==================== IMPORTS ====================
import os
import re
import sys
import json
from datetime import datetime

import numpy as np
import polars as pl

import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser

# reuse the shared CSV loader from the Data analysis folder
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Data analysis"))
try:
    from csv_utils import read_data_csv  # noqa: E402
except ImportError as e:
    raise ImportError(
        "Could not import 'csv_utils' from the 'Data analysis' folder.\n"
        "Make sure 'Data analysis/csv_utils.py' exists next to the "
        "'Plotter' folder in the repository."
    ) from e

# ==================== DRAG & DROP (optional) ====================
# Drag CSV/Excel files, whole folders, or a saved session (.json) from
# Explorer onto the window to load them. Needs one extra package:
#     pip install tkinterdnd2
# Without it the program runs exactly as before, just without drag & drop.
import time

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
except ImportError:
    TkinterDnD = None
    DND_FILES = None

DATA_EXTENSIONS = ('.csv', '.xlsx', '.xls')


def make_root():
    """Main window; it accepts dropped files when tkinterdnd2 is installed."""
    if TkinterDnD is not None:
        try:
            return TkinterDnD.Tk()
        except Exception as e:  # package found but its Tk extension failed to load
            print(f"Drag & drop disabled: {e}")
    return tk.Tk()


def dnd_available(root):
    return DND_FILES is not None and hasattr(root, 'TkdndVersion')


def split_dropped_paths(paths):
    """Sort dropped items into (data_files, session_files).
    A dropped folder adds the data files directly inside it."""
    data, sessions = [], []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                full = os.path.join(p, name)
                if os.path.isfile(full) and name.lower().endswith(DATA_EXTENSIONS):
                    data.append(full)
        elif p.lower().endswith(DATA_EXTENSIONS):
            data.append(p)
        elif p.lower().endswith('.json'):
            sessions.append(p)
    return data, sessions


def same_path(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def enable_file_drop(root, widgets, on_drop):
    """Let each widget accept dropped files; on_drop(paths) gets the list."""
    if not dnd_available(root):
        return False

    last = {'paths': None, 'time': 0.0}

    def handle(event):
        # splitlist copes with paths containing spaces ({C:/my data/a.csv})
        paths = list(root.tk.splitlist(event.data))
        # one drop can reach two stacked targets: handle it only once
        now = time.monotonic()
        if paths == last['paths'] and now - last['time'] < 1.0:
            return event.action
        last['paths'], last['time'] = paths, now
        # load after the drop completes so Explorer isn't left waiting
        root.after(10, lambda: on_drop(paths))
        return event.action

    for w in widgets:
        w.drop_target_register(DND_FILES)
        w.dnd_bind('<<Drop>>', handle)
    return True

POLAR_THETA_ZERO = ["N (top)", "E (0 deg, standard)", "W", "S"]
POLAR_THETA_ZERO_MAP = {"E (0 deg, standard)": "E", "N (top)": "N", "W": "W", "S": "S"}
POLAR_DIRECTION = ["Counter-clockwise", "Clockwise"]
POLAR_MARKERS = ["o", "s", "^", "D", "x", "+", "*", "None"]
ANGLE_DISPLAY = ["0 to 360", "-180 to 180", "-90 to 90"]

# ==================== COLORMAPS (from Polar plotter) ====================
COLORMAPS = [
    'viridis', 'plasma', 'inferno', 'magma', 'cividis',
    'Greys', 'Purples', 'Blues', 'Greens', 'Oranges', 'Reds',
    'YlOrBr', 'YlOrRd', 'OrRd', 'PuRd', 'RdPu', 'BuPu',
    'GnBu', 'PuBu', 'YlGnBu', 'PuBuGn', 'BuGn', 'YlGn',
    'binary', 'gist_yarg', 'gist_gray', 'gray', 'bone',
    'pink', 'spring', 'summer', 'autumn', 'winter', 'cool',
    'Wistia', 'hot', 'afmhot', 'gist_heat', 'copper',
    'PiYG', 'PRGn', 'BrBG', 'PuOr', 'RdGy', 'RdBu', 'RdYlBu',
    'RdYlGn', 'Spectral', 'coolwarm', 'bwr', 'seismic',
    'twilight', 'twilight_shifted', 'hsv',
    'Pastel1', 'Pastel2', 'Paired', 'Accent', 'Dark2',
    'Set1', 'Set2', 'Set3', 'tab10', 'tab20', 'tab20b', 'tab20c',
    'flag', 'prism', 'ocean', 'gist_earth', 'terrain',
    'gist_stern', 'gnuplot', 'gnuplot2', 'CMRmap',
    'cubehelix', 'brg', 'gist_rainbow', 'rainbow', 'jet',
    'turbo', 'nipy_spectral', 'gist_ncar'
]


def format_angle_deg(deg, mode="0 to 360"):
    """Wrap a 0..360 angle into the chosen display convention."""
    deg = float(deg) % 360.0
    if mode == "-180 to 180":
        return ((deg + 180.0) % 360.0) - 180.0
    if mode == "-90 to 90":
        return ((deg + 90.0) % 180.0) - 90.0
    return deg
SLICE_MODES = ["Linear interpolation", "Nearest row"]

_NUM = r"(-?\d+(?:\.\d+)?)"
# "ph30", "phi-45", "theta_12.5", "angle 30" (not inside a word like "graph30")
PREFIX_RE = re.compile(r"(?<![^\W\d_])(?:phi|ph|theta|angle|ang|rot|\u03c6|\u03b8)[\s_=]*" + _NUM, re.IGNORECASE)
# "30deg", "12.5 \u00b0" (not a temperature such as "5degC")
ANGLE_RE = re.compile(r"(?<![\d.])" + _NUM + r"\s*(?:deg|\u00b0)(?!\s?[CFK](?![a-z]))", re.IGNORECASE)
ANY_NUM_RE = re.compile(_NUM)


def _marked_angle(text):
    """Number that is clearly an angle (ph30, 30deg, 30\u00b0); None if there is none."""
    m = PREFIX_RE.search(text) or ANGLE_RE.search(text)
    return float(m.group(1)) if m else None


def _plain_angle(text):
    """First plain number in the text, if it can be an angle at all."""
    m = ANY_NUM_RE.search(text)
    return float(m.group(1)) if m and abs(float(m.group(1))) <= 360 else None


def _stem(path):
    return os.path.splitext(os.path.basename(path))[0]


def detect_angle_from_name(name):
    """Guess the angle (degrees) from a filename; None if no guess."""
    a = _marked_angle(_stem(name))
    return a if a is not None else _plain_angle(_stem(name))


def guess_angle(path):
    """(angle or None, note) for a file. A note means: the user should check it.

    1. a clearly marked angle: folder name first (folder-per-angle layout),
       then the filename   2. a name that is only a number ("30")
    3. last resort: any plain number, always with a note."""
    folder = os.path.basename(os.path.dirname(os.path.abspath(path)))
    names = (folder, _stem(path))
    from_folder, from_file = (_marked_angle(n) for n in names)
    if from_folder is not None:
        if from_file is not None and from_file != from_folder:
            return from_folder, f"folder says {from_folder:g}, file name says {from_file:g}"
        return from_folder, ""
    if from_file is not None:
        return from_file, ""
    for n in names:
        if re.fullmatch(_NUM, n.strip()) and _plain_angle(n) is not None:
            return _plain_angle(n), ""
    for n in names:
        if _plain_angle(n) is not None:
            return _plain_angle(n), "only a guess, no ph / deg in the name"
    return None, "no angle found in the name"


def detect_angle(path):
    return guess_angle(path)[0]


# ---------- which angle: phi or theta, measured column or name ----------
ANGLE_AXES = ["Auto", "Phi", "Theta"]
AXIS_NAME_RE = {
    "phi": re.compile(r"(?<![^\W\d_])(?:phi|ph|\u03c6)[\s_=]*" + _NUM, re.IGNORECASE),
    # "th" + number, but not a thickness such as "th20nm"
    "theta": re.compile(r"(?<![^\W\d_])(?:theta|th|\u03b8)[\s_=]*" + _NUM + r"(?![\d.]|\s?nm)", re.IGNORECASE),
}
AXIS_COLUMN_RE = {a: re.compile(rf"^\W*{a}\s*(?:\(deg\))?$", re.IGNORECASE) for a in AXIS_NAME_RE}
FIXED_ANGLE_SPREAD = 1.0  # deg: more change than this inside a file = rotation scan


def angle_from_column(df, axis):
    """(angle, None) from a measured theta / phi column that is constant,
    (None, (from, to)) when the angle changes inside the file (rotation scan),
    (None, None) when there is no such column."""
    col = next((c for c in df.columns if AXIS_COLUMN_RE[axis].match(c)), None)
    if col is None or not df[col].dtype.is_numeric():
        return None, None
    v = df[col].to_numpy().astype(float)
    v = v[np.isfinite(v)]
    if not v.size:
        return None, None
    v = np.unwrap(v, period=360)  # 359.9 -> 0.1 is not a jump
    if np.ptp(v) > FIXED_ANGLE_SPREAD:
        return None, (v[0], v[-1])
    return round(float(np.median(v)), 2) + 0.0, None


def angle_from_name(path, axis):
    """(angle or None, note) of one axis from the folder name, then the file name:
    "th15_ph0", or "30deg" which can be either axis."""
    folder = os.path.basename(os.path.dirname(os.path.abspath(path)))
    found = []
    for text in (folder, _stem(path)):
        m = AXIS_NAME_RE[axis].search(text) or ANGLE_RE.search(text)
        found.append(float(m.group(1)) if m else None)
    in_folder, in_file = found
    if in_folder is not None and in_file is not None and in_folder != in_file:
        return in_folder, f"folder says {in_folder:g}, file name says {in_file:g}"
    return (in_folder if in_folder is not None else in_file), ""


def read_angles(path, df):
    """{"phi": (angle or None, note), "theta": ..., "measured": axes that have a
    column, "rotation": text if the sample was rotated inside this file}."""
    out = {"measured": set(), "rotation": ""}
    for axis in AXIS_NAME_RE:
        measured, moved = angle_from_column(df, axis)
        named, note = angle_from_name(path, axis)
        if moved is not None:
            out["rotation"] = (f"{axis} runs from {moved[0]:.0f} to {moved[1]:.0f} deg inside the file "
                               "(rotation scan: use new polar plotter.py)")
        if measured is not None:
            out["measured"].add(axis)
            off = 0 if named is None else abs((measured - named + 180) % 360 - 180)
            named, note = measured, (f"measured {measured:g}, name says {named:g}"
                                     if off > FIXED_ANGLE_SPREAD else "")
        out[axis] = (named, note)
    return out


def choose_axis(choice, angles):
    """"phi" / "theta" for a list of read_angles() results. Auto = the angle that
    differs between the files; phi when both or neither do."""
    if choice != "Auto":
        return choice.lower()
    values = {a: {round(d[a][0]) for d in angles if d[a][0] is not None} for a in AXIS_NAME_RE}
    if len(values["theta"]) > 1 and len(values["phi"]) <= 1:
        return "theta"
    return "theta" if values["theta"] and not values["phi"] else "phi"


def theta_tick_degrees(step, t_min=None, t_max=None):
    """Angular tick positions: the full circle, or only inside the theta window
    (a window of -90..90 needs ticks at -90, -60 ..., not at 270, 300 ...)."""
    if t_min is None or t_max is None:
        return np.arange(0, 360, step)
    ticks = np.arange(np.ceil(t_min / step - 1e-9) * step, t_max + step * 1e-6, step)
    # full turn: first and last tick are the same direction
    return ticks[:-1] if ticks.size > 1 and ticks[-1] - ticks[0] >= 360 - 1e-9 else ticks


def drop_footer_rows(df):
    """Remove text lines after the data ("# end of data"). They make the whole
    first column load as text, so it can't be plotted; turn it back to numbers."""
    first = df.columns[0]
    if df[first].dtype == pl.String and df.width > 1:
        not_number = pl.col(first).str.strip_chars().cast(pl.Float64, strict=False).is_null()
        no_data = pl.all_horizontal(pl.col(c).is_null() for c in df.columns[1:])
        df = df.filter(~(not_number & no_data))
    fixes = []
    for name in df.columns:
        if df[name].dtype == pl.String:
            col = df[name].str.strip_chars()
            num = col.cast(pl.Float64, strict=False)
            filled = (col != "").fill_null(False)
            if filled.any() and num.filter(filled).null_count() == 0:
                fixes.append(num.alias(name))
    return df.with_columns(fixes) if fixes else df


def value_at_x(xs, ys, x_target, mode="Linear interpolation"):
    """Value of y at x_target. xs need not be sorted; mode picks interp/nearest."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    mask = np.isfinite(xs) & np.isfinite(ys)
    xs, ys = xs[mask], ys[mask]
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    if mode == "Nearest row":
        return float(ys[np.argmin(np.abs(xs - x_target))])
    return float(np.interp(x_target, xs, ys))


def parse_r_range(r_min_text, r_max_text):
    """Manual polar R range from two text fields ('' = that side autoscales).
    Returns (r_min, r_max) with None for blank sides; raises ValueError on
    non-numeric input or min >= max."""
    def _num(text, what):
        text = (text or "").strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"{what} must be a number or blank")
    r_min = _num(r_min_text, "R min")
    r_max = _num(r_max_text, "R max")
    if r_min is not None and r_max is not None and r_min >= r_max:
        raise ValueError("R min must be smaller than R max")
    return r_min, r_max


def parse_theta_range(t_min_text, t_max_text):
    """Theta window in degrees. Both blank = full circle, returns (None, None).
    One-sided input raises ValueError (matplotlib needs both or neither)."""
    t_min, t_max = parse_r_range(t_min_text, t_max_text)
    if (t_min is None) != (t_max is None):
        raise ValueError("Theta window needs both min and max (or both blank)")
    return t_min, t_max


class AngularPolarPlotter:
    """Polar slice plotter: one CSV per angle, radius = value at chosen x."""

    def __init__(self, root):
        self.root = root
        self.root.title("Angular Polar Slicer")

        try:
            screen_width = self.root.winfo_screenwidth()
            screen_height = self.root.winfo_screenheight()
            w = min(1300, int(screen_width * 0.85))
            h = min(900, int(screen_height * 0.85))
            x_pos = (screen_width - w) // 2
            y_pos = (screen_height - h) // 2
            self.root.geometry(f"{w}x{h}+{x_pos}+{y_pos}")
        except Exception:
            self.root.geometry("1150x750")
        self.root.minsize(950, 600)

        self.screen_width = self.root.winfo_screenwidth()
        self.screen_height = self.root.winfo_screenheight()

        self.files = []  # list of dicts: path, df, widgets
        # per-slice styles (color/width/linestyle/legend), keyed by "x=<value>"
        self.styles = {}
        self.skipped = {}  # file name -> why it is not in the plot
        # Name of the loaded/saved session file (shown in the window title
        # and on the plot, so you always know which session you are viewing)
        self.session_name = None

        # --- settings variables ---
        self.v_x_col = tk.StringVar()
        self.v_y_col = tk.StringVar()
        self.v_x_val = tk.StringVar()
        self.v_slice_mode = tk.StringVar(value=SLICE_MODES[0])
        self.v_theta_zero = tk.StringVar(value=POLAR_THETA_ZERO[0])
        self.v_direction = tk.StringVar(value=POLAR_DIRECTION[0])
        self.v_marker = tk.StringVar(value=POLAR_MARKERS[0])
        self.v_angle_display = tk.StringVar(value=ANGLE_DISPLAY[0])
        self.v_angle_axis = tk.StringVar(value=ANGLE_AXES[0])
        self.v_connect = tk.BooleanVar(value=True)
        self.v_close = tk.BooleanVar(value=False)
        self.v_r_offset = tk.BooleanVar(value=False)
        self.v_angle_labels = tk.BooleanVar(value=True)
        self.v_r_min = tk.StringVar()  # blank = autoscale that side
        self.v_r_max = tk.StringVar()
        self.v_theta_min = tk.StringVar()  # blank = full circle
        self.v_theta_max = tk.StringVar()
        self.v_title = tk.StringVar(value="Angular Dependence")

        # --- color settings (from Polar plotter) ---
        self.v_color_mode = tk.StringVar(value="Cycle")
        self.v_cmap_name = tk.StringVar(value="viridis")

        # --- text / legend ---
        self.v_legend = tk.StringVar()
        self.show_legend = tk.BooleanVar(value=True)
        self.show_grid = tk.BooleanVar(value=True)
        self.legend_columns = tk.StringVar(value="1")
        self.legend_draggable = tk.BooleanVar(value=False)

        # --- colors ---
        self.title_color = 'black'
        self.rlabel_color = 'black'
        self.tick_color = 'black'
        self.plot_bg_color = 'white'
        self.fig_bg_color = 'white'
        self.legend_fill_color = 'white'
        self.legend_frame_color = 'black'
        self.polar_gridline_color = 'gray'

        # --- fonts ---
        self.v_font_fam = tk.StringVar(value="Arial")
        self.v_t_size = tk.StringVar(value="14")
        self.v_l_size = tk.StringVar(value="12")
        self.v_leg_size = tk.StringVar(value="10")
        self.v_tick_size = tk.StringVar(value="10")

        # --- data transformation / extra polar settings ---
        self.v_theta_div = tk.StringVar(value="1")
        self.v_r_div = tk.StringVar(value="1")
        self.v_r_label = tk.StringVar()
        self.v_r_gridlines = tk.StringVar()
        self.v_fill = tk.BooleanVar(value=False)
        self.v_fill_alpha = tk.StringVar(value="0.25")

        self._synced_value = None  # where the program put the slider
        self._build_ui()

    # ==================== UI ====================
    def _build_ui(self):
        right = ttk.Frame(self.root, padding=4)
        right.pack(side='right', fill='both', expand=True)

        # ---- left panel: fully scrollable (small laptops) ----
        left_area = ttk.Frame(self.root)
        left_area.pack(side='left', fill='y')
        self.panel_canvas = tk.Canvas(left_area, highlightthickness=0, width=410)
        panel_scroll = ttk.Scrollbar(left_area, orient='vertical', command=self.panel_canvas.yview)
        left = ttk.Frame(self.panel_canvas, padding=8)
        left.bind(
            "<Configure>",
            lambda e: self.panel_canvas.configure(scrollregion=self.panel_canvas.bbox("all")))
        self._panel_win = self.panel_canvas.create_window((0, 0), window=left, anchor='nw')
        self.panel_canvas.bind(
            "<Configure>",
            lambda e: self.panel_canvas.itemconfigure(self._panel_win, width=e.width))
        self.panel_canvas.configure(yscrollcommand=panel_scroll.set)
        self.panel_canvas.pack(side='left', fill='both', expand=True)
        panel_scroll.pack(side='right', fill='y')
        # one global wheel handler: scroll whichever area the pointer is over
        # (file list if over it, otherwise the settings panel)
        self.root.bind_all("<MouseWheel>", self._on_wheel)

        # ---- left panel content ----
        ttk.Button(left, text="Load CSV Files...", command=self.load_files).pack(fill='x', pady=2)
        ttk.Button(left, text="Add Angle Folder...", command=self.load_folder).pack(fill='x', pady=2)
        ttk.Button(left, text="Remove Unchecked", command=self.remove_unchecked).pack(fill='x', pady=2)
        sess = ttk.Frame(left)
        sess.pack(fill='x', pady=2)
        ttk.Button(sess, text="Save Session", command=self.save_session).pack(side='left', fill='x', expand=True, padx=1)
        ttk.Button(sess, text="Load Session", command=self.load_session).pack(side='left', fill='x', expand=True, padx=1)
        if dnd_available(self.root):
            ttk.Label(left, text="Tip: you can also drag files, angle folders or a\n"
                                 "session (.json) from Explorer onto this window.",
                      foreground='gray', font=('Arial', 8)).pack(anchor='w', pady=(2, 0))

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        ttk.Label(left, text="Files (uncheck to skip, angle editable)",
                  font=('Arial', 10, 'bold')).pack(anchor='w')

        af = ttk.Frame(left)
        af.pack(fill='x', pady=(0, 2))
        ttk.Label(af, text="Angle:").pack(side='left')
        axis_combo = ttk.Combobox(af, textvariable=self.v_angle_axis, values=ANGLE_AXES,
                                  state='readonly', width=7)
        axis_combo.pack(side='left', padx=4)
        axis_combo.bind("<<ComboboxSelected>>",
                        lambda e: (self.refresh_file_rows(), self.update_plot()))
        self.angle_info = ttk.Label(af, text="", foreground='gray', font=('Arial', 8))
        self.angle_info.pack(side='left')

        file_area = ttk.Frame(left)
        file_area.pack(fill='both', expand=True)
        self.file_canvas = tk.Canvas(file_area, highlightthickness=0, height=180)
        file_scroll = ttk.Scrollbar(file_area, orient='vertical', command=self.file_canvas.yview)
        self.file_inner = ttk.Frame(self.file_canvas)
        self.file_inner.bind(
            "<Configure>",
            lambda e: self.file_canvas.configure(scrollregion=self.file_canvas.bbox("all")))
        self._file_win = self.file_canvas.create_window((0, 0), window=self.file_inner, anchor='nw')
        # keep inner frame the same width as the canvas so long rows don't
        # force the canvas (and the whole window) to grow instead of scrolling
        self.file_canvas.bind(
            "<Configure>",
            lambda e: self.file_canvas.itemconfigure(self._file_win, width=e.width))
        self.file_canvas.configure(yscrollcommand=file_scroll.set)
        self.file_canvas.pack(side='left', fill='both', expand=True)
        file_scroll.pack(side='right', fill='y')
        self.status_label = ttk.Label(left, text="", foreground='#b00000', font=('Arial', 8),
                                      wraplength=380, justify='left')
        self.status_label.pack(anchor='w')

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        f = ttk.Frame(left)
        f.pack(fill='x', pady=1)
        ttk.Label(f, text="X column:", width=12).pack(side='left')
        self.x_col_combo = ttk.Combobox(f, textvariable=self.v_x_col, state='readonly')
        self.x_col_combo.pack(side='left', fill='x', expand=True)
        self.x_col_combo.bind(
            "<<ComboboxSelected>>", lambda e: (self.update_x_range_label(), self.update_plot()))
        f = ttk.Frame(left)
        f.pack(fill='x', pady=1)
        ttk.Label(f, text="Y column:", width=12).pack(side='left')
        self.y_col_combo = ttk.Combobox(f, textvariable=self.v_y_col, state='readonly')
        self.y_col_combo.pack(side='left', fill='x', expand=True)
        ttk.Label(left, text="X value(s) to slice at\n(comma-separated for several):").pack(anchor='w')
        ttk.Entry(left, textvariable=self.v_x_val).pack(fill='x')
        # smooth x slider: drag or focus + arrow keys
        self.x_slider = tk.Scale(left, from_=0, to=1, orient='horizontal',
                                 showvalue=False, resolution=0.001,
                                 command=self._on_slider)
        self.x_slider.pack(fill='x')
        ttk.Label(left, text="slider: drag it, or click it then use Left/Right arrows",
                  foreground='gray', font=('Arial', 8)).pack(anchor='w')
        self.x_range_label = ttk.Label(left, text="x range: (no files loaded)",
                                       foreground='gray', font=('Arial', 8))
        self.x_range_label.pack(anchor='w')
        for mode in SLICE_MODES:
            ttk.Radiobutton(left, text=mode, variable=self.v_slice_mode, value=mode).pack(anchor='w')

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        self._combo_row(left, "Theta zero:", self.v_theta_zero, POLAR_THETA_ZERO)
        self._combo_row(left, "Direction:", self.v_direction, POLAR_DIRECTION)
        self._combo_row(left, "Marker:", self.v_marker, POLAR_MARKERS)
        self._combo_row(left, "Angle display:", self.v_angle_display, ANGLE_DISPLAY)
        ttk.Checkbutton(left, text="Connect points (sorted by angle)", variable=self.v_connect).pack(anchor='w')
        ttk.Checkbutton(left, text="Close circle (append first point)", variable=self.v_close).pack(anchor='w')
        ttk.Checkbutton(left, text="Offset R (subtract min value)", variable=self.v_r_offset).pack(anchor='w')
        ttk.Checkbutton(left, text="Show angle labels", variable=self.v_angle_labels,
                        command=self.update_plot).pack(anchor='w')
        rf = ttk.Frame(left)
        rf.pack(fill='x', pady=1)
        ttk.Label(rf, text="R min:", width=6).pack(side='left')
        ttk.Entry(rf, textvariable=self.v_r_min, width=7).pack(side='left', padx=(0, 4))
        ttk.Label(rf, text="R max:", width=6).pack(side='left')
        ttk.Entry(rf, textvariable=self.v_r_max, width=7).pack(side='left')
        ttk.Label(rf, text="(blank = auto)", foreground='gray',
                  font=('Arial', 8)).pack(side='left', padx=2)
        tf = ttk.Frame(left)
        tf.pack(fill='x', pady=1)
        ttk.Label(tf, text="Theta min:", width=8).pack(side='left')
        ttk.Entry(tf, textvariable=self.v_theta_min, width=7).pack(side='left', padx=(0, 4))
        ttk.Label(tf, text="Theta max:", width=8).pack(side='left')
        ttk.Entry(tf, textvariable=self.v_theta_max, width=7).pack(side='left')
        ttk.Label(tf, text="(deg, blank = full circle)", foreground='gray',
                  font=('Arial', 8)).pack(side='left', padx=2)
        ttk.Label(left, text="Title:").pack(anchor='w')
        ttk.Entry(left, textvariable=self.v_title).pack(fill='x')

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        cm = ttk.Frame(left)
        cm.pack(fill='x', pady=1)
        ttk.Label(cm, text="Color Mode:", width=12).pack(side='left')
        c_mode = ttk.Combobox(cm, textvariable=self.v_color_mode, values=["Cycle", "Gradient"],
                              state='readonly', width=10)
        c_mode.pack(side='left', padx=(0, 4))
        c_mode.bind("<<ComboboxSelected>>", lambda e: self.update_plot())
        c_map = ttk.Combobox(cm, textvariable=self.v_cmap_name, values=COLORMAPS,
                             state='readonly')
        c_map.pack(side='left', fill='x', expand=True)
        c_map.bind("<<ComboboxSelected>>", lambda e: self.update_plot())

        ttk.Checkbutton(left, text="Fill area under curve", variable=self.v_fill,
                        command=self.update_plot).pack(anchor='w', pady=(4, 0))
        gf = ttk.Frame(left)
        gf.pack(fill='x')
        ttk.Checkbutton(gf, text="Show Grid", variable=self.show_grid,
                        command=self.update_plot).pack(side='left')
        ttk.Checkbutton(gf, text="Show Legend", variable=self.show_legend,
                        command=self.update_plot).pack(side='left', padx=8)

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        ttk.Label(left, text="CONFIGURATION", font=('Arial', 10, 'bold')).pack(anchor='w')
        btn_frame = ttk.Frame(left)
        btn_frame.pack(fill='x', pady=4)
        ttk.Button(btn_frame, text="Ranges & Data", command=self.open_ranges_dialog).grid(row=0, column=0, padx=2, pady=2, sticky='ew')
        ttk.Button(btn_frame, text="Styles", command=self.open_style_dialog).grid(row=0, column=1, padx=2, pady=2, sticky='ew')
        ttk.Button(btn_frame, text="Labels & Titles", command=self.open_labels_dialog).grid(row=1, column=0, padx=2, pady=2, sticky='ew')
        ttk.Button(btn_frame, text="Ticks & Fonts", command=self.open_ticks_dialog).grid(row=1, column=1, padx=2, pady=2, sticky='ew')
        btn_frame.columnconfigure(0, weight=1)
        btn_frame.columnconfigure(1, weight=1)

        ttk.Button(left, text="Update Plot", command=self.update_plot).pack(fill='x', pady=6)
        ttk.Button(left, text="Export Plot", command=self.export_plot).pack(fill='x', pady=2)
        # Enter anywhere in the panel also refreshes the plot
        self.root.bind("<Return>", lambda e: self.update_plot())

        # ---- right panel: matplotlib ----
        self.fig = plt.Figure(figsize=(7, 6))
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        NavigationToolbar2Tk(self.canvas, right)
        self.canvas.get_tk_widget().pack(fill='both', expand=True)
        self.ax = self.fig.add_subplot(111, projection='polar')

        # accept dropped files anywhere on the main areas of the window
        enable_file_drop(self.root,
                         [self.root, self.canvas.get_tk_widget(), self.panel_canvas,
                          left, self.file_canvas, self.file_inner],
                         self._on_files_dropped)

    def _combo_row(self, parent, label, var, values):
        f = ttk.Frame(parent)
        f.pack(fill='x', pady=1)
        ttk.Label(f, text=label, width=12).pack(side='left')
        ttk.Combobox(f, textvariable=var, values=values, state='readonly').pack(
            side='left', fill='x', expand=True)

    def _on_wheel(self, event):
        """Scroll the file list if the pointer is over it, else the settings panel."""
        steps = -event.delta // 120
        w = event.widget
        while w is not None:
            if w is self.file_canvas:
                self.file_canvas.yview_scroll(steps, "units")
                return
            if w is self.panel_canvas:
                self.panel_canvas.yview_scroll(steps, "units")
                return
            w = getattr(w, 'master', None)

    # ---------------------------------------------------------------
    # DIALOG SIZE HELPERS (from Polar plotter)
    # ---------------------------------------------------------------

    def get_dialog_size(self, width_pct=0.35, height_pct=0.8, max_width=None, max_height=None,
                         min_width=350, min_height=300):
        w = int(self.screen_width * width_pct)
        h = int(self.screen_height * height_pct)
        if max_width: w = min(max_width, w)
        if max_height: h = min(max_height, h)
        w = max(min_width, w)
        h = max(min_height, h)
        return w, h

    def create_scrollable_dialog(self, parent, title, width_pct=0.35, height_pct=0.8,
                                  max_width=None, max_height=None, min_width=350, min_height=300):
        d = tk.Toplevel(parent)
        d.title(title)
        w, h = self.get_dialog_size(width_pct, height_pct, max_width, max_height, min_width, min_height)
        w = max(w, 450)
        d.geometry(f"{w}x{h}")
        d.transient(parent)

        main_container = ttk.Frame(d)
        main_container.pack(fill='both', expand=True)

        btn_container = ttk.Frame(main_container)
        btn_container.pack(side='bottom', fill='x', pady=10, padx=10)

        canvas = tk.Canvas(main_container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_container, orient="vertical", command=canvas.yview)
        content_frame = ttk.Frame(canvas, padding=10)

        content_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=content_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        def on_mw(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<MouseWheel>", on_mw)
        content_frame.bind("<MouseWheel>", on_mw)

        def on_close():
            canvas.unbind("<MouseWheel>")
            content_frame.unbind("<MouseWheel>")
            d.destroy()
        d.protocol("WM_DELETE_WINDOW", on_close)

        return d, content_frame, canvas, main_container, btn_container

    # ---------------------------------------------------------------
    # RANGES & DATA DIALOG
    # ---------------------------------------------------------------

    def open_ranges_dialog(self):
        d, frame, cv, main_container, btn_container = self.create_scrollable_dialog(
            self.root, "Ranges & Data Transformation", width_pct=0.40, height_pct=0.7,
            max_width=520, max_height=600, min_width=440, min_height=440)

        def add_entry(parent, txt, var, width=15):
            f = ttk.Frame(parent); f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=width).pack(side='left')
            ttk.Entry(f, textvariable=var).pack(side='right', expand=True, fill='x')

        ttk.Label(frame, text="Data Transformation (Divide by)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(frame, "Divide Theta (angles):", self.v_theta_div)
        add_entry(frame, "Divide R:", self.v_r_div)

        ttk.Separator(frame, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(frame, text="R-Axis Range", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(frame, "R Min:", self.v_r_min)
        add_entry(frame, "R Max:", self.v_r_max)

        ttk.Separator(frame, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(frame, text="Theta Window (degrees, in plot coordinates)",
                  font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        ttk.Label(frame, text="Leave blank to show the full 360° circle.",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(anchor='w')
        add_entry(frame, "Theta Min:", self.v_theta_min)
        add_entry(frame, "Theta Max:", self.v_theta_max)

        ttk.Separator(frame, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(frame, text="Custom R Gridlines (comma-separated, blank = auto)",
                  font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(frame, "R Gridlines:", self.v_r_gridlines)

        ttk.Separator(frame, orient='horizontal').pack(fill='x', pady=10)
        add_entry(frame, "Fill Alpha:", self.v_fill_alpha)

        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Reset Ranges", command=self.reset_ranges, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)

    def reset_ranges(self):
        for v in [self.v_r_min, self.v_r_max, self.v_theta_min, self.v_theta_max, self.v_r_gridlines]:
            v.set("")
        self.v_theta_div.set("1")
        self.v_r_div.set("1")
        self.update_plot()

    # ---------------------------------------------------------------
    # STYLE DIALOG (per-slice: one curve per X target)
    # ---------------------------------------------------------------

    def open_style_dialog(self):
        try:
            x_targets = [float(v.strip()) for v in self.v_x_val.get().split(',') if v.strip()]
        except ValueError:
            x_targets = []
        if not x_targets:
            return messagebox.showinfo("Info", "Enter at least one X value to slice at first.")
        pairs = [f"x={t:g}" for t in x_targets]

        d, fr, cv, main_container, btn_container = self.create_scrollable_dialog(
            self.root, "Style Config", width_pct=0.55, height_pct=0.7,
            max_width=900, max_height=650, min_width=650, min_height=300)

        ttk.Label(fr, text="Series").grid(row=0, column=0, padx=5, pady=5)
        ttk.Label(fr, text="Color").grid(row=0, column=1, padx=5, pady=5)
        ttk.Label(fr, text="Width").grid(row=0, column=2, padx=5, pady=5)
        ttk.Label(fr, text="Type").grid(row=0, column=3, padx=5, pady=5)
        ttk.Label(fr, text="Legend").grid(row=0, column=4, padx=5, pady=5)
        r = 1

        def pick_c(btn, k):
            c = colorchooser.askcolor(parent=d)[1]
            if c:
                self.styles.setdefault(k, {})['color'] = c
                btn.config(bg=c)
                d.lift()

        def up_w(v, k):
            self.styles.setdefault(k, {})
            try:
                self.styles[k]['width'] = float(v)
            except Exception:
                pass

        def up_ls(v, k):
            self.styles.setdefault(k, {})['linestyle'] = v

        def up_leg(v, k):
            self.styles.setdefault(k, {})['legend'] = v.get()

        for k in pairs:
            st = self.styles.get(k, {})
            c = st.get('color', '#d3d3d3')
            w = st.get('width', 2.0)
            ls = st.get('linestyle', '-')
            ttk.Label(fr, text=k).grid(row=r, column=0, padx=5, sticky='w')
            btn = tk.Button(fr, text=" ", bg=c, width=4)
            btn.config(command=lambda b=btn, kk=k: pick_c(b, kk))
            btn.grid(row=r, column=1, padx=2)
            wv = tk.StringVar(value=str(w))
            wv.trace("w", lambda n, i, m, v=wv, kk=k: up_w(v.get(), kk))
            ttk.Entry(fr, textvariable=wv, width=6).grid(row=r, column=2)
            lsb = ttk.Combobox(fr, values=['-', '--', '-.', ':'], width=5, state='readonly')
            lsb.set(ls)
            lsb.bind("<<ComboboxSelected>>", lambda e, b=lsb, kk=k: up_ls(b.get(), kk))
            lsb.grid(row=r, column=3)
            leg_val = tk.StringVar(value=st.get('legend', ''))
            ttk.Entry(fr, textvariable=leg_val, width=18).grid(row=r, column=4, padx=5)
            leg_val.trace("w", lambda n, i, m, v=leg_val, kk=k: up_leg(v.get(), kk))
            r += 1

        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)

    # ==================== FILE HANDLING ====================
    def _load_excel(self, filepath):
        try:
            import openpyxl  # noqa: F401  (presence check only)
        except ImportError:
            raise ImportError("Excel support requires 'openpyxl'.\nInstall it with:  pip install openpyxl")
        return pl.read_excel(filepath)

    def load_files(self):
        paths = filedialog.askopenfilenames(
            title="Select angle-scan data file(s)",
            filetypes=[("Data files", "*.csv *.xlsx *.xls"),
                       ("CSV files", "*.csv"),
                       ("Excel files", "*.xlsx *.xls"),
                       ("All files", "*.*")])
        if paths:
            self._add_files(paths)

    def _add_files(self, paths):
        """Load data files (CSV/Excel) and add them to the file list."""
        for p in paths:
            try:
                ext = os.path.splitext(p)[1].lower()
                df = self._load_excel(p) if ext in ('.xlsx', '.xls') else drop_footer_rows(read_data_csv(p))
            except Exception as e:
                messagebox.showerror("Load Error", f"{os.path.basename(p)}:\n{e}")
                continue
            if df.height == 0 or df.width < 2:
                messagebox.showwarning("Skipped", f"{os.path.basename(p)}: no data columns")
                continue
            self.files.append({"path": p, "df": df, "widgets": {}})
        self.refresh_file_rows()
        self.refresh_x_columns()
        self.update_plot()

    def _on_files_dropped(self, paths):
        """Files / folders / a session dragged onto the window."""
        data, sessions = split_dropped_paths(paths)
        if sessions:
            if self.files and not messagebox.askyesno(
                    "Load Session",
                    f"Load session '{os.path.basename(sessions[0])}'?\n"
                    "This replaces the files and settings currently shown."):
                return
            self.load_session(sessions[0])
            return
        if not data:
            messagebox.showinfo("Nothing to load",
                                "Drop CSV / Excel files, a folder containing them, "
                                "or a saved session (.json).")
            return
        # skip files that are already in the list
        new = []
        for p in data:
            if not any(same_path(p, e["path"]) for e in self.files) and \
                    not any(same_path(p, q) for q in new):
                new.append(p)
        if not new:
            messagebox.showinfo("Already loaded", "Those files are already in the list.")
            return
        self._add_files(new)

    def load_folder(self):
        """Pick a folder; every CSV / Excel file directly inside is added."""
        folder = filedialog.askdirectory(title="Select an angle folder")
        if not folder:
            return
        paths, _ = split_dropped_paths([folder])
        if not paths:
            messagebox.showwarning("No data files", f"No CSV / Excel files directly inside:\n{folder}")
            return
        self._add_files(paths)

    # ---------------------------------------------------------------
    # LABELS & TITLES DIALOG
    # ---------------------------------------------------------------

    def open_labels_dialog(self):
        d, frame, cv, main_container, btn_container = self.create_scrollable_dialog(
            self.root, "Labels, Titles & Colors", width_pct=0.42, height_pct=0.7,
            max_width=560, max_height=600, min_width=460, min_height=440)
        notebook = ttk.Notebook(frame)
        notebook.pack(fill='both', expand=True)

        def add_entry(parent, txt, var, width=15):
            f = ttk.Frame(parent); f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=width).pack(side='left')
            ttk.Entry(f, textvariable=var).pack(side='right', expand=True, fill='x')

        def choose_col(attr, btn):
            c = colorchooser.askcolor(parent=d)[1]
            if c:
                setattr(self, attr, c)
                btn.config(bg=c)
                d.lift()

        def add_col(parent, txt, attr, default):
            f = ttk.Frame(parent); f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=18).pack(side='left')
            b = tk.Button(f, text=" ", bg=default, width=8)
            b.config(command=lambda: choose_col(attr, b))
            b.pack(side='right')

        tab_text = ttk.Frame(notebook, padding=10)
        notebook.add(tab_text, text="Text")
        add_entry(tab_text, "Plot Title:", self.v_title)
        add_entry(tab_text, "R Label:", self.v_r_label)
        ttk.Separator(tab_text, orient='horizontal').pack(fill='x', pady=10)
        add_entry(tab_text, "Legend (csv):", self.v_legend)
        ttk.Checkbutton(tab_text, text="Show Legend", variable=self.show_legend,
                        command=self.update_plot).pack(pady=2, anchor='w')
        ttk.Checkbutton(tab_text, text="Show Grid", variable=self.show_grid,
                        command=self.update_plot).pack(pady=2, anchor='w')

        tab_colors = ttk.Frame(notebook, padding=10)
        notebook.add(tab_colors, text="Colors")
        add_col(tab_colors, "Title Color:", "title_color", self.title_color)
        add_col(tab_colors, "R Label Color:", "rlabel_color", self.rlabel_color)
        add_col(tab_colors, "Tick Color:", "tick_color", self.tick_color)
        ttk.Separator(tab_colors, orient='horizontal').pack(fill='x', pady=10)
        add_col(tab_colors, "Plot Background:", "plot_bg_color", self.plot_bg_color)
        add_col(tab_colors, "Figure Background:", "fig_bg_color", self.fig_bg_color)
        add_col(tab_colors, "Legend Fill:", "legend_fill_color", self.legend_fill_color)
        add_col(tab_colors, "Legend Frame:", "legend_frame_color", self.legend_frame_color)
        add_col(tab_colors, "Polar Gridlines:", "polar_gridline_color", self.polar_gridline_color)

        tab_legend = ttk.Frame(notebook, padding=10)
        notebook.add(tab_legend, text="Legend")
        col_frame = ttk.Frame(tab_legend); col_frame.pack(fill='x', pady=2)
        ttk.Label(col_frame, text="Legend Columns:", width=15).pack(side='left')
        ttk.Combobox(col_frame, textvariable=self.legend_columns, values=[str(i) for i in range(1, 9)],
                     width=10, state='readonly').pack(side='left')
        ttk.Checkbutton(tab_legend, text="Draggable Legend", variable=self.legend_draggable).pack(pady=8, anchor='w')

        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)

    # ---------------------------------------------------------------
    # TICKS & FONTS DIALOG
    # ---------------------------------------------------------------

    def open_ticks_dialog(self):
        d, frame, cv, main_container, btn_container = self.create_scrollable_dialog(
            self.root, "Ticks & Fonts", width_pct=0.36, height_pct=0.55,
            max_width=480, max_height=450, min_width=400, min_height=350)

        ttk.Label(frame, text="Font Settings", font=('Arial', 10, 'bold')).pack(anchor='w')

        def add_sz(parent, txt, var):
            f = ttk.Frame(parent); f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt).pack(side='left')
            ttk.Entry(f, textvariable=var, width=10).pack(side='right')

        f_fam = ttk.Frame(frame); f_fam.pack(fill='x', pady=2)
        ttk.Label(f_fam, text="Font Family:").pack(side='left')
        from matplotlib.font_manager import fontManager
        available_fonts = sorted(set(f.name for f in fontManager.ttflist))
        ttk.Combobox(f_fam, textvariable=self.v_font_fam, values=available_fonts, width=22).pack(side='right')

        add_sz(frame, "Title Size:", self.v_t_size)
        add_sz(frame, "R Label Size:", self.v_l_size)
        add_sz(frame, "Legend Size:", self.v_leg_size)
        add_sz(frame, "Tick Size:", self.v_tick_size)

        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)

    # ==================== SESSION ====================
    _SESSION_COLORS = ["title_color", "rlabel_color", "tick_color", "plot_bg_color", "fig_bg_color",
                       "legend_fill_color", "legend_frame_color", "polar_gridline_color"]

    def _session_settings(self):
        return {
            "x_col": self.v_x_col.get(), "y_col": self.v_y_col.get(),
            "x_val": self.v_x_val.get(), "slice_mode": self.v_slice_mode.get(),
            "theta_zero": self.v_theta_zero.get(), "direction": self.v_direction.get(),
            "marker": self.v_marker.get(), "angle_display": self.v_angle_display.get(),
            "angle_axis": self.v_angle_axis.get(),
            "connect": self.v_connect.get(),
            "close": self.v_close.get(), "r_offset": self.v_r_offset.get(),
            "angle_labels": self.v_angle_labels.get(), "title": self.v_title.get(),
            "r_min": self.v_r_min.get(), "r_max": self.v_r_max.get(),
            "theta_min": self.v_theta_min.get(), "theta_max": self.v_theta_max.get(),
            "color_mode": self.v_color_mode.get(), "colormap": self.v_cmap_name.get(),
            "legend_csv": self.v_legend.get(),
            "show_legend": self.show_legend.get(), "show_grid": self.show_grid.get(),
            "legend_columns": self.legend_columns.get(),
            "legend_draggable": self.legend_draggable.get(),
            "theta_div": self.v_theta_div.get(), "r_div": self.v_r_div.get(),
            "r_label": self.v_r_label.get(), "r_gridlines": self.v_r_gridlines.get(),
            "fill": self.v_fill.get(), "fill_alpha": self.v_fill_alpha.get(),
            "font_fam": self.v_font_fam.get(),
            "t_size": self.v_t_size.get(), "l_size": self.v_l_size.get(),
            "leg_size": self.v_leg_size.get(), "tick_size": self.v_tick_size.get(),
            "colors": {n: getattr(self, n) for n in self._SESSION_COLORS},
        }

    def save_session(self):
        path = filedialog.asksaveasfilename(
            title="Save Session", defaultextension=".json",
            filetypes=[("JSON session", "*.json")])
        if not path:
            return
        try:
            files = []
            for e in self.files:
                w = e["widgets"]
                files.append({
                    "path": e["path"],
                    "angle": w["angle_var"].get() if w.get("angle_var") else "",
                    "keep": bool(w["keep_var"].get()) if w.get("keep_var") else True,
                    "typed": bool(e.get("typed")),
                    "columns": list(e["df"].columns),
                    "rows": e["df"].rows(),
                })
            out = {"settings": self._session_settings(), "styles": self.styles, "files": files}
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(out, f)
            # the on-screen state now IS this session file
            self.session_name = os.path.basename(path)
            self.root.title(f"Angular Polar Slicer — {self.session_name}")
            messagebox.showinfo("Session Saved", f"Saved {len(files)} file(s) to:\n{path}")
        except Exception as e:
            messagebox.showerror("Save Error", str(e))

    def load_session(self, path=None):
        if path is None:  # button: ask; drag & drop passes the path directly
            path = filedialog.askopenfilename(
                title="Load Session", filetypes=[("JSON session", "*.json")])
        if not path:
            return
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            # remember which session is loaded (shown in title + on the plot)
            self.session_name = os.path.basename(path)
            self.root.title(f"Angular Polar Slicer — {self.session_name}")
            import polars as pl
            self.files = []
            for rec in data.get("files", []):
                cols = rec["columns"]
                rows = rec["rows"]
                df = pl.DataFrame({c: [r[i] for r in rows] for i, c in enumerate(cols)})
                # older sessions: treat every saved angle as typed, so it stays
                self.files.append({"path": rec.get("path", "?"), "df": df,
                                   "typed": rec.get("typed", True),
                                   "widgets": {"session_angle": rec.get("angle", ""),
                                               "session_keep": rec.get("keep", True)}})
            s = data.get("settings", {})
            self.styles = {k: dict(v) for k, v in data.get("styles", {}).items()}
            for key, var in [
                ("x_val", self.v_x_val), ("slice_mode", self.v_slice_mode),
                ("theta_zero", self.v_theta_zero), ("direction", self.v_direction),
                ("marker", self.v_marker), ("title", self.v_title),
                ("angle_display", self.v_angle_display), ("angle_axis", self.v_angle_axis),
                ("x_col", self.v_x_col), ("y_col", self.v_y_col),
                ("r_min", self.v_r_min), ("r_max", self.v_r_max),
                ("theta_min", self.v_theta_min), ("theta_max", self.v_theta_max),
                ("color_mode", self.v_color_mode), ("colormap", self.v_cmap_name),
                ("legend_csv", self.v_legend), ("legend_columns", self.legend_columns),
                ("theta_div", self.v_theta_div), ("r_div", self.v_r_div),
                ("r_label", self.v_r_label), ("r_gridlines", self.v_r_gridlines),
                ("fill_alpha", self.v_fill_alpha),
                ("font_fam", self.v_font_fam),
                ("t_size", self.v_t_size), ("l_size", self.v_l_size),
                ("leg_size", self.v_leg_size), ("tick_size", self.v_tick_size),
            ]:
                if key in s:  # also when saved blank: blank = automatic
                    var.set(s[key])
            for n, c in s.get("colors", {}).items():  # missing in older sessions
                if n in self._SESSION_COLORS and c:
                    setattr(self, n, c)
            for key, var in [
                ("connect", self.v_connect), ("close", self.v_close),
                ("r_offset", self.v_r_offset), ("angle_labels", self.v_angle_labels),
                ("show_legend", self.show_legend), ("show_grid", self.show_grid),
                ("legend_draggable", self.legend_draggable),
                ("fill", self.v_fill),
            ]:
                if key in s:
                    var.set(bool(s[key]))
            self.refresh_file_rows()  # rebuilds widgets from session_angle/_keep
            self.refresh_x_columns()
            self.update_plot()
            messagebox.showinfo("Session Loaded", f"Loaded {len(self.files)} file(s).")
        except Exception as e:
            messagebox.showerror("Load Error", str(e))

    def remove_unchecked(self):
        self.files = [e for e in self.files
                      if e["widgets"].get("keep_var") and e["widgets"]["keep_var"].get()]
        self.refresh_file_rows()
        self.refresh_x_columns()
        self.update_plot()

    def refresh_file_rows(self):
        for w in self.file_inner.winfo_children():
            w.destroy()
        self._assign_angles()
        for entry in self.files:
            row = ttk.Frame(self.file_inner)
            row.pack(fill='x', pady=1)
            sw = entry["widgets"]
            # keep what the user already set (checkbox / typed angle) when the
            # list is rebuilt after adding more files; fall back to session data
            if sw.get("keep_var") is not None:
                keep = tk.BooleanVar(value=bool(sw["keep_var"].get()))
                typed = sw["angle_var"].get()
            else:
                keep = tk.BooleanVar(value=bool(sw.get("session_keep", True)))
                typed = sw.get("session_angle", "") or ""
            found = entry.get("angle")
            angle = tk.StringVar(value=typed if entry.get("typed")
                                 else "" if found is None else f"{found:g}")
            ttk.Checkbutton(row, variable=keep).pack(side='left')
            mark = ttk.Label(row, text="?" if entry.get("angle_note") else "", width=2,
                             foreground='#b00000', font=('Arial', 10, 'bold'))
            mark.pack(side='left')
            ttk.Label(row, text=os.path.basename(entry["path"]), width=25,
                      anchor='w', relief='groove').pack(side='left', padx=1, fill='x', expand=True)
            ttk.Label(row, text="angle:").pack(side='left')
            ttk.Entry(row, textvariable=angle, width=7).pack(side='left', padx=1)
            angle.trace_add("write", lambda *_, e=entry, m=mark: self._angle_edited(e, m))
            entry["widgets"] = {"row": row, "keep_var": keep, "angle_var": angle}
        self.skipped = {}
        self._update_status()

    def _assign_angles(self):
        """Angle of every file whose angle the user did not type himself:
        measured column first, then the names (see read_angles)."""
        if not self.files:
            self.angle_info.config(text="")
            return
        for e in self.files:
            if "angles" not in e:
                e["angles"] = read_angles(e["path"], e["df"])
        axis = choose_axis(self.v_angle_axis.get(), [e["angles"] for e in self.files])
        other = "theta" if axis == "phi" else "phi"
        n_measured = 0
        for e in self.files:
            if e.get("typed"):
                e["angle_note"] = ""
                continue
            found = e["angles"]
            e["angle"], e["angle_note"] = found[axis]
            if found["rotation"]:
                e["angle"], e["angle_note"] = None, found["rotation"]
            elif e["angle"] is None and found[other][0] is not None:
                e["angle_note"] = f"no {axis} in the file or its name"
            elif e["angle"] is None:
                e["angle"], e["angle_note"] = guess_angle(e["path"])
            elif axis in found["measured"]:
                n_measured += 1
        self.angle_info.config(text=f"{axis}, measured in {n_measured} of {len(self.files)} file(s)"
                               if n_measured else f"{axis}, from the names")

    def _angle_edited(self, entry, mark):
        """The user typed an angle: it no longer needs checking."""
        entry["typed"] = True
        entry["angle_note"] = ""
        mark.config(text="")
        self._update_status()

    def _update_status(self):
        """Red text under the file list: angles to check + files not plotted."""
        def listing(title, items):
            if not items:
                return []
            more = [f"  ... and {len(items) - 4} more"] if len(items) > 4 else []
            return [title] + [f"  {n}: {why}" for n, why in items[:4]] + more
        name = lambda e: os.path.basename(e["path"])
        lines = listing("Check these angles (marked ?):",
                        [(name(e), e["angle_note"]) for e in self.files if e.get("angle_note")])
        lines += listing("Not plotted:", list(self.skipped.items()))
        self.status_label.config(text="\n".join(lines))

    def refresh_x_columns(self):
        cols = list(self.files[0]["df"].columns) if self.files else []
        self.x_col_combo['values'] = cols
        self.y_col_combo['values'] = cols
        if cols and self.v_x_col.get() not in cols:
            # time(s) first: x is normally the second column. IV / VI files
            # start with the swept column itself.
            self.v_x_col.set(cols[1] if len(cols) > 1 and 'time' in cols[0].lower() else cols[0])
        if cols and self.v_y_col.get() not in cols:
            self.v_y_col.set(cols[-1] if 'time' in cols[0].lower() or len(cols) < 2 else cols[1])
        self.update_x_range_label()

    def update_x_range_label(self):
        """Show the x range of the currently chosen X column across all files."""
        if not self.files:
            self.x_range_label.config(text="x range: (no files loaded)")
            return
        try:
            lo, hi = np.inf, -np.inf
            for e in self.files:
                if self.v_x_col.get() not in e["df"].columns:
                    continue  # one odd file must not disable the slider
                xs = np.asarray(e["df"][self.v_x_col.get()].to_numpy(), dtype=float)
                xs = xs[np.isfinite(xs)]
                if xs.size:
                    lo, hi = min(lo, xs.min()), max(hi, xs.max())
            if np.isfinite(lo):
                self.x_range_label.config(text=f"x range in files: {lo:g} to {hi:g}")
                self._config_slider(lo, hi)
        except Exception:
            pass

    def _config_slider(self, lo, hi):
        self.x_lo, self.x_hi = lo, hi
        span = hi - lo
        step = span / 400.0 if span > 0 else 1.0
        self.x_slider.configure(from_=lo, to=hi, resolution=step)
        # keep the slider on the current typed value if it is inside the range
        try:
            val = float(self.v_x_val.get())
            if lo <= val <= hi:
                self._sync_slider(val)
        except ValueError:
            pass

    def _sync_slider(self, val):
        """Move the slider to a typed value. Tk reports the move a moment later;
        _on_slider must not take that for a drag, or it would overwrite the
        typed text (and drop the other values of a list like "5, 10")."""
        self.x_slider.set(val)
        self._synced_value = self.x_slider.get()

    def _on_slider(self, value):
        val = float(value)
        if self._synced_value is not None and np.isclose(val, self._synced_value):
            return
        self._synced_value = None
        self.v_x_val.set(f"{val:g}")
        self.update_plot()

    # ==================== PLOTTING ====================
    def update_plot(self):
        # typed value(s): move the slider to the first one if it is in range
        try:
            first = float(self.v_x_val.get().split(',')[0])
            if getattr(self, 'x_lo', None) is not None and self.x_lo <= first <= self.x_hi:
                self._sync_slider(first)
        except ValueError:
            pass

        self.fig.clear()
        self.ax = self.fig.add_subplot(111, projection='polar')
        self.ax.set_theta_zero_location(POLAR_THETA_ZERO_MAP.get(self.v_theta_zero.get(), "N"))
        direction = -1 if self.v_direction.get() == "Clockwise" else 1
        self.ax.set_theta_direction(direction)

        # theta tick labels in the chosen angle convention
        disp = self.v_angle_display.get()
        tick_degs = np.arange(0, 360, 30)
        self.ax.set_xticks(np.deg2rad(tick_degs))
        self.ax.set_xticklabels([f"{format_angle_deg(d, disp):g}\u00b0" for d in tick_degs])

        def val(var, default=None):
            try:
                return float(var.get())
            except Exception:
                return default

        font = self.v_font_fam.get()
        t_sz = val(self.v_t_size, 14)
        l_sz = val(self.v_l_size, 12)
        leg_sz = val(self.v_leg_size, 10)
        tick_sz = val(self.v_tick_size, 10)

        try:
            x_targets = [float(v.strip()) for v in self.v_x_val.get().split(',') if v.strip()]
        except ValueError:
            self.ax.set_title("enter valid X value(s), e.g. 5 or 5, 10, 15", fontsize=10)
            self.canvas.draw()
            return
        if not x_targets:
            self.ax.set_title("enter at least one X value", fontsize=10)
            self.canvas.draw()
            return

        # manual R range: blank side(s) stay autoscaled
        try:
            r_min, r_max = parse_r_range(self.v_r_min.get(), self.v_r_max.get())
        except ValueError as e:
            self.ax.set_title(str(e), fontsize=10)
            self.canvas.draw()
            return

        # optional theta window (degrees): both blank = full circle
        try:
            theta_min, theta_max = parse_theta_range(self.v_theta_min.get(), self.v_theta_max.get())
        except ValueError as e:
            self.ax.set_title(str(e), fontsize=10)
            self.canvas.draw()
            return

        x_col = self.v_x_col.get()
        y_col = self.v_y_col.get()

        theta_f = val(self.v_theta_div, 1.0) or 1.0
        r_f = val(self.v_r_div, 1.0) or 1.0

        # series colors: cycle or colormap gradient (one curve per X target)
        total = len(x_targets)
        if self.v_color_mode.get() == "Gradient" and total > 0:
            cmap = plt.get_cmap(self.v_cmap_name.get())
            generated_colors = [cmap(x) for x in np.linspace(0, 1, total)] if total > 1 else [cmap(0.5)]
        else:
            cycle = plt.rcParams['axes.prop_cycle'].by_key()['color']
            generated_colors = [cycle[i % len(cycle)] for i in range(total)]

        fill_alpha = val(self.v_fill_alpha, 0.25)
        l_txt = self.v_legend.get().strip()
        cust_legs = [l.strip() for l in l_txt.split(',')] if l_txt else []

        marker = None if self.v_marker.get() == "None" else self.v_marker.get()
        lines, labels = [], []
        any_clamped = False
        plotted = 0

        self.skipped = {}
        for k, x_target in enumerate(x_targets):
            points = []  # (theta_deg, r)
            clamped = False
            for entry in self.files:
                w = entry["widgets"]
                if not (w and w.get("keep_var") and w["keep_var"].get()):
                    continue
                name = os.path.basename(entry["path"])
                try:
                    theta = float(w["angle_var"].get()) / theta_f
                except (ValueError, TypeError, ZeroDivisionError):
                    self.skipped[name] = "no valid angle"
                    continue
                df = entry["df"]
                if x_col not in df.columns or y_col not in df.columns:
                    self.skipped[name] = f"no column '{x_col if x_col not in df.columns else y_col}'"
                    continue
                try:
                    # rows with an empty X or Y cell are left out as whole rows
                    xs = np.asarray(df[x_col].to_numpy(), dtype=float)
                    ys = np.asarray(df[y_col].to_numpy(), dtype=float)
                    ok = np.isfinite(xs) & np.isfinite(ys)
                    xs, ys = xs[ok], ys[ok]
                    r = value_at_x(xs, ys, x_target, self.v_slice_mode.get())
                except (ValueError, TypeError):
                    self.skipped[name] = f"no numbers in '{x_col}' / '{y_col}'"
                    continue
                if x_target < xs.min() or x_target > xs.max():
                    clamped = True
                points.append((theta, r))
            any_clamped = any_clamped or clamped
            if not points:
                continue

            thetas = np.deg2rad([p[0] for p in points])
            rs = np.array([p[1] for p in points]) / r_f
            if self.v_r_offset.get():
                rs = rs - rs.min()

            order = np.argsort(thetas)
            thetas, rs = thetas[order], rs[order]

            # per-slice style overrides (Styles dialog), keyed by "x=<value>"
            sk = f"x={x_target:g}"
            st = self.styles.get(sk, {})
            c = st.get('color', generated_colors[k])
            w_line = st.get('width', 2.0)
            ls = st.get('linestyle', '-')
            style_leg = st.get('legend', '').strip()
            if style_leg:
                lbl = style_leg
            elif k < len(cust_legs) and cust_legs[k]:
                lbl = cust_legs[k]
            else:
                lbl = f"x = {x_target:g} @ {x_col}"

            if self.v_connect.get():
                if self.v_close.get():
                    thetas = np.append(thetas, thetas[0] + 2 * np.pi)
                    rs = np.append(rs, rs[0])
                ln, = self.ax.plot(thetas, rs, marker=marker, markersize=6,
                                   linewidth=w_line, linestyle=ls, color=c, label=lbl)
            else:
                ln, = self.ax.plot(thetas, rs, marker=marker or 'o', markersize=6,
                                   linestyle='', linewidth=w_line, color=c, label=lbl)
            if self.v_fill.get():
                self.ax.fill(thetas, rs, color=c, alpha=fill_alpha)

            if self.v_angle_labels.get():
                for t, r in zip(thetas, rs):
                    self.ax.annotate(f"{format_angle_deg(np.rad2deg(t), disp):g}\u00b0",
                                     xy=(t, r),
                                     fontsize=8, ha='center', va='bottom', color=c)
            lines.append(ln)
            labels.append(lbl)
            plotted += 1

        self._update_status()
        if not plotted:
            self.ax.set_title("no points (check angle / x settings)", fontsize=10)
            self.canvas.draw()
            return

        if self.show_legend.get() and lines:
            ncol = int(self.legend_columns.get()) if self.legend_columns.get().isdigit() else 1
            legend = self.ax.legend(lines, labels, loc='upper right', bbox_to_anchor=(1.3, 1.1),
                                    ncol=ncol, prop={'size': leg_sz, 'family': font})
            legend.get_frame().set_facecolor(self.legend_fill_color)
            legend.get_frame().set_edgecolor(self.legend_frame_color)
            if self.legend_draggable.get():
                legend.set_draggable(True)

        r_grid_txt = self.v_r_gridlines.get().strip()
        if r_grid_txt:
            try:
                r_ticks = [float(v.strip()) for v in r_grid_txt.split(',') if v.strip()]
                if r_ticks:
                    self.ax.set_rticks(r_ticks)
            except Exception:
                pass

        if r_min is not None or r_max is not None:
            self.ax.set_rlim(bottom=r_min, top=r_max)  # None side autoscales

        if theta_min is not None:  # theta_max is not None too (checked above)
            self.ax.set_thetamin(theta_min)
            self.ax.set_thetamax(theta_max)
            tick_degs = theta_tick_degrees(30, theta_min, theta_max)
            self.ax.set_xticks(np.deg2rad(tick_degs))
            self.ax.set_xticklabels([f"{format_angle_deg(d, disp):g}\u00b0" for d in tick_degs])

        if self.show_grid.get():
            self.ax.grid(True, color=self.polar_gridline_color, alpha=0.4)
        else:  # with a color given, matplotlib would turn the grid on again
            self.ax.grid(False)
        self.ax.tick_params(axis='x', labelsize=tick_sz, colors=self.tick_color)
        self.ax.tick_params(axis='y', labelsize=tick_sz, colors=self.tick_color)
        self.ax.set_facecolor(self.plot_bg_color)

        title = f"{self.v_title.get()}"
        if len(x_targets) == 1:
            title += f"   (x = {x_targets[0]:g} @ {x_col})"
        if any_clamped:
            title += "\nWARNING: x outside range for some file(s), clamped to end value"
        self.ax.set_title(title, fontsize=t_sz, fontweight='bold', fontname=font,
                          color=self.title_color, pad=20)

        r_label = self.v_r_label.get().strip() or y_col
        self.fig.text(0.02, 0.02, f"R: {r_label}", fontsize=max(int(l_sz) - 2, 8),
                      color=self.rlabel_color)

        # session badge: which session file the data came from (small gray
        # caption, bottom-right; fig was cleared above so it never duplicates)
        if self.session_name:
            self.fig.text(0.99, 0.005, f"session: {self.session_name}",
                          ha="right", va="bottom", fontsize=8, color="gray",
                          style="italic")
        self.fig.patch.set_facecolor(self.fig_bg_color)
        self.fig.tight_layout(pad=3.0)
        self.canvas.draw()

    # ==================== EXPORT ====================
    def export_plot(self):
        filepath = filedialog.asksaveasfilename(defaultextension=".png",
                                                filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")])
        if filepath:
            try:
                self.fig.savefig(filepath, dpi=300, bbox_inches='tight')
                messagebox.showinfo("Success", f"Plot saved to {filepath}")
            except Exception as e:
                messagebox.showerror("Error", str(e))


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        # interpolation picks the right value, sorted or not
        assert value_at_x([0, 10, 20, 30], [1, 3, 5, 7], 15) == 4.0
        assert value_at_x([30, 0, 20, 10], [7, 1, 5, 3], 15) == 4.0
        assert value_at_x([0, 10, 20], [1, 3, 5], 19, "Nearest row") == 5
        # clamps outside range like np.interp
        assert value_at_x([0, 10], [1, 3], -5) == 1.0
        # angle detection from filenames
        assert detect_angle_from_name("sample_30deg.csv") == 30.0
        assert detect_angle_from_name("run 12.5 deg.csv") == 12.5
        assert detect_angle_from_name("phi-45.csv") == -45.0
        assert detect_angle_from_name("no numbers here.csv") is None
        # folder name wins over filename; filename wins when folder has no number
        assert detect_angle(r"C:\data\30 deg\run1.csv") == 30.0
        assert detect_angle(r"C:\data\30 deg\75deg.csv") == 30.0
        assert detect_angle(r"C:\data\runs\75deg.csv") == 75.0
        # a marked angle beats other numbers in the folder / file name
        assert guess_angle(r"C:\data\scan\IV_000_ph30_G1_2.000V_Sp1_250.0mV.csv") == (30.0, "")
        assert guess_angle(r"C:\data\scan\IV_000_ph-10_G1_2.000V.csv") == (-10.0, "")
        assert guess_angle(r"C:\data\run2\75deg.csv") == (75.0, "")
        assert guess_angle(r"C:\data\2026-12-09\sample_30deg.csv") == (30.0, "")
        assert guess_angle(r"C:\data\sample3\30 deg.csv") == (30.0, "")
        assert guess_angle(r"C:\data\run2\75.csv") == (75.0, "")
        assert guess_angle(r"C:\data\5degC\graph7_ph20.csv") == (20.0, "")
        # doubtful angles carry a note
        assert guess_angle(r"C:\data\90 deg\ph30.csv")[0] == 90.0 and guess_angle(r"C:\data\90 deg\ph30.csv")[1]
        assert guess_angle(r"C:\data\scan\IV_7_a.csv")[1] and guess_angle(r"C:\data\2026\x.csv")[0] is None
        # theta / phi: measured column first, then the names
        _df = pl.DataFrame({"V": [0.0, 1.0], "Theta(deg)": [45.003, 45.003], "Phi(deg)": [29.987, 29.987]})
        _a = read_angles(r"C:\d\IV_001_th45_ph30_G1_2.000V.csv", _df)
        assert _a["phi"] == (29.99, "") and _a["theta"] == (45.0, "") and not _a["rotation"]
        assert read_angles(r"C:\d\IV_001_th45_ph60.csv", _df)["phi"][1]  # column and name disagree
        _t = [read_angles(rf"C:\d\IV_00{i}_th{t}_ph0.csv", _df.select("V")) for i, t in enumerate((0, 15, 30))]
        assert choose_axis("Auto", _t) == "theta" and [d["theta"][0] for d in _t] == [0, 15, 30]
        assert choose_axis("Phi", _t) == "phi"
        _r = read_angles(r"C:\d\scan.csv", pl.DataFrame({"phi(deg)": [350.0, 359.9, 0.1, 40.0]}))
        assert _r["rotation"] and _r["phi"][0] is None
        # ticks follow a theta window
        assert list(theta_tick_degrees(30, -90, 90)) == [-90, -60, -30, 0, 30, 60, 90]
        assert list(theta_tick_degrees(90, 0, 360)) == [0, 90, 180, 270]
        # text after the data must not turn the first column into text
        _df = drop_footer_rows(pl.DataFrame({"t": ["0", "1", "# end"], "x": [1.0, None, None]}))
        assert _df["t"].to_list() == [0.0, 1.0] and _df.height == 2
        # angle display conventions
        assert format_angle_deg(270, "-180 to 180") == -90.0
        assert format_angle_deg(180, "-180 to 180") == -180.0
        assert format_angle_deg(135, "-90 to 90") == -45.0
        assert format_angle_deg(90, "-90 to 90") == -90.0
        assert format_angle_deg(45, "0 to 360") == 45.0
        # manual R range parsing (blank side = None = autoscale)
        assert parse_r_range("", "") == (None, None)
        assert parse_r_range("0", "10") == (0.0, 10.0)
        assert parse_r_range("-10", "10") == (-10.0, 10.0)
        assert parse_r_range("", "20") == (None, 20.0)
        for bad in [("", "abc"), ("abc", ""), ("10", "10"), ("10", "0")]:
            try:
                parse_r_range(*bad)
                raise AssertionError(f"parse_r_range{bad} should have raised")
            except ValueError:
                pass
        # theta window parsing (both blank = full circle; both-or-neither)
        assert parse_theta_range("", "") == (None, None)
        assert parse_theta_range("10", "80") == (10.0, 80.0)
        for bad in [("", "80"), ("10", ""), ("80", "10")]:
            try:
                parse_theta_range(*bad)
                raise AssertionError(f"parse_theta_range{bad} should have raised")
            except ValueError:
                pass
        print("angular polar self-check OK")
        sys.exit(0)

    root = make_root()
    app = AngularPolarPlotter(root)
    root.mainloop()
