"""Polar plots of measurement files: one program for every angle format.

Modes (menu at the top of the panel):
  One file per angle   each file was measured at one fixed angle (in a Theta /
                       Phi column or in the name, "ph30") and gives one point
                       per chosen X value
  Angle column         the sample was rotated during the measurement: every
                       file has an angle column and gives a whole curve

Replaces "angular polar.py" and "new polar plotter.py"; sessions of both open here.
Self-check without a window:  python "polar plots.py" --self-check
"""
# ==================== IMPORTS ====================
import io
import os
import re
import sys
import json

import numpy as np
import polars as pl

import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser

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


SLICE, CURVE = PLOT_MODES = ["One file per angle", "Angle column in the file"]
MODE_HINTS = {
    SLICE: "Each file was measured at one fixed angle and gives one point for each X value.",
    CURVE: "The sample was rotated while measuring: each file has an angle column and gives a curve.",
}
ANGLE_UNITS = ["Degrees", "Radians"]
MAX_ANGLE_LABELS = 40  # more points than this: labels would only cover the curve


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
                               "(use the mode 'Angle column in the file')")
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


def read_text(filepath):
    """Text of a CSV file. Files that are not UTF-8 (e.g. a degree or micro sign
    saved by Windows software) are read with the Windows encoding."""
    with open(filepath, 'rb') as f:
        raw = f.read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('cp1252', errors='replace')


def _is_number_row(line):
    try:
        return len([float(v) for v in line.split(',') if v.strip()]) >= 2
    except ValueError:
        return False


def data_lines(text):
    """Header line + data lines, without the lines above the header (metadata)
    and below the data (footer). Leaving the footer in would turn the whole
    first column into text."""
    lines = text.splitlines()
    if not lines:
        return []
    start = next((i for i, line in enumerate(lines[:100]) if 'time(s)' in line.lower()), None)
    if start is None:  # no time column: the header is the line above the first numbers
        first = next((i for i, line in enumerate(lines[:100]) if _is_number_row(line)), 0)
        start = max(first - 1, 0)
        if len(lines[0].split(',')) == len(lines[start].split(',')):
            start = 0  # nothing above the header
    n_cols = len(lines[start].split(','))
    end = len(lines)
    while end > start + 1:
        line = lines[end - 1].strip()
        if line and not line.startswith((';', '#')) and len(line.split(',')) >= n_cols:
            break
        end -= 1
    return lines[start:end]


def read_data_csv(filepath):
    """Measurement CSV -> data frame with clean column names and numbers."""
    lines = data_lines(read_text(filepath))
    df = pl.read_csv(io.BytesIO("\n".join(lines).encode('utf-8')), infer_schema_length=10000,
                     truncate_ragged_lines=True, ignore_errors=True)
    return drop_footer_rows(clean_names(df))


def clean_name(column):
    """The IV sweeper writes its title row as "# Voltage(V),..."."""
    return re.sub(r"^#\s*", "", column)


def clean_names(df):
    names = [clean_name(c) for c in df.columns]
    return df.rename(dict(zip(df.columns, names))) if len(set(names)) == len(names) else df


def guess_angle_column(df):
    """Most likely angle column: named like an angle, the one that changes most."""
    numeric = [c for c in df.columns if df[c].dtype.is_numeric()]
    named = [c for c in numeric if re.search(r"theta|phi|angle|position", c, re.IGNORECASE)]

    def spread(c):
        v = df[c].to_numpy().astype(float)
        v = v[np.isfinite(v)]
        return np.ptp(v) if v.size else 0.0
    return max(named, key=spread) if named else df.columns[0]


def why_not_plottable(df, columns):
    """Reason why these columns can't be plotted, '' if they can."""
    for c in columns:
        if c not in df.columns:
            return f"no column '{c}'"
        if not df[c].dtype.is_numeric():
            return f"column '{c}' has no numbers"
    return ""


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


def convert_polar_session(d):
    """Session of "Polar plotter.py" / "new polar plotter.py" -> this program's format."""
    get = lambda part: d.get(part) or {}
    ps, ts, tl = get("polar_settings"), get("tick_settings"), get("titles_labels")
    axes, look, plot = get("axis_selections"), get("appearance"), get("plot_settings")

    def window(key):  # was typed in the angle unit, is always degrees here
        try:
            v = float(ps.get(key, ""))
        except ValueError:
            return ""
        return f"{np.rad2deg(v) if ps.get('theta_unit') == 'Radians' else v:g}"

    s = {
        "mode": CURVE,  # also for its 3D sphere sessions: there is no sphere here
        "angle_col": axes.get("theta_column", ""), "y_col": axes.get("r_column", ""),
        "unit": ps.get("theta_unit", "Degrees"), "theta_zero": ps.get("theta_zero", "N (top)"),
        "direction": ps.get("direction", "Clockwise"), "marker": ps.get("marker", "None"),
        "theta_min": window("theta_min"), "theta_max": window("theta_max"),
        "theta_step": ts.get("theta_tick_step") or ("" if window("theta_max") else "45"), "connect": True, "close": False,
        "r_offset": False, "angle_labels": False,
    }
    for part, names in (
            (tl, {"title": "title", "r_label": "r_label", "legend_csv": "legend_csv",
                  "show_legend": "show_legend", "show_grid": "show_grid"}),
            (plot, {"color_mode": "color_mode", "colormap": "colormap"}),
            (ps, {k: k for k in ("theta_div", "r_div", "r_min", "r_max", "r_gridlines", "fill", "fill_alpha")}),
            (ts, {"r_tick_count": "r_ticks", "r_dec": "r_dec", "tick_pad": "tick_pad",
                  "show_theta_ticks": "show_theta_ticks", "show_r_ticks": "show_r_ticks"}),
            (look, {"v_font_fam": "font_fam", "v_t_size": "t_size", "v_l_size": "l_size", "v_leg_size": "leg_size",
                    "v_tick_size": "tick_size", "legend_columns": "legend_columns",
                    "legend_draggable": "legend_draggable"})):
        s.update({new: part[old] for old, new in names.items() if old in part})
    s["colors"] = {k: v for k, v in look.items() if k.endswith("_color")}
    selected = d.get("selected", list(d["datasets"]))
    return {
        "settings": s,
        "styles": {": ".join(k.split("|||")): v for k, v in get("styles").items()},
        "files": [{"path": name, "typed": False, "keep": name in selected,
                   "columns": t["columns"], "rows": t["data"]} for name, t in d["datasets"].items()],
    }


class PlotMessage(Exception):
    """Text to show in the empty plot instead of a curve."""


class PolarPlots:
    """One window for all polar plots; see the text at the top of this file."""

    def __init__(self, root):
        self.root = root
        self.root.title("Polar Plots")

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
        self.v_mode = tk.StringVar(value=SLICE)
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

        # --- angle column in the file ---
        self.v_angle_col = tk.StringVar()
        self.v_unit = tk.StringVar(value=ANGLE_UNITS[0])

        # --- ticks (blank = automatic) ---
        self.v_theta_step = tk.StringVar()
        self.v_r_ticks = tk.StringVar()
        self.v_r_dec = tk.StringVar()
        self.v_tick_pad = tk.StringVar()
        self.show_theta_ticks = tk.BooleanVar(value=True)
        self.show_r_ticks = tk.BooleanVar(value=True)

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
        ttk.Button(left, text="Load Files...", command=self.load_files).pack(fill='x', pady=2)
        ttk.Button(left, text="Add Folder...", command=self.load_folder).pack(fill='x', pady=2)
        ttk.Button(left, text="Remove Unchecked", command=self.remove_unchecked).pack(fill='x', pady=2)
        sess = ttk.Frame(left)
        sess.pack(fill='x', pady=2)
        ttk.Button(sess, text="Save Session", command=self.save_session).pack(side='left', fill='x', expand=True, padx=1)
        ttk.Button(sess, text="Load Session", command=self.load_session).pack(side='left', fill='x', expand=True, padx=1)
        if dnd_available(self.root):
            ttk.Label(left, text="Tip: you can also drag files, folders or a\n"
                                 "session (.json) from Explorer onto this window.",
                      foreground='gray', font=('Arial', 8)).pack(anchor='w', pady=(2, 0))

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        f = ttk.Frame(left)
        f.pack(fill='x', pady=1)
        ttk.Label(f, text="Mode:", width=12, font=('Arial', 10, 'bold')).pack(side='left')
        mode_combo = ttk.Combobox(f, textvariable=self.v_mode, values=PLOT_MODES, state='readonly')
        mode_combo.pack(side='left', fill='x', expand=True)
        mode_combo.bind("<<ComboboxSelected>>", lambda e: self.on_mode_change())
        self.mode_hint = ttk.Label(left, text="", foreground='gray', font=('Arial', 8),
                                   wraplength=380, justify='left')
        self.mode_hint.pack(anchor='w')

        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        ttk.Label(left, text="Files (uncheck to skip)", font=('Arial', 10, 'bold')).pack(anchor='w')
        self.axis_row = ttk.Frame(left)
        self.axis_row.pack(fill='x', pady=(0, 2))
        ttk.Label(self.axis_row, text="Angle:").pack(side='left')
        axis_combo = ttk.Combobox(self.axis_row, textvariable=self.v_angle_axis, values=ANGLE_AXES,
                                  state='readonly', width=7)
        axis_combo.pack(side='left', padx=4)
        axis_combo.bind("<<ComboboxSelected>>",
                        lambda e: (self.refresh_file_rows(), self.update_plot()))
        self.angle_info = ttk.Label(self.axis_row, text="", foreground='gray', font=('Arial', 8))
        self.angle_info.pack(side='left')

        self.file_area = file_area = ttk.Frame(left)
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

        # ---- data selection: one frame per mode, only one is shown ----
        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        data_box = ttk.Frame(left)
        data_box.pack(fill='x')
        self.column_combos = []

        f = ttk.Frame(data_box)
        self._column_row(f, "X column:", self.v_x_col, self.update_x_range_label)
        self._column_row(f, "Y column (R):", self.v_y_col)
        ttk.Label(f, text="X value(s) to slice at\n(comma-separated for several):").pack(anchor='w')
        ttk.Entry(f, textvariable=self.v_x_val).pack(fill='x')
        # smooth x slider: drag or focus + arrow keys
        self.x_slider = tk.Scale(f, from_=0, to=1, orient='horizontal',
                                 showvalue=False, resolution=0.001,
                                 command=self._on_slider)
        self.x_slider.pack(fill='x')
        ttk.Label(f, text="slider: drag it, or click it then use Left/Right arrows",
                  foreground='gray', font=('Arial', 8)).pack(anchor='w')
        self.x_range_label = ttk.Label(f, text="x range: (no files loaded)",
                                       foreground='gray', font=('Arial', 8))
        self.x_range_label.pack(anchor='w')
        for mode in SLICE_MODES:
            ttk.Radiobutton(f, text=mode, variable=self.v_slice_mode, value=mode,
                            command=self.update_plot).pack(anchor='w')
        slice_data = f

        f = ttk.Frame(data_box)
        self._column_row(f, "Angle column:", self.v_angle_col)
        self._column_row(f, "R column:", self.v_y_col)
        self._combo_row(f, "Angle unit:", self.v_unit, ANGLE_UNITS)
        curve_data = f

        # ---- how it is drawn ----
        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
        self._combo_row(left, "Marker:", self.v_marker, POLAR_MARKERS)
        f = ttk.Frame(left)
        f.pack(fill='x')
        self._combo_row(f, "Theta zero:", self.v_theta_zero, POLAR_THETA_ZERO)
        self._combo_row(f, "Direction:", self.v_direction, POLAR_DIRECTION)
        self._combo_row(f, "Angle display:", self.v_angle_display, ANGLE_DISPLAY)
        for text, var in (("Connect points", self.v_connect),
                          ("Close circle (append first point)", self.v_close),
                          ("Offset R (subtract min value)", self.v_r_offset),
                          (f"Show angle labels (up to {MAX_ANGLE_LABELS} points)", self.v_angle_labels),
                          ("Fill area under curve", self.v_fill)):
            ttk.Checkbutton(f, text=text, variable=var, command=self.update_plot).pack(anchor='w')
        for (l1, v1), (l2, v2), note in (
                (("R min:", self.v_r_min), ("R max:", self.v_r_max), "(blank = auto)"),
                (("Theta min:", self.v_theta_min), ("Theta max:", self.v_theta_max), "(deg, blank = full)")):
            rf = ttk.Frame(f)
            rf.pack(fill='x', pady=1)
            for text, var in ((l1, v1), (l2, v2)):
                ttk.Label(rf, text=text, width=9).pack(side='left')
                ttk.Entry(rf, textvariable=var, width=7).pack(side='left', padx=(0, 4))
            ttk.Label(rf, text=note, foreground='gray', font=('Arial', 8)).pack(side='left', padx=2)

        self.mode_frames = {SLICE: slice_data, CURVE: curve_data}
        ttk.Separator(left, orient='horizontal').pack(fill='x', pady=6)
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
        self._show_mode()

    def _combo_row(self, parent, label, var, values, after=None):
        f = ttk.Frame(parent)
        f.pack(fill='x', pady=1)
        ttk.Label(f, text=label, width=12).pack(side='left')
        combo = ttk.Combobox(f, textvariable=var, values=values, state='readonly')
        combo.pack(side='left', fill='x', expand=True)
        combo.bind("<<ComboboxSelected>>", lambda e: ((after() if after else None), self.update_plot()))
        return combo

    def _column_row(self, parent, label, var, after=None):
        """Like _combo_row, for a column of the files (list filled on loading)."""
        self.column_combos.append(self._combo_row(parent, label, var, [], after))

    def _show_mode(self):
        """Show only the controls of the current mode."""
        mode = self.v_mode.get()
        self.mode_hint.config(text=MODE_HINTS[mode])
        for f in self.mode_frames.values():
            f.pack_forget()
        self.mode_frames[mode].pack(fill='x')
        if mode == SLICE:
            self.axis_row.pack(fill='x', pady=(0, 2), before=self.file_area)
        else:
            self.axis_row.pack_forget()

    def on_mode_change(self):
        self._show_mode()
        self.refresh_file_rows()
        self.update_plot()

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
        add_entry(frame, "Divide angle:", self.v_theta_div)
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
        for v in (self.v_theta_div, self.v_r_div):
            v.set("1")
        self.update_plot()

    # ---------------------------------------------------------------
    # STYLE DIALOG (one row per curve: per X value, or per file)
    # ---------------------------------------------------------------

    def open_style_dialog(self):
        pairs = self._series_keys()
        if not pairs:
            return messagebox.showinfo("Info", "Enter at least one X value to slice at first."
                                       if self.v_mode.get() == SLICE else "Load and check a file first.")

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
            title="Select data file(s)",
            filetypes=[("Data files", "*.csv *.xlsx *.xls"),
                       ("CSV files", "*.csv"),
                       ("Excel files", "*.xlsx *.xls"),
                       ("All files", "*.*")])
        if paths:
            self._add_files(paths)

    def _add_files(self, paths):
        """Load data files (CSV/Excel) and add them to the file list."""
        first_load = not self.files
        for p in paths:
            try:
                ext = os.path.splitext(p)[1].lower()
                df = self._load_excel(p) if ext in ('.xlsx', '.xls') else read_data_csv(p)
            except Exception as e:
                messagebox.showerror("Load Error", f"{os.path.basename(p)}:\n{e}")
                continue
            if df.height == 0 or df.width < 2:
                messagebox.showwarning("Skipped", f"{os.path.basename(p)}: no data columns")
                continue
            self.files.append({"path": p, "df": df, "widgets": {}, "angles": read_angles(p, df)})
        # first files are all rotation scans: open them in the mode that fits
        if (first_load and self.files and self.v_mode.get() == SLICE
                and all(e["angles"]["rotation"] for e in self.files)):
            self.v_mode.set(CURVE)
            self._show_mode()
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
        folder = filedialog.askdirectory(title="Select a folder with data files")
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
            self.root, "Ticks & Fonts", width_pct=0.36, height_pct=0.7,
            max_width=480, max_height=600, min_width=400, min_height=350)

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

        ttk.Separator(frame, orient='horizontal').pack(fill='x', pady=8)
        ttk.Label(frame, text="Ticks (polar plots, blank = automatic)", font=('Arial', 10, 'bold')).pack(anchor='w')
        ttk.Checkbutton(frame, text="Show angle labels on the circle", variable=self.show_theta_ticks).pack(anchor='w')
        add_sz(frame, "Angle step (deg, 1 or more):", self.v_theta_step)
        ttk.Checkbutton(frame, text="Show R labels", variable=self.show_r_ticks).pack(anchor='w')
        add_sz(frame, "Number of R ticks:", self.v_r_ticks)
        add_sz(frame, "R decimal places:", self.v_r_dec)
        add_sz(frame, "Label distance:", self.v_tick_pad)

        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(side='left', expand=True, fill='x', padx=2)

    # ==================== SESSION ====================
    _SESSION_COLORS = ["title_color", "rlabel_color", "tick_color", "plot_bg_color", "fig_bg_color",
                       "legend_fill_color", "legend_frame_color", "polar_gridline_color"]

    # name in the session file -> variable
    _SESSION_VARS = {
        "mode": "v_mode", "x_col": "v_x_col", "y_col": "v_y_col", "x_val": "v_x_val",
        "slice_mode": "v_slice_mode", "angle_axis": "v_angle_axis", "angle_col": "v_angle_col",
        "unit": "v_unit",
        "theta_zero": "v_theta_zero", "direction": "v_direction", "marker": "v_marker",
        "angle_display": "v_angle_display", "connect": "v_connect", "close": "v_close",
        "r_offset": "v_r_offset", "angle_labels": "v_angle_labels", "title": "v_title",
        "r_min": "v_r_min", "r_max": "v_r_max", "theta_min": "v_theta_min", "theta_max": "v_theta_max",
        "color_mode": "v_color_mode", "colormap": "v_cmap_name", "legend_csv": "v_legend",
        "show_legend": "show_legend", "show_grid": "show_grid", "legend_columns": "legend_columns",
        "legend_draggable": "legend_draggable", "theta_div": "v_theta_div", "r_div": "v_r_div",
        "r_label": "v_r_label", "r_gridlines": "v_r_gridlines", "fill": "v_fill",
        "fill_alpha": "v_fill_alpha", "font_fam": "v_font_fam", "t_size": "v_t_size",
        "l_size": "v_l_size", "leg_size": "v_leg_size", "tick_size": "v_tick_size",
        "theta_step": "v_theta_step", "r_ticks": "v_r_ticks", "r_dec": "v_r_dec",
        "tick_pad": "v_tick_pad", "show_theta_ticks": "show_theta_ticks", "show_r_ticks": "show_r_ticks",
    }

    def _session_settings(self):
        out = {key: getattr(self, var).get() for key, var in self._SESSION_VARS.items()}
        out["colors"] = {n: getattr(self, n) for n in self._SESSION_COLORS}
        return out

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
            self.root.title(f"Polar Plots — {self.session_name}")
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
            if "datasets" in data:  # saved by Polar plotter / new polar plotter
                data = convert_polar_session(data)
            files = []
            for rec in data.get("files", []):
                cols, rows = [clean_name(c) for c in rec["columns"]], rec["rows"]
                df = pl.DataFrame({c: [r[i] for r in rows] for i, c in enumerate(cols)}, strict=False)
                # older sessions: treat every saved angle as typed, so it stays
                files.append({"path": rec.get("path", "?"), "df": df, "typed": rec.get("typed", True),
                              "widgets": {"session_angle": rec.get("angle", ""),
                                          "session_keep": rec.get("keep", True)}})
            self.files = files
            # remember which session is loaded (shown in title + on the plot)
            self.session_name = os.path.basename(path)
            self.root.title(f"Polar Plots — {self.session_name}")
            # sessions of angular polar.py have no mode: they are all slices
            s = {"mode": SLICE, **data.get("settings", {})}
            self.styles = {k: dict(v) for k, v in data.get("styles", {}).items()}
            if s["mode"] not in PLOT_MODES:
                s["mode"] = CURVE
            for key, name in self._SESSION_VARS.items():
                if key in s:  # also when saved blank: blank = automatic
                    getattr(self, name).set(clean_name(s[key]) if key.endswith("_col") else s[key])
            for n, c in s.get("colors", {}).items():  # missing in older sessions
                if n in self._SESSION_COLORS and c:
                    setattr(self, n, c)
            self._show_mode()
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
            ttk.Checkbutton(row, variable=keep, command=self.update_plot).pack(side='left')
            if self.v_mode.get() != SLICE:  # the angle is in the file: name only
                ttk.Label(row, text=self._file_name(entry), anchor='w', relief='groove').pack(
                    side='left', padx=1, fill='x', expand=True)
                entry["widgets"] = {"row": row, "keep_var": keep, "angle_var": angle}
                continue
            mark = ttk.Label(row, text="?" if entry.get("angle_note") else "", width=2,
                             foreground='#b00000', font=('Arial', 10, 'bold'))
            mark.pack(side='left')
            ttk.Label(row, text=self._file_name(entry), width=25,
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
        lines = []
        if self.v_mode.get() == SLICE:
            lines = listing("Check these angles (marked ?):",
                            [(self._file_name(e), e["angle_note"]) for e in self.files if e.get("angle_note")])
        lines += listing("Check these files:" if self.v_mode.get() == CURVE else "Not plotted:",
                         list(self.skipped.items()))
        self.status_label.config(text="\n".join(lines))

    def _file_name(self, entry):
        """File name; with its folder when two loaded files share the name."""
        name = os.path.basename(entry["path"])
        if sum(os.path.basename(e["path"]) == name for e in self.files) > 1:
            return f"{name} ({os.path.basename(os.path.dirname(os.path.abspath(entry['path'])))})"
        return name

    def _checked_files(self):
        return [e for e in self.files if e["widgets"].get("keep_var") and e["widgets"]["keep_var"].get()]

    def refresh_x_columns(self):
        """Fill the column lists; keep the chosen columns if the files have them."""
        df = self.files[0]["df"] if self.files else pl.DataFrame()
        cols = list(df.columns)
        for combo in self.column_combos:
            combo['values'] = cols
        if cols:
            # time(s) first: x is normally the second column. IV / VI files
            # start with the swept column itself.
            time_first = 'time' in cols[0].lower()
            second = cols[1] if len(cols) > 1 else cols[0]
            for var, default in (
                    (self.v_x_col, second if time_first else cols[0]),
                    (self.v_y_col, cols[-1] if time_first else second),
                    (self.v_angle_col, guess_angle_column(df))):
                if var.get() not in cols:
                    var.set(default)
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
    @staticmethod
    def _val(var, default=None, type_fn=float):
        try:
            return type_fn(var.get())
        except (ValueError, tk.TclError):
            return default

    def _x_targets(self):
        try:
            targets = [float(v) for v in self.v_x_val.get().split(',') if v.strip()]
        except ValueError:
            raise PlotMessage("enter valid X value(s), e.g. 5 or 5, 10, 15")
        if not targets:
            raise PlotMessage("enter at least one X value")
        return targets

    def _file_key(self, entry):
        """Style / legend key of a file's own curve."""
        return f"{self._file_name(entry)}: {self.v_y_col.get()}"

    def _series_keys(self):
        """Keys of the curves in the plot, for the Styles window."""
        if self.v_mode.get() != SLICE:
            return [self._file_key(e) for e in self._checked_files()]
        try:
            return [f"x={t:g}" for t in self._x_targets()]
        except PlotMessage:
            return []

    def update_plot(self):
        self.skipped = {}
        self.fig.clear()
        try:
            self._plot_polar()
        except (PlotMessage, ValueError, TypeError) as e:
            self.fig.clear()
            self.ax = self.fig.add_subplot(111, projection='polar')
            self.ax.set_title(str(e), fontsize=10)
        # session badge: which session file the data came from (small gray
        # caption, bottom-right; fig was cleared above so it never duplicates)
        if self.session_name:
            self.fig.text(0.99, 0.005, f"session: {self.session_name}",
                          ha="right", va="bottom", fontsize=8, color="gray", style="italic")
        self.fig.patch.set_facecolor(self.fig_bg_color)
        self.fig.tight_layout(pad=3.0)
        self._update_status()
        self.canvas.draw()

    def _slice_curves(self):
        """One curve per X value, one point per file: [(key, label, theta_rad, r)]."""
        targets = self._x_targets()
        # typed value(s): move the slider to the first one if it is in range
        if getattr(self, 'x_lo', None) is not None and self.x_lo <= targets[0] <= self.x_hi:
            self._sync_slider(targets[0])
        x_col, y_col = self.v_x_col.get(), self.v_y_col.get()
        theta_f, r_f = self._val(self.v_theta_div, 1.0) or 1.0, self._val(self.v_r_div, 1.0) or 1.0
        data, clamped = [], False  # data: (theta_deg, xs, ys)
        for entry in self._checked_files():
            name = self._file_name(entry)
            why = why_not_plottable(entry["df"], (x_col, y_col))
            theta = self._val(entry["widgets"]["angle_var"])
            if theta is None or why:
                self.skipped[name] = why or "no valid angle"
                continue
            # rows with an empty X or Y cell are left out as whole rows
            xs, ys = (entry["df"][c].to_numpy().astype(float) for c in (x_col, y_col))
            ok = np.isfinite(xs) & np.isfinite(ys)
            if not ok.any():
                self.skipped[name] = f"no numbers in '{x_col}' / '{y_col}'"
                continue
            data.append((theta / theta_f, xs[ok], ys[ok]))
            clamped = clamped or min(targets) < xs[ok].min() or max(targets) > xs[ok].max()
        if clamped:
            self._title_extra += "\nWARNING: x outside range for some file(s), clamped to end value"
        if len(targets) == 1:
            self._title_extra = f"   (x = {targets[0]:g} @ {x_col})" + self._title_extra
        data.sort(key=lambda d: d[0])
        thetas = np.deg2rad([d[0] for d in data])
        return [(f"x={t:g}", f"x = {t:g} @ {x_col}", thetas,
                 np.array([value_at_x(xs, ys, t, self.v_slice_mode.get()) for _, xs, ys in data]) / r_f)
                for t in targets] if data else []

    def _angle_curves(self):
        """One curve per file, in measured order: [(key, label, theta_rad, r)]."""
        a_col, r_col = self.v_angle_col.get(), self.v_y_col.get()
        theta_f, r_f = self._val(self.v_theta_div, 1.0) or 1.0, self._val(self.v_r_div, 1.0) or 1.0
        curves = []
        for entry in self._checked_files():
            df, name = entry["df"], self._file_name(entry)
            why = why_not_plottable(df, (a_col, r_col))
            if why:
                self.skipped[name] = why
                continue
            theta = df[a_col].to_numpy().astype(float) / theta_f
            theta = np.deg2rad(theta) if self.v_unit.get() == "Degrees" else theta
            r = df[r_col].to_numpy().astype(float) / r_f
            both = np.isfinite(theta) & np.isfinite(r)
            if not both.any():
                self.skipped[name] = f"no numbers in '{a_col}' / '{r_col}'"
                continue
            if both.sum() > 1 and np.ptp(theta[both]) < np.deg2rad(FIXED_ANGLE_SPREAD):
                self.notes[name] = f"'{a_col}' does not change (use the mode '{SLICE}'?)"
            key = self._file_key(entry)
            curves.append((key, key, theta, r))
        return curves

    def _series_look(self, count):
        """[(color, legend text or None)] from Color Mode and the legend list."""
        if self.v_color_mode.get() == "Gradient":
            cmap = plt.get_cmap(self.v_cmap_name.get())
            colors = [cmap(x) for x in np.linspace(0, 1, count)] if count > 1 else [cmap(0.5)]
        else:
            cycle = plt.rcParams['axes.prop_cycle'].by_key()['color']
            colors = [cycle[i % len(cycle)] for i in range(count)]
        texts = [t.strip() for t in self.v_legend.get().split(',')]
        return [(colors[i], (texts[i] if i < len(texts) else "") or None) for i in range(count)]

    def _style(self, key, label, look):
        """Styles window first, then the legend list, then the automatic look."""
        st = self.styles.get(key, {})
        return (st.get('color', look[0]), st.get('width', 2.0), st.get('linestyle', '-'),
                st.get('legend', '').strip() or look[1] or label)

    def _draw_legend(self, lines, **where):
        if not (self.show_legend.get() and lines):
            return
        legend = self.ax.legend(lines, [ln.get_label() for ln in lines],
                                ncol=self._val(self.legend_columns, 1, int),
                                prop={'size': self._val(self.v_leg_size, 10), 'family': self.v_font_fam.get()},
                                **where)
        legend.get_frame().set_facecolor(self.legend_fill_color)
        legend.get_frame().set_edgecolor(self.legend_frame_color)
        if self.legend_draggable.get():
            legend.set_draggable(True)

    # --- polar axes (one file per angle / angle column) ---
    def _plot_polar(self):
        r_min, r_max = parse_r_range(self.v_r_min.get(), self.v_r_max.get())
        theta_min, theta_max = parse_theta_range(self.v_theta_min.get(), self.v_theta_max.get())
        self._title_extra, self.notes = "", {}
        curves = self._slice_curves() if self.v_mode.get() == SLICE else self._angle_curves()
        self.skipped.update(self.notes)
        if not curves:
            raise PlotMessage("no points (see the red text under the file list)" if self.files
                              else "load data files to begin")

        self.ax = ax = self.fig.add_subplot(111, projection='polar')
        ax.set_theta_zero_location(POLAR_THETA_ZERO_MAP.get(self.v_theta_zero.get(), "N"))
        ax.set_theta_direction(-1 if self.v_direction.get() == "Clockwise" else 1)
        disp = self.v_angle_display.get()
        marker = None if self.v_marker.get() == "None" else self.v_marker.get()
        connect = self.v_connect.get()
        lines = []
        for (key, label, thetas, rs), look in zip(curves, self._series_look(len(curves))):
            color, width, style, label = self._style(key, label, look)
            if self.v_r_offset.get():
                rs = rs - np.nanmin(rs)
            if connect and self.v_close.get():
                thetas, rs = np.append(thetas, thetas[0] + 2 * np.pi), np.append(rs, rs[0])
            lines += ax.plot(thetas, rs, marker=marker if connect else marker or 'o', markersize=6,
                             linestyle=style if connect else '', linewidth=width, color=color, label=label)
            if self.v_fill.get():
                ax.fill(thetas, rs, color=color, alpha=self._val(self.v_fill_alpha, 0.25))
            if self.v_angle_labels.get() and len(thetas) <= MAX_ANGLE_LABELS:
                for t, r in zip(thetas, rs):
                    if np.isfinite(t) and np.isfinite(r):
                        text = round(format_angle_deg(round(np.rad2deg(t), 2), disp), 2)
                        ax.annotate(f"{text:g}\u00b0", xy=(t, r), fontsize=8, ha='center', va='bottom', color=color)
        self._draw_legend(lines, loc='upper right', bbox_to_anchor=(1.3, 1.1))

        # R axis
        try:
            grid = [float(v) for v in self.v_r_gridlines.get().split(',') if v.strip()]
        except ValueError:
            raise PlotMessage("R gridlines must be numbers, e.g. 1, 2, 3")
        count, decimals = self._val(self.v_r_ticks, 0, int), self._val(self.v_r_dec, None, int)
        if grid:
            ax.set_rticks(grid)
        elif count > 0:
            ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=count))
        if decimals is not None and decimals >= 0:
            ax.yaxis.set_major_formatter(lambda v, pos: f"{v:.{decimals}f}")
        if r_min is not None or r_max is not None:
            ax.set_rlim(bottom=r_min, top=r_max)  # None side autoscales
        if not self.show_r_ticks.get():
            ax.set_yticklabels([])

        # angle axis
        if theta_min is not None:  # theta_max is not None too (parse_theta_range)
            ax.set_thetamin(theta_min)
            ax.set_thetamax(theta_max)
        step = self._val(self.v_theta_step, 30)
        ticks = theta_tick_degrees(step if step >= 1 else 30, theta_min, theta_max)
        ax.set_xticks(np.deg2rad(ticks))
        ax.set_xticklabels([f"{format_angle_deg(d, disp):g}\u00b0" if self.show_theta_ticks.get() else ""
                            for d in ticks])

        if self.show_grid.get():
            ax.grid(True, color=self.polar_gridline_color, alpha=0.4)
        else:  # with a color given, matplotlib would turn the grid on again
            ax.grid(False)
        pad = self._val(self.v_tick_pad)
        ax.tick_params(labelsize=self._val(self.v_tick_size, 10), colors=self.tick_color,
                       **({} if pad is None else {"pad": pad}))
        self._draw_title(self._title_extra, 20)
        r_label = self.v_r_label.get().strip() or self.v_y_col.get()
        self.fig.text(0.02, 0.02, f"R: {r_label}", fontsize=max(self._val(self.v_l_size, 12) - 2, 8),
                      color=self.rlabel_color)

    def _draw_title(self, extra, pad):
        self.ax.set_facecolor(self.plot_bg_color)
        self.ax.set_title(self.v_title.get() + extra, fontsize=self._val(self.v_t_size, 14), fontweight='bold',
                          fontname=self.v_font_fam.get(), color=self.title_color, pad=pad)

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
        # reading files: metadata above, footer below, "# " in the title row
        assert data_lines("Instrument: X\ntime(s),a\n0,1\n1,2\n# end\nsummary\n\n") == ["time(s),a", "0,1", "1,2"]
        assert data_lines("angle,R\n0,1,\n1,2,\n") == ["angle,R", "0,1,", "1,2,"]  # trailing commas are data
        assert data_lines("Sample: 7\nangle,R\n0,1\n5,2\n") == ["angle,R", "0,1", "5,2"]  # no time column
        assert clean_names(pl.DataFrame({"# Voltage(V)": [1], "I": [2]})).columns == ["Voltage(V)", "I"]
        # the rotating angle column is chosen, not the fixed one or a lock-in phase
        assert guess_angle_column(pl.DataFrame({"time(s)": [0, 9], "theta(deg)": [5, 5], "phi(deg)": [0, 90],
                                                "phase1(deg)": [0, 999]})) == "phi(deg)"
        # sessions of the old polar plotters
        _s = convert_polar_session({
            "datasets": {"a.csv": {"columns": ["t", "R"], "data": [[0, 1]]}}, "styles": {"a.csv|||R": {"width": 3}},
            "polar_settings": {"theta_unit": "Radians", "theta_min": "0", "theta_max": str(np.pi), "r_max": "7"},
            "axis_selections": {"theta_column": "t", "r_column": "R"}})
        assert _s["settings"]["theta_max"] == "180" and _s["settings"]["r_max"] == "7" and _s["settings"]["mode"] == CURVE
        assert _s["styles"] == {"a.csv: R": {"width": 3}} and _s["files"][0]["keep"]
        print("polar plots self-check OK")
        sys.exit(0)

    root = make_root()
    app = PolarPlots(root)
    root.mainloop()
