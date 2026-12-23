# ==================== IMPORTS ====================

# --- Standard Library ---
import sys
import json
import os
from datetime import datetime

# --- Third-Party: Data & Math ---
import numpy as np
import polars as pl
from scipy.interpolate import griddata

# --- Third-Party: Matplotlib ---
import matplotlib
matplotlib.use("TkAgg")

import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
from matplotlib import cm
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
import mpl_toolkits.mplot3d  # noqa: F401  (registers the '3d' projection)
from mpl_toolkits.mplot3d import Axes3D

# --- Third-Party: Tkinter GUI ---
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser, PhotoImage

# --- Standard Library (additional) ---
import re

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

# ==================== CONSTANTS ====================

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
    'berlin', 'managua', 'vanimo',

    'twilight', 'twilight_shifted', 'hsv',

    'Pastel1', 'Pastel2', 'Paired', 'Accent', 'Dark2',
    'Set1', 'Set2', 'Set3', 'tab10', 'tab20', 'tab20b',
    'tab20c',

    'flag', 'prism', 'ocean', 'gist_earth', 'terrain',
    'gist_stern', 'gnuplot', 'gnuplot2', 'CMRmap',
    'cubehelix', 'brg', 'gist_rainbow', 'rainbow', 'jet',
    'turbo', 'nipy_spectral', 'gist_ncar'
]


class InteractivePlotter:
    def __init__(self, root):
        self.root = root
        self.root.title("Interactive  Plotter")

        # --- DYNAMIC WINDOW SIZING ---
        try:
            screen_width = self.root.winfo_screenwidth()
            screen_height = self.root.winfo_screenheight()
            w = int(screen_width * 0.85)
            h = int(screen_height * 0.85)
            w = min(1400, w)
            h = min(980, h)
            x_pos = (screen_width - w) // 2
            y_pos = (screen_height - h) // 2
            self.root.geometry(f"{w}x{h}+{x_pos}+{y_pos}")
        except Exception:
            self.root.geometry("1200x800")
        self.root.deiconify()

        self.datasets = {}
        # dataset_key -> full source path. Used by the Groups dialog to
        # auto-assign groups by FOLDER name (folder-per-angle layouts).
        self.dataset_paths = {}
        self.current_dataset_key = None
        self.styles = {}
        # Name of the loaded/saved session file (shown in the window title
        # and on the plot, so you always know which session you are viewing)
        self.session_name = None
        # Per-file divide overrides: {filename: {"x": str, "y": str}}
        # Blank entries fall back to the global Divide X / Divide Y.
        self.file_divs = {}
        self.merge_cols_var = tk.BooleanVar(value=False)
        self.use_ref_x_var = tk.BooleanVar(value=False)
        # 3D Line: sweep direction + view angle (elev θ / azim φ)
        self.v_3d_sweep_dir = tk.StringVar(value="Along X (per Y step)")
        # 3D Line: view angle controls (elevation θ / azimuth φ, degrees)
        self.v_3d_elev = tk.StringVar(value="22")
        self.v_3d_azim = tk.StringVar(value="-60")
        self._3d_syncing = False  # guard: entry<->drag sync loops
        self.v_3d_elev.trace("w", self._on_3d_view_entry)
        self.v_3d_azim.trace("w", self._on_3d_view_entry)

        # --- COLOR SETTINGS ---
        # "Cycle" | "Gradient" | "Group" (group base hue + member shade/style)
        self.v_color_mode = tk.StringVar(value="Cycle")
        self.v_cmap_name = tk.StringVar(value="viridis")

        # --- GROUPS (Group color mode) ---
        # (file_key, y_col) -> group name. group_order fixes each group's
        # base color so it stays stable across selections / plot updates.
        self.series_groups = {}
        self.group_order = []
        # (file_key, y_col) -> short member name typed in the Groups dialog
        # (e.g. '1', '2', '50mV') used as the member part of the legend label.
        self.series_members = {}
        self.v_group_style = tk.StringVar(value="Shade + Line Style")
        # Legend label composition in Group mode: "group — member" where the
        # member is a SHORT name taken, in order of preference, from:
        # 1. the 'Member' field typed per series in the Groups dialog,
        # 2. the per-series Legend field in the Styles dialog,
        # 3. the column / file name (per this setting). Modes:
        #   "Group — Member" | "Group — Column" | "Group — File" |
        #   "Group — File: Column" | "Group only" (one legend entry per group)
        self.v_group_legend_mode = tk.StringVar(value="Group — Member")

        # Per-Z-column sticky settings (Color Map): every Z column remembers
        # its own colorbar label and Z color range; switching Z swaps them.
        self.z_prefs = {}
        self._z_col_current = None
        # Per-X / per-Y-column sticky settings: every column remembers its
        # own axis label and axis range; switching columns swaps them (the
        # same memory as the Z axis feature).
        self.x_prefs = {}
        self.y_prefs = {}
        self._x_col_current = None
        self._y_col_current = None

        # --- DATA VARIABLES ---
        self.v_x_div = tk.StringVar(value="1")
        self.v_y_div = tk.StringVar(value="1")
        self.v_y2_div = tk.StringVar(value="1")
        self.v_z_div = tk.StringVar(value="1")
        self.v_x2_div = tk.StringVar(value="1")

        self.v_x_min = tk.StringVar()
        self.v_x_max = tk.StringVar()
        self.v_y_min = tk.StringVar()
        self.v_y_max = tk.StringVar()
        self.v_y2_min = tk.StringVar()
        self.v_y2_max = tk.StringVar()
        self.v_x2_min = tk.StringVar()
        self.v_x2_max = tk.StringVar()
        self.v_z_min = tk.StringVar()
        self.v_z_max = tk.StringVar()
        self.v_break_start = tk.StringVar()  # Backward compat → Y Break 1 Start
        self.v_break_end = tk.StringVar()    # Backward compat → Y Break 1 End

        # --- AXIS BREAKS (universal — works with any plot type) ---
        self.v_y_breaks = [(tk.StringVar(), tk.StringVar()) for _ in range(1)]
        self.v_x_breaks = [(tk.StringVar(), tk.StringVar()) for _ in range(1)]

        self.v_title = tk.StringVar(value="My Plot")
        self.v_xlabel = tk.StringVar()
        self.v_ylabel = tk.StringVar()
        self.v_y2label = tk.StringVar()
        self.v_x2label = tk.StringVar()
        self.v_zlabel = tk.StringVar()
        self.v_legend = tk.StringVar()
        self.show_legend = tk.BooleanVar(value=False)
        self.show_grid = tk.BooleanVar(value=True)
        
        # --- LEGEND SETTINGS ---
        self.legend_columns = tk.StringVar(value="1")
        self.legend_draggable = tk.BooleanVar(value=False)
        self.legend_position = tk.StringVar(value="Best")
        
        # --- LABEL POSITION SETTINGS (figure coordinates 0-1) ---
        self.title_x = tk.StringVar(value="0.5")  # Default center
        self.title_y = tk.StringVar(value="0.98")  # Default top
        self.xlabel_x = tk.StringVar(value="0.5")  # Default center
        self.xlabel_y = tk.StringVar(value="0.04")  # Default bottom
        self.ylabel_x = tk.StringVar(value="0.04")  # Default left
        self.ylabel_y = tk.StringVar(value="0.5")  # Default center
        self.y2label_x = tk.StringVar(value="0.96")  # Default right
        self.y2label_y = tk.StringVar(value="0.5")  # Default center
        self.x2label_x = tk.StringVar(value="0.5")  # Default center for top X2
        self.x2label_y = tk.StringVar(value="0.98")  # Default top
        self.zlabel_x = tk.StringVar(value="0.96")  # Default right (for colorbar)
        self.zlabel_y = tk.StringVar(value="0.5")  # Default center
        self.use_custom_label_positions = tk.BooleanVar(value=False)  # Enable custom positions
        
        # --- TEXT ROTATION SETTINGS (degrees) ---
        self.title_rotation = tk.StringVar(value="0")  # 0 = horizontal
        self.xlabel_rotation = tk.StringVar(value="0")
        self.ylabel_rotation = tk.StringVar(value="90")  # 90 = vertical
        self.y2label_rotation = tk.StringVar(value="90")  # 90 = vertical (inverted for right side)
        self.x2label_rotation = tk.StringVar(value="0")  # 0 = horizontal (for top X2 axis)
        self.zlabel_rotation = tk.StringVar(value="90")  # 90 = vertical (for colorbar)
        self.use_custom_rotation = tk.BooleanVar(value=False)  # Enable custom rotation

        self.v_x_pad = tk.StringVar(value="4.0")
        self.v_y_pad = tk.StringVar(value="4.0")
        self.v_y_broken_offset = tk.StringVar(value="-0.15")
        self.v_z_pad = tk.StringVar(value="10.0")

        self.title_color = 'black'
        self.xlabel_color = 'black'
        self.ylabel_color = 'black'
        self.y2label_color = 'black'
        self.zlabel_color = 'black'
        self.x2label_color = 'black'
        self.xtick_color = 'black'
        self.ytick_color = 'black'
        self.x2tick_color = 'black'
        self.y2tick_color = 'black'
        self.z_tick_color = 'black'
        self.plot_bg_color = 'white'
        self.fig_bg_color = 'white'
        self.legend_fill_color = 'white'
        self.legend_frame_color = 'black'
        
        # --- TRANSPARENCY (ALPHA) SETTINGS ---
        self.plot_bg_alpha = tk.StringVar(value="1.0")
        self.fig_bg_alpha = tk.StringVar(value="1.0")
        self.legend_fill_alpha = tk.StringVar(value="1.0")

        self.v_x_maj = tk.StringVar()
        self.v_y_maj = tk.StringVar()
        self.v_y1_maj = tk.StringVar()
        self.v_y2_maj = tk.StringVar()
        self.v_x2_maj = tk.StringVar()
        self.v_z_maj = tk.StringVar()
        self.v_x_min_div = tk.StringVar()
        self.v_y_min_div = tk.StringVar()
        self.v_y1_min_div = tk.StringVar()
        self.v_y2_min_div = tk.StringVar()
        self.v_x2_min_div = tk.StringVar()
        self.v_z_min_div = tk.StringVar()

        self.v_x_tick_pad = tk.StringVar(value="3.5")
        self.v_y_tick_pad = tk.StringVar(value="3.5")
        self.v_y1_pad = tk.StringVar(value="3.5")
        self.v_y2_pad = tk.StringVar(value="3.5")
        self.v_x2_tick_pad = tk.StringVar(value="3.5")
        self.v_z_tick_pad = tk.StringVar(value="3.5")
        
        # --- DECIMAL PLACES PER AXIS (blank = auto) ---
        self.v_x_dec = tk.StringVar()
        self.v_y_dec = tk.StringVar()
        self.v_y2_dec = tk.StringVar()
        self.v_x2_dec = tk.StringVar()
        self.v_z_dec = tk.StringVar()

        self.v_font_fam = tk.StringVar(value="Arial")
        self.v_t_size = tk.StringVar(value="14")
        self.v_l_size = tk.StringVar(value="12")
        # --- PER-AXIS LABEL FONT SIZES (blank = use global Axis Label Size) ---
        self.v_xlabel_size = tk.StringVar()
        self.v_ylabel_size = tk.StringVar()
        self.v_y2label_size = tk.StringVar()
        self.v_x2label_size = tk.StringVar()
        self.v_zlabel_size = tk.StringVar()
        # --- PER-AXIS TICK FONT SIZES (blank = use global Y Tick Size) ---
        self.v_y2tick_size = tk.StringVar()
        self.v_ztick_size = tk.StringVar()
        self.v_leg_size = tk.StringVar(value="10")
        self.v_xtick_size = tk.StringVar(value="10")
        self.v_ytick_size = tk.StringVar(value="10")
        self.v_x_not = tk.StringVar(value="Scientific")
        self.v_y_not = tk.StringVar(value="Scientific")
        self.v_z_not = tk.StringVar(value="Scientific")  # Notation for Color Map colorbar (Z axis)
        # Notation for the top X2 / right Y2 axes. "Default" = behaviour before
        # these settings existed (follows X / Y; automatic on the Dual Y right
        # axis and on formula-based secondary axes).
        self.v_x2_not = tk.StringVar(value="Default")
        self.v_y2_not = tk.StringVar(value="Default")
        self.x_log = tk.BooleanVar()
        self.y_log = tk.BooleanVar()
        self.z_log = tk.BooleanVar()  # Log scale for Color Map Z (colormap/colorbar)

        # --- COLORBAR PLACEMENT (Color Map) ---
        self.v_cbar_location = tk.StringVar(value="Right")  # Right | Left | Top | Bottom
        self.v_cbar_fraction = tk.StringVar()  # blank = 0.15 (fraction of axes reserved)
        self.v_cbar_pad = tk.StringVar()        # blank = 0.02 (gap to the axes)
        self.v_cbar_shrink = tk.StringVar()     # blank = 1.0 (scale down the bar)
        self.v_cbar_aspect = tk.StringVar()     # blank = 20 (length/width ratio)

        # --- COLOR MAP INTERPOLATION (performance) ---
        self._cmap_interp_method = tk.StringVar(value="cubic")   # cubic | linear | nearest
        self._cmap_grid_res = tk.StringVar(value="300")
        self.cmap_display_interp = tk.StringVar(value="Bilinear")  # color map display: Sharp | Bilinear | Bicubic | Auto
        self._cmap_cache_key = None   # cache key of the last computed zi
        self._cmap_cache_zi = None    # cached interpolated grid (avoids re-running griddata)
        self._cmap_mesh = None        # (mesh_x, mesh_y) real coords for non-uniform grids (pcolormesh), else None
        self._cmap_multi_cache = {}   # {file_key: (cache_key, zi, mesh)} per-file grids for multi-file maps
        self._cmap_raw_key = None     # cache key of the concatenated raw (X, Y, Z) + KD-tree
        self._cmap_raw_kdtrees = []   # per-file (tree, tol, tx, ty, Xf, Yf, Zf) for raw profiles
        self._cmap_raw_step = None    # true median NN spacing (jitter-proof sampling density)
        self._cmap_pitch = (None, None)  # robust per-axis pitch (jitter-proof)

        # --- TICK DIRECTION & LENGTH (Origin Pro-like) ---
        self.v_tick_dir_x = tk.StringVar(value="out")       # "out", "in", "inout", "none"
        self.v_tick_dir_y = tk.StringVar(value="out")
        self.v_tick_dir_y2 = tk.StringVar(value="out")
        self.v_tick_dir_z = tk.StringVar(value="out")
        self.v_tick_dir_x2 = tk.StringVar(value="out")
        self.v_minor_tick_dir_x = tk.StringVar(value="out")
        self.v_minor_tick_dir_y = tk.StringVar(value="out")
        self.v_minor_tick_dir_y2 = tk.StringVar(value="out")
        self.v_minor_tick_dir_z = tk.StringVar(value="out")
        self.v_minor_tick_dir_x2 = tk.StringVar(value="out")
        self.v_major_tick_length = tk.StringVar(value="4.0")
        self.v_minor_tick_length = tk.StringVar(value="2.0")

        # --- TICK VISIBILITY PER SIDE ---
        self.v_x_tick_bottom = tk.BooleanVar(value=True)
        self.v_x_tick_top = tk.BooleanVar(value=False)
        self.v_y_tick_left = tk.BooleanVar(value=True)
        self.v_y_tick_right = tk.BooleanVar(value=False)

        # --- GRID SETTINGS ---
        self.show_major_grid = tk.BooleanVar(value=False)
        self.show_minor_grid = tk.BooleanVar(value=False)
        self.v_grid_alpha = tk.StringVar(value="0.3")
        self.v_grid_linestyle = tk.StringVar(value="-")
        self.v_grid_linewidth = tk.StringVar(value="0.5")

        # --- SECONDARY X-AXIS (Top Axis) ---
        self.enable_secondary_x = tk.BooleanVar(value=False)
        self.v_sec_x_forward = tk.StringVar(value="x")  # Forward transform formula (bottom -> top)
        self.v_sec_x_inverse = tk.StringVar(value="x")  # Inverse transform formula (top -> bottom)
        self.v_sec_x_label = tk.StringVar(value="")     # Label for secondary top X-axis
        self.v_sec_x_tick_size = tk.StringVar(value="")    # X2 tick label size (blank = X tick size)
        self.v_sec_x_maj = tk.StringVar(value="")       # Major tick step for top X-axis
        self.v_sec_x_min_div = tk.StringVar(value="")   # Minor tick divisions for top X-axis
        self.sec_x_label_color = 'black'                 # Label color for secondary X-axis

        # --- SECONDARY Y-AXIS (Right Axis) ---
        self.enable_secondary_y = tk.BooleanVar(value=False)
        self.v_sec_y_forward = tk.StringVar(value="y")  # Forward transform formula (left -> right)
        self.v_sec_y_inverse = tk.StringVar(value="y")  # Inverse transform formula (right -> left)
        self.v_sec_y_label = tk.StringVar(value="")     # Label for secondary right Y-axis
        self.v_sec_y_tick_size = tk.StringVar(value="10")  # Tick font size for right Y-axis
        self.v_sec_y_maj = tk.StringVar(value="")       # Major tick step for right Y-axis
        self.v_sec_y_min_div = tk.StringVar(value="")   # Minor tick divisions for right Y-axis
        self.sec_y_label_color = 'black'                 # Label color for secondary Y-axis

        # --- CACHE SETTINGS ---
        self.cache_folder = None  # User-selected folder for cache files
        
        # --- LEGEND ORDER ---
        self.legend_order = []  # List of (filename, column) tuples in desired order - persists across selections
        
        # --- LINE VISIBILITY STATE ---
        self.line_visibility = {}  # (filename, column) -> bool for toggling lines via legend
        self.current_lines = []  # Store current plot lines for legend toggle
        self.current_legend_labels = []  # Store legend labels for context menu
        self.hidden_legend_items = set()  # Set of (filename, column) tuples that are hidden
        self._series_line_groups = {}  # (filename, column) -> [Line2D, ...] for ALL axes (broken Y-axis support)
        self._all_series_keys = []  # All series keys for context menu toggle (works without legend)
        
        # --- DATASET WINDOW ---
        self.dataset_window = None
        
        # --- LINE DRAWING ON COLOR MAP ---
        self._cmap_draw_mode = False  # Whether line drawing mode is active
        self._cmap_line_points = []   # List of (x, y) data coordinates for the current line
        self._cmap_line_artists = []  # Matplotlib artists for drawn lines
        self._cmap_point_artists = [] # Matplotlib artists for drawn points
        self._cmap_zi_data = None     # Stored interpolated Z data (2D array)
        self._cmap_extent = None      # Stored extent (xmin, xmax, ymin, ymax)
        self._cmap_mouse_press_cid = None  # Event connection ID
        self._rot3d_last = None            # last mouse pos while dragging a 3D view
        self._3d_view = None               # (elev, azim) persisted across Update Plot
        self._cmap_mouse_move_cid = None   # Event connection ID for preview line
        self._cmap_preview_line = None     # Preview line artist
        self._cmap_completed_lines = []    # List of completed line dicts with color, name, points, profile_data
        self._cmap_default_colors = ['#FF0000', '#00AAFF', '#00CC00', '#FF8800', '#AA00FF',
                                      '#00CCCC', '#FF00FF', '#888800', '#FF4444', '#4444FF']
        self._cmap_color_index = 0         # Index into default color cycle

        # --- LINE DRAWING SETTINGS (GUI-controlled) ---
        # Drawing mode: "Freehand" (click to add points), "H" (horizontal), "V" (vertical), "Coord" (manual x,y)
        self._cmap_line_mode = tk.StringVar(value="Freehand")
        # Profile x-axis: "distance" (arc length) or "position" (use x for horizontal lines, y for vertical)
        self._cmap_profile_xmode = tk.StringVar(value="distance")
        # Profile source: how Z is sampled along drawn lines
        # "Raw - nearest point": KD-tree nearest measured point (no averaging)
        # "Raw - row/column": actual measured sweep row/column for H/V lines
        # "Grid - nearest node": snap to closest zi node (no bilinear averaging)
        # "Grid - bilinear": interpolated grid, bilinear sampling (original)
        self._cmap_profile_source = tk.StringVar(value="Raw - nearest point")
        # Raw (uninterpolated) data + KD-tree for raw profile sampling
        self._cmap_raw_xyz = None
        self._cmap_kdtree = None
        self._cmap_raw_tol = float('inf')    # max distance line->nearest point
        self._cmap_raw_tol_x = float('inf')  # half X spacing (row/col mode)
        self._cmap_raw_tol_y = float('inf')  # half Y spacing (row/col mode)
        # Manual coordinate entry vars for "Coord" mode
        self._cmap_coord_x = tk.StringVar(value="0")
        self._cmap_coord_y = tk.StringVar(value="0")
        # Horizontal/Vertical line span controls (in data coordinates)
        self._cmap_h_y = tk.StringVar(value="0")       # Y value of horizontal line
        self._cmap_h_xmin = tk.StringVar(value="")     # X start (blank = full extent min)
        self._cmap_h_xmax = tk.StringVar(value="")     # X end   (blank = full extent max)
        self._cmap_v_x = tk.StringVar(value="0")       # X value of vertical line
        self._cmap_v_ymin = tk.StringVar(value="")     # Y start (blank = full extent min)
        self._cmap_v_ymax = tk.StringVar(value="")     # Y end   (blank = full extent max)
        # Fine line width for H/V lines (can be edited later in Line Settings too)
        self._cmap_hv_width = tk.StringVar(value="2.5")
        # Selected line index (for single-line operations like delete/adjust)
        self._cmap_selected_idx = None
        # Status text shown in the Line Profile Tools popup
        self.draw_line_status = tk.StringVar(value="")
        # Window handle for the Line Profile Tools popup (None when closed)
        self._line_tools_window = None
        
        # --- SCREEN DIMENSIONS (for responsive design) ---
        self.screen_width = self.root.winfo_screenwidth()
        self.screen_height = self.root.winfo_screenheight()
        
        # --- MARGIN PERSISTENCE (saves toolbar adjustments across Update Plot) ---
        self._plot_initialized = False

        # --- VIEW PERSISTENCE (toolbar zoom/pan survives Update Plot) ---
        # _view_end   = limits at the END of the last plot (baseline for
        #               detecting a user zoom/pan since then)
        # _view_saved = the user's zoomed view to restore after a rebuild,
        #               sticky until cleared (plot-type change / range-field
        #               edit / Reset Ranges); without the stickiness the zoom
        #               would be lost again on the SECOND toggle after a
        #               restore.
        # _view_fields= range-field strings at the end of the last plot; a
        #               later change means the user edited X/Y ranges, so
        #               the fields take over and the zoom is dropped.
        self._view_end = None      # [(xlim, ylim, xscale, yscale), ...]
        self._view_saved = None    # same layout, or None = autoscale/fields
        self._view_fields = None   # (x_min, x_max, y_min, y_max, y2_..., x2_...)
        self._view_axes = []       # axes_list the snapshots came from
        self._view_data = None     # what was plotted (files/columns/divides)
        self._view_ptype = None    # plot type the snapshots belong to

        # --- CONTROL PANE WIDTH (fit pane to natural content width once) ---
        self._control_pane_fitted = False

        # Defaults of every Axes-window setting, for the 'Reset Axes' button
        self._axes_defaults = self._snapshot_axes_settings()
        self.setup_ui()

        # Size the left pane after the widgets are laid out
        self.root.after(200, self._fit_control_pane)

    def setup_ui(self):
        main_container = tk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self.main_paned = main_container
        main_container.pack(fill=tk.BOTH, expand=True)

        control_container = ttk.Frame(main_container)
        self.control_container = control_container
        main_container.add(control_container, width=420)

        canvas_scroll = tk.Canvas(control_container, highlightthickness=0)
        self.control_canvas = canvas_scroll
        scrollbar = ttk.Scrollbar(control_container, orient="vertical", command=canvas_scroll.yview)
        control_frame = ttk.Frame(canvas_scroll, padding="10")
        self.control_frame = control_frame

        control_frame.bind("<Configure>", lambda e: canvas_scroll.configure(scrollregion=canvas_scroll.bbox("all")))
        canvas_scroll.create_window((0, 0), window=control_frame, anchor="nw")
        canvas_scroll.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas_scroll.pack(side="left", fill="both", expand=True)
        #plot_frame = ttk.Frame(main_container)
        def _on_main_mousewheel(event):
            canvas_scroll.yview_scroll(int(-1 * (event.delta / 120)), "units")
        def _bind_main_mousewheel(event):
            canvas_scroll.bind_all("<MouseWheel>", _on_main_mousewheel)
        def _unbind_main_mousewheel(event):
            canvas_scroll.unbind_all("<MouseWheel>")
        canvas_scroll.bind('<Enter>', _bind_main_mousewheel)
        canvas_scroll.bind('<Leave>', _unbind_main_mousewheel)
        control_frame.bind('<Enter>', _bind_main_mousewheel)
        control_frame.bind('<Leave>', _unbind_main_mousewheel)

        plot_frame = ttk.Frame(main_container)
        main_container.add(plot_frame)

        # === Control Panel ===
        row = 0
        ttk.Label(control_frame, text="DATA FILES", font=('Arial', 10, 'bold')).grid(row=row, column=0, columnspan=4,
                                                                                     sticky='w', pady=(0, 5))
        row += 1
        ttk.Button(control_frame, text="Load Data File", command=self.load_files).grid(row=row, column=0,
                                                                                          columnspan=4, sticky='ew',
                                                                                          pady=5)
        row += 1
        if dnd_available(self.root):
            ttk.Label(control_frame, text="Tip: you can also drag files, folders or a session (.json)\n"
                                          "from Explorer onto this window.",
                      foreground='gray', font=('Arial', 8)).grid(row=row, column=0, columnspan=4, sticky='w')
            row += 1

        # Compact dataset list with button to open separate window
        ds_frame = ttk.Frame(control_frame)
        ds_frame.grid(row=row, column=0, columnspan=4, sticky='ew', pady=5)
        ds_sb = ttk.Scrollbar(ds_frame, orient='vertical')
        self.dataset_listbox = tk.Listbox(ds_frame, selectmode='extended', height=3, yscrollcommand=ds_sb.set,
                                          exportselection=False)
        ds_sb.config(command=self.dataset_listbox.yview)
        self.dataset_listbox.pack(side='left', fill='both', expand=True)
        ds_sb.pack(side='right', fill='y')
        self.dataset_listbox.bind('<<ListboxSelect>>', self.on_dataset_selection_change)
        row += 1
        
        # Button frame for dataset management
        ds_btn_frame = ttk.Frame(control_frame)
        ds_btn_frame.grid(row=row, column=0, columnspan=4, sticky='ew', pady=2)
        ttk.Button(ds_btn_frame, text="Unload", command=self.unload_files, width=10).pack(side='left', padx=2)
        ttk.Button(ds_btn_frame, text="Dataset Manager", command=self.open_dataset_window, width=16).pack(side='left', padx=2)
        row += 1

        # --- SESSION CACHE BUTTONS ---
        cache_frame = ttk.Frame(control_frame)
        cache_frame.grid(row=row, column=0, columnspan=4, sticky='ew', pady=5)
        ttk.Button(cache_frame, text="Save Session", command=self.save_session).pack(side='left', expand=True, fill='x', padx=2)
        ttk.Button(cache_frame, text="Load Session", command=self.load_session).pack(side='left', expand=True, fill='x', padx=2)
        row += 1
        ttk.Button(control_frame, text="Set Cache Folder", command=self.set_cache_folder).grid(row=row, column=0,
                                                                                               columnspan=4, sticky='ew',
                                                                                               pady=2)
        row += 1

        ttk.Label(control_frame, text="Axis Ref. File:").grid(row=row, column=0, columnspan=2, sticky='w')
        self.axis_ref_combo = ttk.Combobox(control_frame, state='readonly', width=20)
        self.axis_ref_combo.grid(row=row, column=2, columnspan=2, sticky='ew', pady=5)
        self.axis_ref_combo.bind('<<ComboboxSelected>>', self.populate_column_selectors)
        row += 1
        ttk.Checkbutton(control_frame, text="Show All Columns (Union)", variable=self.merge_cols_var,
                        command=lambda: self.populate_column_selectors(None)).grid(row=row, column=0, columnspan=4,
                                                                                   sticky='w', pady=2)
        row += 1
        ttk.Separator(control_frame, orient='horizontal').grid(row=row, column=0, columnspan=4, sticky='ew', pady=10)
        row += 1

        # --- PLOT SETTINGS ---
        ttk.Label(control_frame, text="PLOT SETTINGS", font=('Arial', 10, 'bold')).grid(row=row, column=0, columnspan=4,
                                                                                        sticky='w', pady=(0, 5))
        row += 1
        ttk.Label(control_frame, text="Plot Type:").grid(row=row, column=0, columnspan=2, sticky='w')
        self.plot_type = ttk.Combobox(control_frame,
                                      values=["Line", "Scatter", "Color Map", "Dual Y-Axis", "XXY (Dual X)", "XYXY (Dual X+Y)", "3D Line"],
                                      state='readonly', width=20)
        self.plot_type.current(0)
        self.plot_type.grid(row=row, column=2, columnspan=2, sticky='ew', pady=5)
        self.plot_type.bind('<<ComboboxSelected>>', self.on_plot_type_change)
        row += 1

        # --- Color Controls ---
        ttk.Label(control_frame, text="Color Mode:").grid(row=row, column=0, sticky='w')
        c_mode = ttk.Combobox(control_frame, textvariable=self.v_color_mode, values=["Cycle", "Gradient", "Group"],
                              state='readonly', width=10)
        c_mode.grid(row=row, column=1, sticky='ew', padx=2)
        c_mode.bind('<<ComboboxSelected>>', lambda e: self.update_plot())

        c_map = ttk.Combobox(control_frame, textvariable=self.v_cmap_name, values=COLORMAPS,
                             state='readonly', width=12)
        c_map.grid(row=row, column=2, columnspan=2, sticky='ew', padx=2)
        c_map.bind('<<ComboboxSelected>>', lambda e: (self._draw_cmap_preview(), self.update_plot()))
        # Arrow keys cycle colormaps instantly (no popdown dance)
        c_map.bind('<Down>', self._combo_arrow_step)
        c_map.bind('<Up>', self._combo_arrow_step)
        row += 1

        # --- Colormap Preview Bar (labels drawn inside canvas to avoid clipping on small screens) ---
        self.cmap_preview_canvas = tk.Canvas(control_frame, height=20, highlightthickness=1, 
                                              highlightbackground='#cccccc')
        self.cmap_preview_canvas.grid(row=row, column=0, columnspan=4, sticky='ew', pady=(0, 5), padx=2)
        self._cmap_preview_photo = None  # Keep reference to prevent garbage collection
        # Bind resize to redraw the preview when control panel width changes
        self.cmap_preview_canvas.bind('<Configure>', lambda e: self._draw_cmap_preview())
        row += 1

        ttk.Label(control_frame, text="X Axis:").grid(row=row, column=0, sticky='w')
        self.x_combo = ttk.Combobox(control_frame, state='readonly', width=20)
        self.x_combo.grid(row=row, column=2, columnspan=2, sticky='ew', pady=5)
        row += 1
        ttk.Checkbutton(control_frame, text="Use X from Ref. File (Cross-File)", variable=self.use_ref_x_var).grid(
            row=row, column=0, columnspan=4, sticky='w', pady=2)
        row += 1

        self.y_container_frame = ttk.Frame(control_frame)
        self.y_container_frame.grid(row=row, column=0, columnspan=4, sticky='ew')
        row += 1

        self.y_list_frame = ttk.Frame(self.y_container_frame)
        self.y_list_frame.pack(fill='both', expand=True)
        ttk.Label(self.y_list_frame, text="Y Axis (Multiple):").pack(anchor='w')
        y_sb = ttk.Scrollbar(self.y_list_frame, orient='vertical')
        self.y_listbox = tk.Listbox(self.y_list_frame, selectmode='multiple', height=6, yscrollcommand=y_sb.set,
                                    exportselection=False)
        y_sb.config(command=self.y_listbox.yview)
        self.y_listbox.pack(side='left', fill='both', expand=True)
        y_sb.pack(side='right', fill='y')

        self.y_dual_frame = ttk.Frame(self.y_container_frame)
        ttk.Label(self.y_dual_frame, text="Left Axis Y:", foreground="blue").pack(anchor='w', pady=(5, 0))
        self.y1_combo = ttk.Combobox(self.y_dual_frame, state='readonly')
        self.y1_combo.pack(fill='x', pady=2)
        ttk.Label(self.y_dual_frame, text="Right Axis Y:", foreground="red").pack(anchor='w', pady=(5, 0))
        self.y2_combo = ttk.Combobox(self.y_dual_frame, state='readonly')
        self.y2_combo.pack(fill='x', pady=2)


        # --- XXY (Dual X) frame ---
        self.xxy_frame = ttk.Frame(self.y_container_frame)
        # Shared Y
        y_row = ttk.Frame(self.xxy_frame)
        y_row.pack(fill='x', pady=2)
        ttk.Label(y_row, text="Y Column:", width=10).pack(side='left')
        self.xxy_y_combo = ttk.Combobox(y_row, state='readonly')
        self.xxy_y_combo.pack(side='left', fill='x', expand=True)
        # X1 section
        ttk.Separator(self.xxy_frame, orient='horizontal').pack(fill='x', pady=4)
        ttk.Label(self.xxy_frame, text="X1 (Bottom):", foreground="blue", font=('Arial', 9, 'bold')).pack(anchor='w')
        x1_f = ttk.Frame(self.xxy_frame)
        x1_f.pack(fill='x', pady=1)
        ttk.Label(x1_f, text="Files:", width=10).pack(side='left')
        x1_sb = ttk.Scrollbar(x1_f, orient='vertical')
        self.xxy_x1_files = tk.Listbox(x1_f, selectmode='multiple', height=3, yscrollcommand=x1_sb.set, exportselection=False)
        x1_sb.config(command=self.xxy_x1_files.yview)
        self.xxy_x1_files.pack(side='left', fill='both', expand=True)
        x1_sb.pack(side='right', fill='y')
        x1c = ttk.Frame(self.xxy_frame)
        x1c.pack(fill='x', pady=1)
        ttk.Label(x1c, text="X Col:", width=10).pack(side='left')
        self.xxy_x1_col = ttk.Combobox(x1c, state='readonly')
        self.xxy_x1_col.pack(side='left', fill='x', expand=True)
        # X2 section
        ttk.Separator(self.xxy_frame, orient='horizontal').pack(fill='x', pady=4)
        ttk.Label(self.xxy_frame, text="X2 (Top):", foreground="red", font=('Arial', 9, 'bold')).pack(anchor='w')
        x2_f = ttk.Frame(self.xxy_frame)
        x2_f.pack(fill='x', pady=1)
        ttk.Label(x2_f, text="Files:", width=10).pack(side='left')
        x2_sb = ttk.Scrollbar(x2_f, orient='vertical')
        self.xxy_x2_files = tk.Listbox(x2_f, selectmode='multiple', height=3, yscrollcommand=x2_sb.set, exportselection=False)
        x2_sb.config(command=self.xxy_x2_files.yview)
        self.xxy_x2_files.pack(side='left', fill='both', expand=True)
        x2_sb.pack(side='right', fill='y')
        x2c = ttk.Frame(self.xxy_frame)
        x2c.pack(fill='x', pady=1)
        ttk.Label(x2c, text="X Col:", width=10).pack(side='left')
        self.xxy_x2_col = ttk.Combobox(x2c, state='readonly')
        self.xxy_x2_col.pack(side='left', fill='x', expand=True)

        # --- XYXY (Dual X+Y) frame ---
        self.xyxy_frame = ttk.Frame(self.y_container_frame)
        # X1 Y1 section
        ttk.Label(self.xyxy_frame, text="X1 Y1 (Bottom-Left):", foreground="blue", font=('Arial', 9, 'bold')).pack(anchor='w')
        xy1_f = ttk.Frame(self.xyxy_frame)
        xy1_f.pack(fill='x', pady=1)
        ttk.Label(xy1_f, text="Files:", width=10).pack(side='left')
        xy1_sb = ttk.Scrollbar(xy1_f, orient='vertical')
        self.xyxy_x1y1_files = tk.Listbox(xy1_f, selectmode='multiple', height=3, yscrollcommand=xy1_sb.set, exportselection=False)
        xy1_sb.config(command=self.xyxy_x1y1_files.yview)
        self.xyxy_x1y1_files.pack(side='left', fill='both', expand=True)
        xy1_sb.pack(side='right', fill='y')
        xy1c = ttk.Frame(self.xyxy_frame)
        xy1c.pack(fill='x', pady=1)
        ttk.Label(xy1c, text="X Col:", width=10).pack(side='left')
        self.xyxy_x1_col = ttk.Combobox(xy1c, state='readonly')
        self.xyxy_x1_col.pack(side='left', fill='x', expand=True)
        xy1y = ttk.Frame(self.xyxy_frame)
        xy1y.pack(fill='x', pady=1)
        ttk.Label(xy1y, text="Y Col:", width=10).pack(side='left')
        self.xyxy_y1_col = ttk.Combobox(xy1y, state='readonly')
        self.xyxy_y1_col.pack(side='left', fill='x', expand=True)
        # X2 Y2 section
        ttk.Separator(self.xyxy_frame, orient='horizontal').pack(fill='x', pady=4)
        ttk.Label(self.xyxy_frame, text="X2 Y2 (Top-Right):", foreground="red", font=('Arial', 9, 'bold')).pack(anchor='w')
        xy2_f = ttk.Frame(self.xyxy_frame)
        xy2_f.pack(fill='x', pady=1)
        ttk.Label(xy2_f, text="Files:", width=10).pack(side='left')
        xy2_sb = ttk.Scrollbar(xy2_f, orient='vertical')
        self.xyxy_x2y2_files = tk.Listbox(xy2_f, selectmode='multiple', height=3, yscrollcommand=xy2_sb.set, exportselection=False)
        xy2_sb.config(command=self.xyxy_x2y2_files.yview)
        self.xyxy_x2y2_files.pack(side='left', fill='both', expand=True)
        xy2_sb.pack(side='right', fill='y')
        xy2c = ttk.Frame(self.xyxy_frame)
        xy2c.pack(fill='x', pady=1)
        ttk.Label(xy2c, text="X Col:", width=10).pack(side='left')
        self.xyxy_x2_col = ttk.Combobox(xy2c, state='readonly')
        self.xyxy_x2_col.pack(side='left', fill='x', expand=True)
        xy2y = ttk.Frame(self.xyxy_frame)
        xy2y.pack(fill='x', pady=1)
        ttk.Label(xy2y, text="Y Col:", width=10).pack(side='left')
        self.xyxy_y2_col = ttk.Combobox(xy2y, state='readonly')
        self.xyxy_y2_col.pack(side='left', fill='x', expand=True)

        # --- 3D Line options (sweep direction + view angle) ---
        self.frame_3d = ttk.Frame(self.y_container_frame)
        sf3 = ttk.Frame(self.frame_3d)
        sf3.pack(fill='x', pady=(4, 1))
        ttk.Label(sf3, text="Sweep lines:").pack(side='left')
        self.sweep_dir_combo = ttk.Combobox(sf3, textvariable=self.v_3d_sweep_dir,
                                            values=["Along X (per Y step)",
                                                    "Along Y (per X step)",
                                                    "Both directions"],
                                            state='readonly', width=20)
        self.sweep_dir_combo.pack(side='left', fill='x', expand=True, padx=4)
        self.sweep_dir_combo.bind('<<ComboboxSelected>>', lambda e: self.update_plot())
        ttk.Label(self.frame_3d,
                  text="Along X: one line per stepped Y value (X swept, runs along X).\n"
                       "Along Y: perpendicular — one line per X step (Y swept).",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(anchor='w')
        vf3 = ttk.Frame(self.frame_3d)
        vf3.pack(fill='x', pady=2)
        ttk.Label(vf3, text="Elev (θ°):").pack(side='left')
        ttk.Entry(vf3, textvariable=self.v_3d_elev, width=7).pack(side='left', padx=3)
        ttk.Label(vf3, text="Azim (φ°):").pack(side='left', padx=(8, 0))
        ttk.Entry(vf3, textvariable=self.v_3d_azim, width=7).pack(side='left', padx=3)
        ttk.Label(vf3, text="(live)", font=('Arial', 8, 'italic'), foreground='gray').pack(side='left', padx=4)
        ttk.Label(self.frame_3d,
                  text="CSV of fixed X values for perpendicular Y-sweeps, or 'all' = every X step.\n"
                       "Blank = X-sweeps only (one line per stepped Y value).",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(anchor='w')

        ttk.Label(control_frame, text="Z Axis (Color):").grid(row=row, column=0, sticky='w')
        self.z_combo = ttk.Combobox(control_frame, state='readonly', width=20)
        self.z_combo.grid(row=row, column=2, columnspan=2, sticky='ew', pady=5)
        row += 1

        ttk.Checkbutton(control_frame, text="X Log Scale", variable=self.x_log).grid(row=row, column=0, columnspan=2,
                                                                                     sticky='w', pady=2)
        ttk.Checkbutton(control_frame, text="Y Log Scale", variable=self.y_log).grid(row=row, column=2, columnspan=2,
                                                                                     sticky='w', pady=2)
        row += 1
        ttk.Checkbutton(control_frame, text="Z Log Scale (Color Map)",
                        variable=self.z_log,
                        command=self.update_plot).grid(row=row, column=0, columnspan=4, sticky='w', pady=2)
        row += 1
        # Interpolation method + grid resolution (cubic is slow on large datasets)
        interp_frame = ttk.Frame(control_frame)
        interp_frame.grid(row=row, column=0, columnspan=4, sticky='w', pady=2)
        ttk.Label(interp_frame, text="Interp:").pack(side='left')
        interp_combo = ttk.Combobox(interp_frame, textvariable=self._cmap_interp_method,
                                    values=["cubic", "linear", "nearest"], state='readonly', width=8)
        interp_combo.pack(side='left', padx=2)
        interp_combo.bind('<<ComboboxSelected>>', lambda e: self.update_plot())
        interp_combo.bind('<Down>', self._combo_arrow_step)
        interp_combo.bind('<Up>', self._combo_arrow_step)
        ttk.Label(interp_frame, text="Grid:").pack(side='left', padx=(8, 0))
        ttk.Entry(interp_frame, textvariable=self._cmap_grid_res, width=6).pack(side='left', padx=2)
        ttk.Label(interp_frame, text="(linear/nearest are much faster)", font=('Arial', 8, 'italic'),
                  foreground='gray').pack(side='left', padx=4)
        ttk.Label(interp_frame, text="Display:").pack(side='left', padx=(8, 0))
        disp_combo = ttk.Combobox(interp_frame, textvariable=self.cmap_display_interp,
                                  values=["Sharp", "Bilinear", "Bicubic", "Auto"],
                                  state='readonly', width=8)
        disp_combo.pack(side='left', padx=2)
        disp_combo.bind('<<ComboboxSelected>>', lambda e: self.update_plot())
        row += 1
        ttk.Separator(control_frame, orient='horizontal').grid(row=row, column=0, columnspan=4, sticky='ew', pady=10)
        row += 1

        # --- CONFIGURATION ---
        ttk.Label(control_frame, text="CONFIGURATION", font=('Arial', 10, 'bold')).grid(row=row, column=0, columnspan=4,
                                                                                        sticky='w', pady=(0, 5))
        row += 1
        btn_frame = ttk.Frame(control_frame)
        btn_frame.grid(row=row, column=0, columnspan=4, sticky='ew')
        row += 1
        # All axis settings (X, Y, X2, Y2, Z) live in the Axes window;
        # title / legend / background / grid / colorbar in Figure & Legend.
        ttk.Button(btn_frame, text="Axes", command=self.open_axes_dialog).grid(row=0, column=0, padx=2,
                                                                               pady=2, sticky='ew')
        ttk.Button(btn_frame, text="Styles", command=self.open_style_dialog).grid(row=0, column=1, padx=2, pady=2,
                                                                                  sticky='ew')
        ttk.Button(btn_frame, text="Figure & Legend", command=self.open_figure_dialog).grid(row=1, column=0,
                                                                                            columnspan=2, padx=2,
                                                                                            pady=2, sticky='ew')
        btn_frame.columnconfigure(0, weight=1)
        btn_frame.columnconfigure(1, weight=1)
        
        # Legend Order button
        ttk.Button(btn_frame, text="Legend Order", command=self.open_legend_order_dialog).grid(row=2, column=0, columnspan=2, padx=2, pady=2, sticky='ew')

        # Groups button (Group color mode: assign series to color groups)
        ttk.Button(btn_frame, text="Groups", command=self.open_groups_dialog).grid(row=3, column=0, columnspan=2, padx=2, pady=2, sticky='ew')

        ttk.Separator(control_frame, orient='horizontal').grid(row=row, column=0, columnspan=4, sticky='ew', pady=10)
        row += 1
        ttk.Button(control_frame, text="Update Plot", command=self.update_plot).grid(row=row, column=0, columnspan=4,
                                                                                     sticky='ew', pady=5)
        row += 1
        # Show All button for restoring hidden lines
        ttk.Button(control_frame, text="Show All Lines", command=self.show_all_lines).grid(row=row, column=0, columnspan=4,
                                                                                     sticky='ew', pady=5)
        row += 1
        
        # --- LINE DRAWING ON COLOR MAP ---
        # Single button opens a dedicated window for all line-profile controls
        # (keeps the main control panel uncluttered)
        ttk.Button(control_frame, text="🛠  Line Profile Tools",
                   command=self._open_line_tools_dialog).grid(
            row=row, column=0, columnspan=4, sticky='ew', pady=5)
        row += 1
        control_frame.columnconfigure(2, weight=1)
        control_frame.columnconfigure(3, weight=1)

        # --- Arrow-key instant cycling on axis selectors ---
        # Comboboxes: Down/Up steps to the adjacent value and commits
        # immediately (fires <<ComboboxSelected>> -> update_plot).
        for _cb in (self.y1_combo, self.y2_combo,
                    self.xxy_y_combo, self.xxy_x1_col, self.xxy_x2_col,
                    self.xyxy_x1_col, self.xyxy_y1_col,
                    self.xyxy_x2_col, self.xyxy_y2_col):
            _cb.bind('<<ComboboxSelected>>', lambda e: self.update_plot())
            _cb.bind('<Down>', self._combo_arrow_step)
            _cb.bind('<Up>', self._combo_arrow_step)
        # X axis: swap in the column's remembered label / X range, then replot
        # (arrow-key cycling goes through the same handler)
        self.x_combo.bind('<<ComboboxSelected>>', self._on_x_col_change)
        self.x_combo.bind('<Down>', self._combo_arrow_step)
        self.x_combo.bind('<Up>', self._combo_arrow_step)
        # Z axis: swap in the column's remembered label / Z range, then replot
        # (arrow-key cycling goes through the same handler)
        self.z_combo.bind('<<ComboboxSelected>>', self._on_z_col_change)
        self.z_combo.bind('<Down>', self._combo_arrow_step)
        self.z_combo.bind('<Up>', self._combo_arrow_step)
        # Y listbox (multi-select): arrows replace the selection with the
        # adjacent column; mouse click still toggles multi-select.
        self.y_listbox.bind('<Down>', self._ylist_arrow_step)
        self.y_listbox.bind('<Up>', self._ylist_arrow_step)

        # Set minimum window size to ensure toolbar is visible on smaller screens
        self.root.minsize(900, 600)
        
        self.fig = Figure(figsize=(10, 7), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_frame)
        self.canvas.draw_idle()
        
        # Create and pack toolbar FIRST at the bottom so it's always visible
        toolbar = NavigationToolbar2Tk(self.canvas, plot_frame)
        toolbar.update()
        self.toolbar = toolbar  # 3D rotate handler checks toolbar.mode
        
        # Then pack canvas with expand - this ensures toolbar stays visible
        self.canvas.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        
        empty_msg = ('Load a data file to begin\n(or drag files here)' if dnd_available(self.root)
                     else 'Load data file to begin')
        self.ax.text(0.5, 0.5, empty_msg, ha='center', va='center', fontsize=16, color='gray')

        # accept dropped files anywhere on the main areas of the window
        enable_file_drop(self.root,
                         [self.root, self.canvas.get_tk_widget(), plot_frame,
                          self.control_canvas, self.control_frame, self.dataset_listbox],
                         self._on_files_dropped)
        self.ax.set_xticks([]);
        self.ax.set_yticks([])
        self.canvas.draw_idle()
        
        # Bind right-click on canvas for context menu (works even when no legend is visible)
        self.canvas.mpl_connect('button_press_event', self._on_canvas_right_click)

        # Hover a data line -> its legend entry bolds (connected ONCE; the
        # line->text mapping is refreshed on every plot update)
        self.canvas.mpl_connect('motion_notify_event', self._on_plot_hover)

        # 3D Line: drag-to-rotate (NavigationToolbar2Tk has no 3D orbit)
        self._rot3d_press_cid = self.canvas.mpl_connect('button_press_event', self._on_3d_rotate_press)
        self._rot3d_drag_cid = self.canvas.mpl_connect('motion_notify_event', self._on_3d_rotate_drag)
        self._rot3d_release_cid = self.canvas.mpl_connect('button_release_event', self._on_3d_rotate_release)
        
        # Draw initial colormap preview
        self.root.after(100, self._draw_cmap_preview)

    def _fit_control_pane(self):
        """Size the left control pane to the natural width of its widgets.

        The pane starts at a fixed 420 px, which is narrower than the content
        (rows span four columns of entries/comboboxes), clipping the right
        side of the controls. Runs at startup (and retries until the layout
        is realized), then leaves the pane user-resizable.
        """
        if self._control_pane_fitted:
            return
        try:
            self.control_frame.update_idletasks()
            need = self.control_frame.winfo_reqwidth()
            if need > 50:
                need += 35  # frame padding + vertical scrollbar allowance
                self.main_paned.paneconfigure(self.control_container,
                                              width=need, minsize=need)
                self._control_pane_fitted = True
            else:
                self.root.after(300, self._fit_control_pane)
        except Exception:
            pass

    def _draw_cmap_preview(self):
        """Render the currently selected colormap as a horizontal gradient bar in the control panel."""
        try:
            canvas = self.cmap_preview_canvas
            # Wait until the canvas is displayed to get its actual width
            canvas.update_idletasks()
            w = canvas.winfo_width()
            h = canvas.winfo_height()
            if w < 2 or h < 2:
                # Canvas not yet rendered, retry after a short delay
                self.root.after(100, self._draw_cmap_preview)
                return
            
            # Get the colormap
            cmap_name = self.v_cmap_name.get()
            try:
                cmap = plt.get_cmap(cmap_name)
            except ValueError:
                return
            
            # Build the gradient image pixel by pixel (full canvas width)
            from tkinter import PhotoImage
            img = PhotoImage(width=w, height=h)
            
            # Sample the colormap across the width
            row_colors = []
            for x in range(w):
                val = x / max(w - 1, 1)
                r, g, b, _ = cmap(val)
                hex_color = f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
                row_colors.append(hex_color)
            
            # Build a single row string and replicate for all rows
            row_str = "{" + " ".join(row_colors) + "}"
            img.put(" ".join([row_str] * h))
            
            # Keep reference to prevent garbage collection
            self._cmap_preview_photo = img
            
            # Draw on canvas — full-width gradient with Min/Max text overlaid
            canvas.delete("all")
            canvas.create_image(0, 0, anchor='nw', image=img)
            # Pick contrasting text color based on edge colors
            r0, g0, b0, _ = cmap(0.0)
            r1, g1, b1, _ = cmap(1.0)
            lum0 = 0.299 * r0 + 0.587 * g0 + 0.114 * b0
            lum1 = 0.299 * r1 + 0.587 * g1 + 0.114 * b1
            col0 = 'white' if lum0 < 0.5 else 'black'
            col1 = 'white' if lum1 < 0.5 else 'black'
            canvas.create_text(4, h // 2, text="Min", anchor='w', font=('Arial', 7, 'bold'), fill=col0)
            canvas.create_text(w - 4, h // 2, text="Max", anchor='e', font=('Arial', 7, 'bold'), fill=col1)
        except Exception as e:
            print(f"Colormap preview error: {e}")

    # --- HELPER METHODS FOR RESPONSIVE DESIGN ---
    
    def get_dialog_size(self, width_pct=0.35, height_pct=0.85, max_width=None, max_height=None, min_width=350, min_height=300):
        """Calculate dialog size based on screen dimensions.
        
        Args:
            width_pct: Percentage of screen width (default 35%)
            height_pct: Percentage of screen height (default 85%)
            max_width: Maximum width in pixels
            max_height: Maximum height in pixels
            min_width: Minimum width in pixels
            min_height: Minimum height in pixels
        
        Returns:
            Tuple of (width, height) in pixels
        """
        w = int(self.screen_width * width_pct)
        h = int(self.screen_height * height_pct)
        
        if max_width:
            w = min(max_width, w)
        if max_height:
            h = min(max_height, h)
        
        w = max(min_width, w)
        h = max(min_height, h)

        # Clamp to the usable work area so dialogs never extend under the
        # Windows taskbar (or off-screen on small / 14-inch laptops).
        work_w, work_h = self._get_work_area()
        if work_w > 0 and work_h > 0:
            w = min(w, work_w)
            h = min(h, work_h)
        
        return w, h

    def _get_work_area(self):
        """Return the usable work area (width, height) excluding the taskbar.

        Uses the Win32 API on Windows (SystemParametersInfoW, SPI_GETWORKAREA);
        falls back to the full screen size on other platforms or on failure.
        """
        try:
            import ctypes
            class RECT(ctypes.Structure):
                _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                            ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
            rect = RECT()
            # SPI_GETWORKAREA = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                return rect.right - rect.left, rect.bottom - rect.top
        except Exception:
            pass
        return self.screen_width, self.screen_height

    def _set_dialog_geometry(self, dialog, w, h, parent=None):
        """Set a dialog's size and center it within the usable work area.

        Ensures the whole dialog (including the bottom button bar) stays
        visible by clamping to the work area and positioning within it.
        """
        work_w, work_h = self._get_work_area()
        # Final clamp: never exceed the usable work area.
        w = min(w, work_w) if work_w > 0 else w
        h = min(h, work_h) if work_h > 0 else h

        if parent is not None:
            try:
                parent.update_idletasks()
                px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
                py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
            except Exception:
                px = (work_w - w) // 2
                py = (work_h - h) // 2
        else:
            px = (work_w - w) // 2
            py = (work_h - h) // 2

        # Keep the top-left inside the work area so the bottom is never cut off.
        if work_w > 0 and work_h > 0:
            px = max(0, min(px, work_w - w))
            py = max(0, min(py, work_h - h))
        else:
            px = max(0, px)
            py = max(0, py)

        dialog.geometry(f"{w}x{h}+{px}+{py}")
    
    def create_scrollable_dialog(self, parent, title, width_pct=0.35, height_pct=0.85, 
                                  max_width=None, max_height=None, min_width=350, min_height=300,
                                  auto_width=False):
        """Create a scrollable dialog window.
        
        Args:
            auto_width: If True, adjust width based on content after dialog is built (disabled by default)
        
        Returns:
            Tuple of (dialog, content_frame, canvas) where content_frame is the scrollable area
        """
        d = tk.Toplevel(parent)
        d.title(title)
        
        # Calculate size based on screen - use min_width as the actual width to ensure buttons fit
        w, h = self.get_dialog_size(width_pct, height_pct, max_width, max_height, min_width, min_height)
        
        # Ensure minimum width of 450 to accommodate buttons (3 buttons x 12 chars + padding)
        w = max(w, 450)
        
        # Center the dialog on parent
        d.geometry(f"{w}x{h}")
        d.transient(parent)
        
        # Create main container to hold scrollable area and button frame
        main_container = ttk.Frame(d)
        main_container.pack(fill='both', expand=True)
        
        # Create button frame FIRST at bottom (before canvas so it stays visible)
        btn_container = ttk.Frame(main_container)
        btn_container.pack(side='bottom', fill='x', pady=10, padx=10)
        
        # Create scrollable frame (fills remaining space above buttons)
        canvas = tk.Canvas(main_container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_container, orient="vertical", command=canvas.yview)
        content_frame = ttk.Frame(canvas, padding=10)
        
        content_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=content_frame, anchor="nw")
        
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        
        # Enable mousewheel scrolling for this dialog only
        def on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<MouseWheel>", on_mousewheel)
        content_frame.bind("<MouseWheel>", on_mousewheel)
        
        # Function to adjust width based on content (disabled by default)
        def adjust_width():
            pass  # No-op since auto_width is disabled
        
        # Cleanup binding when dialog closes
        def on_close():
            canvas.unbind("<MouseWheel>")
            content_frame.unbind("<MouseWheel>")
            d.destroy()
        d.protocol("WM_DELETE_WINDOW", on_close)
        
        # Store adjust function on dialog for later use (no-op)
        d.adjust_width = adjust_width
        
        return d, content_frame, canvas, main_container, btn_container

    def _create_scrollable_tabbed_dialog(self, parent, title, width_pct=0.40, height_pct=0.80,
                                          max_width=None, max_height=None,
                                          min_width=450, min_height=400):
        """Create a tabbed (ttk.Notebook) dialog whose button bar is never cut off.

        Layout::

            main_container
              +-- btn_container      (packed 'bottom' -> PINNED, always visible)
              +-- canvas + scrollbar (fills the rest)
                    +-- notebook_host (width synced to canvas)
                          +-- ttk.Notebook

        Returns ``(dialog, notebook, main_container, btn_container)``.
        """
        d = tk.Toplevel(parent)
        d.title(title)
        d.transient(parent)

        w, h = self.get_dialog_size(width_pct, height_pct, max_width, max_height,
                                    min_width, min_height)
        self._set_dialog_geometry(d, w, h, parent=parent)

        main_container = ttk.Frame(d)
        main_container.pack(fill='both', expand=True)

        # Pinned button bar at the bottom (packed first so it is always visible).
        btn_container = ttk.Frame(main_container)
        btn_container.pack(side='bottom', fill='x', pady=10, padx=10)

        # Scrollable area hosting the Notebook.
        canvas = tk.Canvas(main_container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_container, orient='vertical', command=canvas.yview)
        notebook_host = ttk.Frame(canvas)

        notebook = ttk.Notebook(notebook_host)
        notebook.pack(fill='both', expand=True, padx=5, pady=5)

        notebook_host.bind('<Configure>',
                           lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        inner_id = canvas.create_window((0, 0), window=notebook_host, anchor='nw')

        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)

        # Keep the notebook host as wide as the canvas so content fills the width
        # and reflows instead of being clipped on the right.
        def _sync_width(_event):
            canvas.itemconfigure(inner_id, width=canvas.winfo_width())
        canvas.bind('<Configure>', _sync_width)

        # Dialog-scoped mouse-wheel scrolling: bound globally, but ignored when
        # the event originates from a different toplevel (so the main window and
        # other dialogs keep their own scrolling behaviour).
        def _on_mousewheel(event):
            try:
                if event.widget.winfo_toplevel() is not d:
                    return
            except Exception:
                return
            canvas.yview_scroll(int(-1 * (event.delta / 120)), 'units')
        d.bind_all('<MouseWheel>', _on_mousewheel)

        def _on_close():
            try:
                d.unbind_all('<MouseWheel>')
            except Exception:
                pass
            d.destroy()
        d.protocol('WM_DELETE_WINDOW', _on_close)

        return d, notebook, main_container, btn_container

    def add_dialog_buttons(self, parent, dialog, update_cmd, ok_cmd=None, cancel_cmd=None, 
                           extra_buttons=None):
        """Add standardized button frame to a dialog.
        
        Args:
            parent: Parent frame to pack buttons into (should be content_frame, not main_container)
            dialog: The dialog window (for closing on OK/Cancel)
            update_cmd: Command for Update Plot button
            ok_cmd: Optional command for OK button (default: update + close)
            cancel_cmd: Optional command for Cancel button (default: just close)
            extra_buttons: List of (text, command) tuples for additional buttons
        
        Returns:
            The button frame
        """
        # Default commands
        if ok_cmd is None:
            ok_cmd = lambda: [update_cmd(), dialog.destroy()]
        if cancel_cmd is None:
            cancel_cmd = lambda: dialog.destroy()
        
        # Create button frame at the bottom of the content
        btn_frame = ttk.Frame(parent)
        btn_frame.pack(fill='x', pady=(15, 5), side='bottom')
        
        # Create buttons - they will expand to fill available width within the frame
        ttk.Button(btn_frame, text="Update Plot", command=update_cmd).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_frame, text="OK", command=ok_cmd).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_frame, text="Cancel", command=cancel_cmd).pack(
            side='left', expand=True, fill='x', padx=2)
        
        # Add extra buttons if provided
        if extra_buttons:
            for text, cmd in extra_buttons:
                ttk.Button(btn_frame, text=text, command=cmd).pack(
                    side='left', expand=True, fill='x', padx=2)
        
        return btn_frame

    # --- DIALOG BUILDERS (FIXED FONTS) ---

    # ------------------------------------------------------------------
    # AXES WINDOW: every axis setting in one grid (one column per axis)
    # ------------------------------------------------------------------
    _X2_TYPES = ["None", "Formula from X", "Data (XXY / XYXY)"]
    _Y2_TYPES = ["None", "Formula from Y", "Data (Dual Y / XYXY)"]

    def _x2_type_now(self):
        """What the top axis currently shows (the plot type decides 'Data')."""
        if self.plot_type.get() in ("XXY (Dual X)", "XYXY (Dual X+Y)"):
            return self._X2_TYPES[2]
        return self._X2_TYPES[1] if self.enable_secondary_x.get() else self._X2_TYPES[0]

    def _y2_type_now(self):
        """What the right axis currently shows (the plot type decides 'Data')."""
        if self.plot_type.get() in ("Dual Y-Axis", "XYXY (Dual X+Y)"):
            return self._Y2_TYPES[2]
        return self._Y2_TYPES[1] if self.enable_secondary_y.get() else self._Y2_TYPES[0]

    # Every setting shown in the Axes window (tk variables, then colors).
    # The axis-break fields are cleared by reset_ranges().
    _AXES_RESET_VARS = [
        "enable_secondary_x", "enable_secondary_y",
        "v_sec_x_forward", "v_sec_x_inverse", "v_sec_y_forward", "v_sec_y_inverse",
        "v_x_div", "v_y_div", "v_x2_div", "v_y2_div", "v_z_div",
        "v_x_min", "v_x_max", "v_y_min", "v_y_max", "v_x2_min", "v_x2_max",
        "v_y2_min", "v_y2_max", "v_z_min", "v_z_max",
        "x_log", "y_log", "z_log",
        "v_xlabel", "v_ylabel", "v_x2label", "v_y2label", "v_zlabel",
        "v_xlabel_size", "v_ylabel_size", "v_x2label_size", "v_y2label_size", "v_zlabel_size",
        "v_x_pad", "v_y_pad", "v_z_pad",
        "xlabel_x", "xlabel_y", "ylabel_x", "ylabel_y", "x2label_x", "x2label_y",
        "y2label_x", "y2label_y", "zlabel_x", "zlabel_y",
        "xlabel_rotation", "ylabel_rotation", "x2label_rotation", "y2label_rotation", "zlabel_rotation",
        "v_x_maj", "v_y1_maj", "v_x2_maj", "v_y2_maj", "v_z_maj",
        "v_x_min_div", "v_y1_min_div", "v_x2_min_div", "v_y2_min_div", "v_z_min_div",
        "v_x_dec", "v_y_dec", "v_x2_dec", "v_y2_dec", "v_z_dec",
        "v_x_not", "v_y_not", "v_x2_not", "v_y2_not", "v_z_not",
        "v_xtick_size", "v_ytick_size", "v_sec_x_tick_size", "v_y2tick_size", "v_ztick_size",
        "v_x_tick_pad", "v_y1_pad", "v_x2_tick_pad", "v_y2_pad", "v_z_tick_pad",
        "v_tick_dir_x", "v_tick_dir_y", "v_tick_dir_x2", "v_tick_dir_y2", "v_tick_dir_z",
        "v_minor_tick_dir_x", "v_minor_tick_dir_y", "v_minor_tick_dir_x2",
        "v_minor_tick_dir_y2", "v_minor_tick_dir_z",
        "v_x_tick_bottom", "v_x_tick_top", "v_y_tick_left", "v_y_tick_right",
        "v_l_size", "v_major_tick_length", "v_minor_tick_length",
        "use_custom_label_positions", "use_custom_rotation", "v_y_broken_offset",
    ]
    _AXES_RESET_COLORS = [
        "xlabel_color", "ylabel_color", "x2label_color", "y2label_color", "zlabel_color",
        "xtick_color", "ytick_color", "x2tick_color", "y2tick_color", "z_tick_color",
    ]

    def _snapshot_axes_settings(self):
        snap = {}
        for n in self._AXES_RESET_VARS:
            v = getattr(self, n, None)
            if isinstance(v, tk.Variable):
                snap[n] = v.get()
        for n in self._AXES_RESET_COLORS:
            if hasattr(self, n):
                snap[n] = getattr(self, n)
        return snap

    def reset_axes_settings(self, dialog=None):
        """'Reset Axes' button: every setting in the Axes window back to its
        default (labels, ranges, ticks, notation, colors, X2/Y2 type...).
        The plot type, the data and the per-file divides are kept."""
        if not messagebox.askyesno(
                "Reset Axes",
                "Reset every setting in the Axes window to its default?\n\n"
                "This includes axis labels, ranges, breaks, log scales, ticks, notation, "
                "colors and the X2 / Y2 formula axes.\n"
                "The plot type, your data and the per-file divides are kept.",
                parent=dialog or self.root):
            return
        for n, val in getattr(self, "_axes_defaults", {}).items():
            v = getattr(self, n, None)
            if isinstance(v, tk.Variable):
                v.set(val)
            elif n in self._AXES_RESET_COLORS:
                setattr(self, n, val)
        # clears the axis breaks + remembered zoom, and redraws the plot
        self.reset_ranges()
        # reopen the window so the color buttons and the X2/Y2 selectors
        # show the reset values too
        if dialog is not None and dialog.winfo_exists():
            geom = dialog.geometry()
            dialog.destroy()
            new_d = self.open_axes_dialog()
            try:
                new_d.geometry(geom)
            except Exception:
                pass

    def open_axes_dialog(self):
        """All axis settings in one place: a grid with one column per axis
        (X bottom, Y left, X2 top, Y2 right, Z color bar)."""
        d, notebook, main_container, btn_container = self._create_scrollable_tabbed_dialog(
            self.root, "Axes",
            width_pct=0.62, height_pct=0.88, max_width=900, max_height=980,
            min_width=780, min_height=560
        )
        dir_options = ["out", "in", "inout", "none"]
        not_options = ["Scientific", "Plain", "Engineering"]
        not2_options = ["Default"] + not_options

        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="Axes")
        g = ttk.Frame(tab)
        g.pack(fill='x')
        for c in range(1, 6):
            g.columnconfigure(c, weight=1, uniform='axcol')

        heads = [("X", "bottom"), ("Y", "left"), ("X2", "top"), ("Y2", "right"), ("Z", "color bar")]
        for c, (h, sub) in enumerate(heads, start=1):
            hf = ttk.Frame(g)
            hf.grid(row=0, column=c, padx=2, pady=(0, 2))
            ttk.Label(hf, text=h, font=('Arial', 10, 'bold')).pack()
            ttk.Label(hf, text=sub, font=('Arial', 8), foreground='gray').pack()

        r = [1]

        def section(title, note=None):
            ttk.Separator(g, orient='horizontal').grid(row=r[0], column=0, columnspan=6, sticky='ew', pady=(6, 2))
            r[0] += 1
            ttk.Label(g, text=title, font=('Arial', 9, 'bold')).grid(row=r[0], column=0, sticky='w')
            if note:
                ttk.Label(g, text=note, font=('Arial', 8, 'italic'), foreground='gray').grid(
                    row=r[0], column=1, columnspan=5, sticky='w', padx=2)
            r[0] += 1

        def pick_color(attr, btn):
            c = colorchooser.askcolor(color=getattr(self, attr, None), parent=d)[1]
            if c:
                setattr(self, attr, c)
                btn.config(bg=c)
                d.lift()

        def make_cell(cell):
            # cell: None (n/a) | ('e', var) entry | ('c', var, values) combobox |
            #       ('b', var) checkbox | ('t', text) note | ('col', attr) color |
            #       ('w', builder) custom widget
            if cell is None:
                return ttk.Label(g, text="—", foreground='gray', anchor='center')
            kind = cell[0]
            if kind == 'e':
                return ttk.Entry(g, textvariable=cell[1], width=9)
            if kind == 'c':
                return ttk.Combobox(g, textvariable=cell[1], values=cell[2], width=10, state='readonly')
            if kind == 'b':
                return ttk.Checkbutton(g, variable=cell[1])
            if kind == 't':
                return ttk.Label(g, text=cell[1], foreground='gray', anchor='center', font=('Arial', 8))
            if kind == 'col':
                b = tk.Button(g, text=" ", bg=getattr(self, cell[1]), width=6)
                b.config(command=lambda a=cell[1], bb=b: pick_color(a, bb))
                return b
            if kind == 'w':
                return cell[1]()
            return None

        def row(label, cells):
            ttk.Label(g, text=label).grid(row=r[0], column=0, sticky='w', padx=(0, 6))
            widgets = []
            for c, cell in enumerate(cells, start=1):
                w = make_cell(cell)
                if w is not None:
                    w.grid(row=r[0], column=c, sticky='ew', padx=2, pady=1)
                widgets.append(w)
            r[0] += 1
            return widgets

        def two_checks(t1, v1, t2, v2):
            def build():
                f = ttk.Frame(g)
                ttk.Checkbutton(f, text=t1, variable=v1).pack(side='left')
                ttk.Checkbutton(f, text=t2, variable=v2).pack(side='left')
                return f
            return ('w', build)

        # ---------------- TYPE (top / right axis) ----------------
        section("TOP / RIGHT AXIS",
                "Formula = same quantity converted (e.g. gate voltage -> carrier density). "
                "Data = other columns/files (picked in the main panel).")
        x2t = tk.StringVar(value=self._x2_type_now())
        y2t = tk.StringVar(value=self._y2_type_now())
        type_w = row("Shows", [None, None,
                               ('c', x2t, self._X2_TYPES), ('c', y2t, self._Y2_TYPES), None])
        x2_combo, y2_combo = type_w[2], type_w[3]
        x2_combo.config(width=16)
        y2_combo.config(width=16)
        row("Formula", [None, None, ('e', self.v_sec_x_forward), ('e', self.v_sec_y_forward), None])
        type_note = ttk.Label(g, text="", font=('Arial', 8, 'italic'), foreground='gray',
                              wraplength=640, justify='left')
        type_note.grid(row=r[0], column=0, columnspan=6, sticky='w', pady=(0, 2))
        r[0] += 1

        def refresh_types():
            x2t.set(self._x2_type_now())
            y2t.set(self._y2_type_now())
            pt = self.plot_type.get()
            x2_data = pt in ("XXY (Dual X)", "XYXY (Dual X+Y)")
            y2_data = pt in ("Dual Y-Axis", "XYXY (Dual X+Y)")
            x2_combo.config(state='disabled' if x2_data else 'readonly')
            y2_combo.config(state='disabled' if y2_data else 'readonly')
            notes = ["Formula: use x (top) or y (right), e.g. x*7.2e10, 1/x, np.sqrt(x); "
                     "the inverse is found automatically. A formula axis follows the X / Y range."]
            if x2_data or y2_data:
                notes.append(f"Plot type '{pt}' sets the data axis; change the plot type in the "
                             f"main panel to use a formula axis instead.")
            type_note.config(text="  ".join(notes))

        def set_plot_type(new_pt):
            if self.plot_type.get() != new_pt:
                self.plot_type.set(new_pt)
                self.on_plot_type_change(None)

        def on_x2_type(_e=None):
            v = x2t.get()
            if v == self._X2_TYPES[2]:
                set_plot_type("XYXY (Dual X+Y)" if self.plot_type.get() == "Dual Y-Axis" else "XXY (Dual X)")
            else:
                self.enable_secondary_x.set(v == self._X2_TYPES[1])
            refresh_types()

        def on_y2_type(_e=None):
            v = y2t.get()
            if v == self._Y2_TYPES[2]:
                set_plot_type("XYXY (Dual X+Y)" if self.plot_type.get() == "XXY (Dual X)" else "Dual Y-Axis")
            else:
                self.enable_secondary_y.set(v == self._Y2_TYPES[1])
            refresh_types()

        x2_combo.bind("<<ComboboxSelected>>", on_x2_type)
        y2_combo.bind("<<ComboboxSelected>>", on_y2_type)
        refresh_types()

        # ---------------- DATA ----------------
        section("DATA", "Divide: a number, or a formula in x (x*1e-9, np.sqrt(x) ...). "
                        "X2 / Y2 divide and range apply to a data axis.")
        row("Divide / formula", [('e', self.v_x_div), ('e', self.v_y_div), ('e', self.v_x2_div),
                                 ('e', self.v_y2_div), ('e', self.v_z_div)])
        row("Min", [('e', self.v_x_min), ('e', self.v_y_min), ('e', self.v_x2_min),
                    ('e', self.v_y2_min), ('e', self.v_z_min)])
        row("Max", [('e', self.v_x_max), ('e', self.v_y_max), ('e', self.v_x2_max),
                    ('e', self.v_y2_max), ('e', self.v_z_max)])
        row("Log scale", [('b', self.x_log), ('b', self.y_log), ('t', "same as X"),
                          ('t', "same as Y"), ('b', self.z_log)])
        row("Break from", [('e', self.v_x_breaks[0][0]), ('e', self.v_y_breaks[0][0]), None, None, None])
        row("Break to", [('e', self.v_x_breaks[0][1]), ('e', self.v_y_breaks[0][1]), None, None, None])

        # ---------------- LABEL ----------------
        section("LABEL", "Blank size = 'Default label size' below.")
        row("Text", [('e', self.v_xlabel), ('e', self.v_ylabel), ('e', self.v_x2label),
                     ('e', self.v_y2label), ('e', self.v_zlabel)])
        row("Size", [('e', self.v_xlabel_size), ('e', self.v_ylabel_size), ('e', self.v_x2label_size),
                     ('e', self.v_y2label_size), ('e', self.v_zlabel_size)])
        row("Color", [('col', 'xlabel_color'), ('col', 'ylabel_color'), ('col', 'x2label_color'),
                      ('col', 'y2label_color'), ('col', 'zlabel_color')])
        row("Spacing (pad)", [('e', self.v_x_pad), ('e', self.v_y_pad), None, None, ('e', self.v_z_pad)])
        row("Position x", [('e', self.xlabel_x), ('e', self.ylabel_x), ('e', self.x2label_x),
                           ('e', self.y2label_x), ('e', self.zlabel_x)])
        row("Position y", [('e', self.xlabel_y), ('e', self.ylabel_y), ('e', self.x2label_y),
                           ('e', self.y2label_y), ('e', self.zlabel_y)])
        row("Rotation (°)", [('e', self.xlabel_rotation), ('e', self.ylabel_rotation),
                             ('e', self.x2label_rotation), ('e', self.y2label_rotation),
                             ('e', self.zlabel_rotation)])

        # ---------------- TICKS ----------------
        section("TICKS", "Log scale: Major step = log base (blank = 10); Minor divs 1 = decades only.")
        row("Major step", [('e', self.v_x_maj), ('e', self.v_y1_maj), ('e', self.v_x2_maj),
                           ('e', self.v_y2_maj), ('e', self.v_z_maj)])
        row("Minor divs", [('e', self.v_x_min_div), ('e', self.v_y1_min_div), ('e', self.v_x2_min_div),
                           ('e', self.v_y2_min_div), ('e', self.v_z_min_div)])
        row("Decimals", [('e', self.v_x_dec), ('e', self.v_y_dec), ('e', self.v_x2_dec),
                         ('e', self.v_y2_dec), ('e', self.v_z_dec)])
        row("Notation", [('c', self.v_x_not, not_options), ('c', self.v_y_not, not_options),
                         ('c', self.v_x2_not, not2_options), ('c', self.v_y2_not, not2_options),
                         ('c', self.v_z_not, not_options)])
        row("Label size", [('e', self.v_xtick_size), ('e', self.v_ytick_size), ('e', self.v_sec_x_tick_size),
                           ('e', self.v_y2tick_size), ('e', self.v_ztick_size)])
        row("Color", [('col', 'xtick_color'), ('col', 'ytick_color'), ('col', 'x2tick_color'),
                      ('col', 'y2tick_color'), ('col', 'z_tick_color')])
        row("Label pad", [('e', self.v_x_tick_pad), ('e', self.v_y1_pad), ('e', self.v_x2_tick_pad),
                          ('e', self.v_y2_pad), ('e', self.v_z_tick_pad)])
        row("Direction", [('c', self.v_tick_dir_x, dir_options), ('c', self.v_tick_dir_y, dir_options),
                          ('c', self.v_tick_dir_x2, dir_options), ('c', self.v_tick_dir_y2, dir_options),
                          ('c', self.v_tick_dir_z, dir_options)])
        row("Minor direction", [('c', self.v_minor_tick_dir_x, dir_options),
                                ('c', self.v_minor_tick_dir_y, dir_options),
                                ('c', self.v_minor_tick_dir_x2, dir_options),
                                ('c', self.v_minor_tick_dir_y2, dir_options),
                                ('c', self.v_minor_tick_dir_z, dir_options)])
        row("Show ticks on", [two_checks("Bottom", self.v_x_tick_bottom, "Top", self.v_x_tick_top),
                              two_checks("Left", self.v_y_tick_left, "Right", self.v_y_tick_right),
                              None, None, None])
        ttk.Label(g, text="X2 / Y2 'Default' notation = as before: follows X / Y "
                          "(automatic on the Dual Y right axis and formula axes). "
                          "Blank X2 / Y2 / Z label size = the X / Y tick size.",
                  font=('Arial', 8, 'italic'), foreground='gray', wraplength=640,
                  justify='left').grid(row=r[0], column=0, columnspan=6, sticky='w', pady=(2, 0))
        r[0] += 1

        # ---------------- GENERAL (all axes) ----------------
        ttk.Separator(tab, orient='horizontal').pack(fill='x', pady=(8, 2))
        ttk.Label(tab, text="ALL AXES", font=('Arial', 9, 'bold')).pack(anchor='w')
        gen = ttk.Frame(tab)
        gen.pack(fill='x', pady=2)
        ttk.Label(gen, text="Default label size:").grid(row=0, column=0, sticky='w')
        ttk.Entry(gen, textvariable=self.v_l_size, width=7).grid(row=0, column=1, sticky='w', padx=(2, 14))
        ttk.Label(gen, text="Tick length  major:").grid(row=0, column=2, sticky='w')
        ttk.Entry(gen, textvariable=self.v_major_tick_length, width=6).grid(row=0, column=3, sticky='w', padx=2)
        ttk.Label(gen, text="minor:").grid(row=0, column=4, sticky='w')
        ttk.Entry(gen, textvariable=self.v_minor_tick_length, width=6).grid(row=0, column=5, sticky='w', padx=2)
        ttk.Checkbutton(gen, text="Use custom label positions (figure coords: 0,0 = bottom-left, 1,1 = top-right)",
                        variable=self.use_custom_label_positions).grid(row=1, column=0, columnspan=6, sticky='w')
        ttk.Checkbutton(gen, text="Use custom label rotation",
                        variable=self.use_custom_rotation).grid(row=2, column=0, columnspan=6, sticky='w')
        ttk.Label(gen, text="Y break label offset:").grid(row=3, column=0, sticky='w')
        ttk.Entry(gen, textvariable=self.v_y_broken_offset, width=7).grid(row=3, column=1, sticky='w', padx=2)

        # ---------------- PER-FILE DIVIDE ----------------
        tab_fdiv = ttk.Frame(notebook, padding=10)
        notebook.add(tab_fdiv, text="Per-File Divide")

        ttk.Label(tab_fdiv, text="Per-Series Divide (only what is on display)",
                  font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        ttk.Label(tab_fdiv, text="Rows show only the files + Y axes currently selected in the main panel "
                                 "for the active plot type. Override the X / Y 'Divide' of the Axes tab per "
                                 "series — compare files measured with different scale factors on one axis.\n"
                                 "Blank = use the values from the Axes tab.\n"
                                 "Supports numbers or formulas (x*1e-9, x/1e10, np.sqrt(x)...).\n"
                                 "Applies to Line, Scatter, Dual Y-Axis (left Y), XXY and XYXY (bottom-left).",
                  font=('Arial', 8, 'italic'), foreground='gray', wraplength=600,
                  justify='left').pack(anchor='w', pady=(0, 5))

        def _up_div(key, axis, var):
            self.file_divs[key] = self.file_divs.get(key, {})
            self.file_divs[key][axis] = var.get()

        display_pairs = self._display_series_pairs()
        if not display_pairs:
            ttk.Label(tab_fdiv, text="(No files / Y axes selected in the main panel)",
                      foreground='gray').pack(pady=10)
        for fk, yc in display_pairs:
            ff = ttk.Frame(tab_fdiv)
            ff.pack(fill='x', pady=2)
            ttk.Label(ff, text=f"{fk}  [{yc}]", width=32, anchor='w').pack(side='left')
            fd = self.file_divs.get((fk, yc), {})
            xv = tk.StringVar(value=fd.get("x", ""))
            yv = tk.StringVar(value=fd.get("y", ""))
            ttk.Label(ff, text="X Div:").pack(side='left', padx=(8, 2))
            ttk.Entry(ff, textvariable=xv, width=10).pack(side='left', padx=2)
            ttk.Label(ff, text="Y Div:").pack(side='left', padx=(8, 2))
            ttk.Entry(ff, textvariable=yv, width=10).pack(side='left', padx=2)
            key = (fk, yc)
            xv.trace("w", lambda n, i, m, k=key, v=xv: _up_div(k, "x", v))
            yv.trace("w", lambda n, i, m, k=key, v=yv: _up_div(k, "y", v))

        # ---------------- buttons ----------------
        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Reset Ranges", command=self.reset_ranges, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Reset Axes", command=lambda: self.reset_axes_settings(d),
                   width=btn_width).pack(side='left', expand=True, fill='x', padx=2)
        return d

    # ------------------------------------------------------------------
    # FIGURE & LEGEND WINDOW: everything that is not an axis
    # ------------------------------------------------------------------
    def open_figure_dialog(self):
        """Title, fonts, legend, backgrounds, grid and colorbar placement."""
        d, notebook, main_container, btn_container = self._create_scrollable_tabbed_dialog(
            self.root, "Figure & Legend",
            width_pct=0.42, height_pct=0.75, max_width=600, max_height=760,
            min_width=480, min_height=480
        )

        def add_entry(parent, txt, var, width=18):
            f = ttk.Frame(parent)
            f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=width).pack(side='left')
            ttk.Entry(f, textvariable=var).pack(side='right', expand=True, fill='x')

        def choose_col(attr, btn):
            c = colorchooser.askcolor(color=getattr(self, attr, None), parent=d)[1]
            if c:
                setattr(self, attr, c)
                btn.config(bg=c)
                d.lift()

        def add_col(parent, txt, attr):
            f = ttk.Frame(parent)
            f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=18).pack(side='left')
            b = tk.Button(f, text=" ", bg=getattr(self, attr), width=8)
            b.config(command=lambda: choose_col(attr, b))
            b.pack(side='right')

        # ---- Title & Font ----
        tab_title = ttk.Frame(notebook, padding=10)
        notebook.add(tab_title, text="Title & Font")
        ttk.Label(tab_title, text="Title", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_title, "Plot Title:", self.v_title)
        add_entry(tab_title, "Title Size:", self.v_t_size)
        add_col(tab_title, "Title Color:", "title_color")
        ttk.Checkbutton(tab_title, text="Use custom label positions (also in the Axes window)",
                        variable=self.use_custom_label_positions).pack(pady=(6, 0), anchor='w')
        pf = ttk.Frame(tab_title)
        pf.pack(fill='x', pady=2)
        ttk.Label(pf, text="Title Position", width=18).pack(side='left')
        ttk.Label(pf, text="X:").pack(side='left', padx=(5, 2))
        ttk.Entry(pf, textvariable=self.title_x, width=8).pack(side='left', padx=2)
        ttk.Label(pf, text="Y:").pack(side='left', padx=(10, 2))
        ttk.Entry(pf, textvariable=self.title_y, width=8).pack(side='left', padx=2)
        ttk.Checkbutton(tab_title, text="Use custom label rotation (also in the Axes window)",
                        variable=self.use_custom_rotation).pack(pady=(6, 0), anchor='w')
        add_entry(tab_title, "Title Rotation (°):", self.title_rotation)

        ttk.Separator(tab_title, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_title, text="Font (all text)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        ttk.Label(tab_title, text="(Type in the font dropdown to search/filter fonts)",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(anchor='w')
        f_fam = ttk.Frame(tab_title)
        f_fam.pack(fill='x', pady=2)
        ttk.Label(f_fam, text="Font Family:", width=18).pack(side='left')
        from matplotlib.font_manager import fontManager
        available_fonts = sorted(set([f.name for f in fontManager.ttflist]))
        font_combo = ttk.Combobox(f_fam, textvariable=self.v_font_fam, values=available_fonts, width=25)
        font_combo.pack(side='right')
        self._setup_autocomplete_combobox(font_combo, available_fonts, d)

        # ---- Legend ----
        tab_legend = ttk.Frame(notebook, padding=10)
        notebook.add(tab_legend, text="Legend")
        ttk.Checkbutton(tab_legend, text="Show Legend", variable=self.show_legend).pack(pady=2, anchor='w')
        add_entry(tab_legend, "Legend text (csv):", self.v_legend)
        add_entry(tab_legend, "Legend Size:", self.v_leg_size)
        col_frame = ttk.Frame(tab_legend)
        col_frame.pack(fill='x', pady=2)
        ttk.Label(col_frame, text="Legend Columns:", width=18).pack(side='left')
        ttk.Combobox(col_frame, textvariable=self.legend_columns,
                     values=["1", "2", "3", "4", "5", "6", "7", "8"], width=10, state='readonly').pack(side='left')
        pos_frame = ttk.Frame(tab_legend)
        pos_frame.pack(fill='x', pady=2)
        ttk.Label(pos_frame, text="Position:", width=18).pack(side='left')
        ttk.Combobox(pos_frame, textvariable=self.legend_position,
                     values=["Best", "Upper Right", "Upper Left", "Lower Right", "Lower Left",
                             "Center Left", "Center Right", "Lower Center", "Upper Center", "Center",
                             "Outside Right", "Outside Bottom"],
                     width=18, state='readonly').pack(side='left')
        ttk.Checkbutton(tab_legend, text="Draggable Legend (click & drag to reposition)",
                        variable=self.legend_draggable).pack(pady=4, anchor='w')
        ttk.Separator(tab_legend, orient='horizontal').pack(fill='x', pady=10)
        add_col(tab_legend, "Legend Fill:", "legend_fill_color")
        add_col(tab_legend, "Legend Frame:", "legend_frame_color")
        add_entry(tab_legend, "Legend Fill Alpha:", self.legend_fill_alpha)

        # ---- Background & Grid ----
        tab_bg = ttk.Frame(notebook, padding=10)
        notebook.add(tab_bg, text="Background & Grid")
        ttk.Label(tab_bg, text="Background (alpha: 0 = transparent, 1 = opaque)",
                  font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_col(tab_bg, "Plot Background:", "plot_bg_color")
        add_entry(tab_bg, "Plot Background Alpha:", self.plot_bg_alpha, width=22)
        add_col(tab_bg, "Figure Background:", "fig_bg_color")
        add_entry(tab_bg, "Figure Background Alpha:", self.fig_bg_alpha, width=22)
        ttk.Separator(tab_bg, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_bg, text="Grid", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        grid_frame = ttk.Frame(tab_bg)
        grid_frame.pack(fill='x', pady=2)
        ttk.Checkbutton(grid_frame, text="Major Grid", variable=self.show_major_grid).grid(row=0, column=0, sticky='w', padx=5)
        ttk.Checkbutton(grid_frame, text="Minor Grid", variable=self.show_minor_grid).grid(row=0, column=1, sticky='w', padx=5)
        add_entry(tab_bg, "Grid Alpha:", self.v_grid_alpha)
        add_entry(tab_bg, "Grid Width:", self.v_grid_linewidth)
        g_ls_frame = ttk.Frame(tab_bg)
        g_ls_frame.pack(fill='x', pady=2)
        ttk.Label(g_ls_frame, text="Grid Style:", width=18).pack(side='left')
        ttk.Combobox(g_ls_frame, textvariable=self.v_grid_linestyle,
                     values=['-', '--', ':', '-.'], width=8, state='readonly').pack(side='left', padx=2)

        # ---- Colorbar ----
        tab_cbar = ttk.Frame(notebook, padding=10)
        notebook.add(tab_cbar, text="Colorbar")
        ttk.Label(tab_cbar, text="Colorbar Placement (Color Map)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        loc_frame = ttk.Frame(tab_cbar)
        loc_frame.pack(fill='x', pady=2)
        ttk.Label(loc_frame, text="Location:", width=15).pack(side='left')
        ttk.Combobox(loc_frame, textvariable=self.v_cbar_location,
                     values=["Right", "Left", "Top", "Bottom"], width=10,
                     state='readonly').pack(side='left', padx=4)
        ttk.Label(tab_cbar, text="Top/Bottom = horizontal colorbar (Z ticks/label move to its long axis).\n"
                                 "Fraction reserves part of the plot area for the bar; Shrink shortens it; "
                                 "Aspect sets length/width. Z axis label & ticks: Axes window.",
                  font=('Arial', 8, 'italic'), foreground='gray', wraplength=420,
                  justify='left').pack(anchor='w', pady=(2, 8))
        ttk.Label(tab_cbar, text="Size (blank = matplotlib default)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_cbar, "Fraction (0.15):", self.v_cbar_fraction)
        add_entry(tab_cbar, "Pad (0.02):", self.v_cbar_pad)
        add_entry(tab_cbar, "Shrink (1.0):", self.v_cbar_shrink)
        add_entry(tab_cbar, "Aspect (20):", self.v_cbar_aspect)

        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)

    # --- MAIN LOGIC ---

    def _load_csv(self, filepath):
        """Load a CSV file with header detection and footer skipping.

        Performance: never materialises the whole file as Python strings.
        Only the first 100 lines and the last 64 KB are decoded for
        header/footer detection; the full pass is a C-speed newline count.
        """
        with open(filepath, 'rb') as f:
            head = []
            for _ in range(100):
                raw = f.readline()
                if not raw:
                    break
                head.append(raw.decode('utf-8', errors='replace'))
            f.seek(0, os.SEEK_END)
            fsize = f.tell()
            f.seek(max(0, fsize - 65536))
            tail = f.read().decode('utf-8', errors='replace').splitlines()
            if fsize > 65536 and tail:
                tail = tail[1:]  # drop possibly-truncated first line of the window
            # total line count via C-speed byte scan
            total_lines = 0
            f.seek(0)
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                total_lines += chunk.count(b'\n')
            if fsize:
                f.seek(fsize - 1)
                if f.read(1) != b'\n':
                    total_lines += 1

        header_line = 0
        for i, line in enumerate(head):
            if 'time(s)' in line.lower(): header_line = i; break

        skip_footer = 0
        if head:
            header_cols = len(head[header_line].split(','))
            for line in reversed(tail):
                line = line.strip()
                if not line: skip_footer += 1; continue
                if line.startswith(';') or line.startswith('#'): skip_footer += 1; continue
                if len(line.split(',')) != header_cols: skip_footer += 1; continue
                break

        if skip_footer > 0:
            df = self._read_csv_rows(filepath, header_line,
                                     max(total_lines - header_line - 1 - skip_footer, 0))
        else:
            df = self._read_csv_rows(filepath, header_line, None)
        return self._numeric_text_columns(df)

    @staticmethod
    def _read_csv_rows(filepath, header_line, n_rows):
        if n_rows is not None:
            # data rows = all lines - lines above the header - the header line
            # itself - footer lines (without the "- 1" the first footer line
            # was read as data and turned e.g. the time column into text)
            return pl.read_csv(filepath, skip_rows=header_line,
                               n_rows=n_rows,
                               truncate_ragged_lines=True, ignore_errors=True)
        return pl.read_csv(filepath, skip_rows=header_line,
                           truncate_ragged_lines=True, ignore_errors=True)

    @staticmethod
    def _numeric_text_columns(df):
        """Turn text columns back into numbers when every value is a number.
        Polars guesses column types by reading ahead, footer lines included,
        so one footer line can make a whole numeric column (e.g. time(s))
        come back as text. Columns with real text are left alone."""
        fixes = []
        for name, dtype in zip(df.columns, df.dtypes):
            if dtype != pl.String:
                continue
            col = df[name].str.strip_chars()
            as_num = col.cast(pl.Float64, strict=False)
            non_empty = col.is_not_null() & (col != "")
            if non_empty.sum() > 0 and as_num.filter(non_empty).null_count() == 0:
                fixes.append(as_num.alias(name))
        return df.with_columns(fixes) if fixes else df

    def _load_excel(self, filepath):
        """Load an Excel file (.xlsx/.xls). Requires openpyxl."""
        try:
            import openpyxl
        except ImportError:
            raise ImportError("Excel support requires 'openpyxl'.\nInstall it with:  pip install openpyxl")
        return pl.read_excel(filepath)

    def load_files(self):
        """Open the File Loading Wizard for multi-folder file selection."""
        self.open_load_wizard()

    def open_load_wizard(self):
        """Open a File Loading Wizard that allows selecting files from multiple folders."""
        w, h = self.get_dialog_size(0.55, 0.75, max_width=800, max_height=650, min_width=550, min_height=450)
        
        wizard = tk.Toplevel(self.root)
        wizard.title("File Loading Wizard")
        wizard.geometry(f"{w}x{h}")
        wizard.transient(self.root)
        
        # Queue of file paths to load
        file_queue = []
        
        # --- TOP FRAME: Instructions ---
        top_frame = ttk.Frame(wizard, padding=(10, 10, 10, 5))
        top_frame.pack(fill='x')
        ttk.Label(top_frame, text="Add files from multiple folders, then click 'Load All' to import them.",
                  font=('Arial', 10, 'italic'), foreground='gray').pack(anchor='w')
        
        # --- MIDDLE FRAME: Listbox with file queue ---
        list_frame = ttk.Frame(wizard, padding=(10, 5, 10, 5))
        list_frame.pack(fill='both', expand=True)
        
        # Columns: # | Filename | Folder Path
        cols = ("#", "Filename", "Folder")
        tree = ttk.Treeview(list_frame, columns=cols, show='headings', selectmode='extended')
        tree.heading("#", text="#")
        tree.heading("Filename", text="Filename")
        tree.heading("Folder", text="Folder Path")
        tree.column("#", width=40, anchor='center', stretch=False)
        tree.column("Filename", width=200, minwidth=120)
        tree.column("Folder", width=350, minwidth=200)
        
        tree_sb = ttk.Scrollbar(list_frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=tree_sb.set)
        tree.pack(side='left', fill='both', expand=True)
        tree_sb.pack(side='right', fill='y')
        
        # --- INFO LABEL ---
        info_var = tk.StringVar(value="No files queued.")
        info_label = ttk.Label(wizard, textvariable=info_var, font=('Arial', 9), foreground='gray')
        info_label.pack(fill='x', padx=10, pady=(0, 5))
        
        def refresh_tree():
            """Refresh the treeview with current file_queue."""
            tree.delete(*tree.get_children())
            for i, fpath in enumerate(file_queue):
                fname = os.path.basename(fpath)
                folder = os.path.dirname(fpath)
                tree.insert('', 'end', values=(i + 1, fname, folder))
            info_var.set(f"{len(file_queue)} file(s) queued.")
        
        def add_files():
            """Open file dialog to add files (can be called multiple times from different folders)."""
            new_files = filedialog.askopenfilenames(
                parent=wizard,
                title="Select data file(s) from any folder",
                filetypes=[("Data files", "*.csv *.xlsx *.xls"),
                           ("CSV files", "*.csv"),
                           ("Excel files", "*.xlsx *.xls"),
                           ("All files", "*.*")])
            if new_files:
                # Avoid duplicates
                existing = set(file_queue)
                for f in new_files:
                    if f not in existing:
                        file_queue.append(f)
                        existing.add(f)
                refresh_tree()
        
        def add_folder():
            """Select a folder and add all CSV/Excel files from it."""
            folder = filedialog.askdirectory(parent=wizard, title="Select folder with data files")
            if not folder:
                return
            valid_ext = {'.csv', '.xlsx', '.xls'}
            existing = set(file_queue)
            count = 0
            for fname in os.listdir(folder):
                ext = os.path.splitext(fname)[1].lower()
                if ext in valid_ext:
                    full_path = os.path.join(folder, fname)
                    if full_path not in existing:
                        file_queue.append(full_path)
                        existing.add(full_path)
                        count += 1
            refresh_tree()
            if count == 0:
                messagebox.showinfo("No Files Found", f"No CSV or Excel files found in:\n{folder}", parent=wizard)
        
        def remove_selected():
            """Remove selected files from the queue."""
            sel = tree.selection()
            if not sel:
                return
            # Get indices of selected items (sorted descending to remove safely)
            indices = sorted([tree.index(item) for item in sel], reverse=True)
            for idx in indices:
                if 0 <= idx < len(file_queue):
                    file_queue.pop(idx)
            refresh_tree()
        
        def clear_all():
            """Clear the entire file queue."""
            file_queue.clear()
            refresh_tree()
        
        def load_all():
            """Load all queued files into the plotter."""
            if not file_queue:
                messagebox.showinfo("No Files", "No files queued to load. Add files first.", parent=wizard)
                return
            wizard.destroy()
            self._load_files_from_list(file_queue)
        
        def load_selected_only():
            """Load only the selected files from the queue."""
            sel = tree.selection()
            if not sel:
                messagebox.showinfo("No Selection", "Select files in the queue to load.", parent=wizard)
                return
            indices = sorted([tree.index(item) for item in sel])
            selected_paths = [file_queue[i] for i in indices if i < len(file_queue)]
            wizard.destroy()
            self._load_files_from_list(selected_paths)
        
        # --- BUTTON FRAME ---
        btn_frame = ttk.Frame(wizard, padding=(10, 5, 10, 10))
        btn_frame.pack(fill='x')
        
        # Row 1: Add/Remove buttons
        row1 = ttk.Frame(btn_frame)
        row1.pack(fill='x', pady=(0, 5))
        ttk.Button(row1, text="📁 Add Files", command=add_files, width=14).pack(side='left', padx=2)
        ttk.Button(row1, text="📂 Add Folder", command=add_folder, width=14).pack(side='left', padx=2)
        ttk.Button(row1, text="Remove Selected", command=remove_selected, width=16).pack(side='left', padx=2)
        ttk.Button(row1, text="Clear All", command=clear_all, width=10).pack(side='left', padx=2)
        
        # Row 2: Load/Cancel buttons
        row2 = ttk.Frame(btn_frame)
        row2.pack(fill='x')
        ttk.Button(row2, text="Load All", command=load_all, width=14).pack(side='left', padx=2, expand=True, fill='x')
        ttk.Button(row2, text="Load Selected Only", command=load_selected_only, width=16).pack(side='left', padx=2, expand=True, fill='x')
        ttk.Button(row2, text="Cancel", command=wizard.destroy, width=10).pack(side='left', padx=2, expand=True, fill='x')
        
        # Enable mousewheel scrolling on the tree
        def on_mousewheel(event):
            tree.yview_scroll(int(-1 * (event.delta / 120)), "units")
        tree.bind("<MouseWheel>", on_mousewheel)
        wizard.protocol("WM_DELETE_WINDOW", lambda: (tree.unbind("<MouseWheel>"), wizard.destroy()))

    def _on_files_dropped(self, paths):
        """Files / folders / a session dragged onto the window."""
        data, sessions = split_dropped_paths(paths)
        if sessions:
            if self.datasets and not messagebox.askyesno(
                    "Load Session",
                    f"Load session '{os.path.basename(sessions[0])}'?\n"
                    "This replaces the data and settings currently loaded."):
                return
            self.load_session(sessions[0])
            return
        if not data:
            messagebox.showinfo("Nothing to load",
                                "Drop CSV / Excel files, a folder containing them, "
                                "or a saved session (.json).")
            return
        # skip files that are already loaded (or dropped twice)
        loaded = list(self.dataset_paths.values())
        new = []
        for p in data:
            if not any(same_path(p, q) for q in loaded + new):
                new.append(p)
        if not new:
            messagebox.showinfo("Already loaded", "Those files are already loaded.")
            return
        self._load_files_from_list(new)

    def _load_files_from_list(self, filepaths):
        """Load a list of file paths into the datasets dictionary.
        
        Same-name files from different folders are disambiguated by appending
        the parent folder name, e.g. 'data.csv' and 'data.csv (folder_B)'.
        """
        if not filepaths:
            return
        errors = []
        for filepath in filepaths:
            try:
                ext = os.path.splitext(filepath)[1].lower()
                if ext in ('.xlsx', '.xls'):
                    df = self._load_excel(filepath)
                else:
                    df = self._load_csv(filepath)
                
                # Generate a unique key — disambiguate same-name files from different folders
                filename = os.path.basename(filepath)
                key = filename
                if key in self.datasets:
                    parent_folder = os.path.basename(os.path.dirname(filepath))
                    key = f"{filename} ({parent_folder})"
                    # If still a conflict (very rare), append counter
                    counter = 2
                    while key in self.datasets:
                        key = f"{filename} ({parent_folder}_{counter})"
                        counter += 1
                
                self.datasets[key] = df
                self.dataset_paths[key] = filepath
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {e}")
        if errors:
            messagebox.showerror("Load Errors", "Errors loading files:\n\n" + "\n".join(errors))
        # Data changed — any cached color-map interpolation is stale
        self._cmap_cache_key = None
        self._cmap_cache_zi = None
        self._cmap_multi_cache = {}
        self._cmap_raw_key = None
        self.refresh_dataset_list(new_load=True)

    def unload_files(self):
        sel = self.dataset_listbox.curselection()
        if not sel: return
        keys = [self.dataset_listbox.get(i) for i in sel]
        for k in keys:
            if k in self.datasets: del self.datasets[k]
            self.dataset_paths.pop(k, None)
            self.file_divs.pop(k, None)
            for key in [key for key in self.file_divs if isinstance(key, tuple) and key[0] == k]:
                del self.file_divs[key]
            # Drop group assignments of unloaded files (Group color mode)
            for key in [key for key in self.series_groups if isinstance(key, tuple) and key[0] == k]:
                del self.series_groups[key]
            # Drop typed member names of unloaded files
            for key in [key for key in getattr(self, 'series_members', {})
                        if isinstance(key, tuple) and key[0] == k]:
                del self.series_members[key]
        # Data changed — any cached color-map interpolation is stale
        self._cmap_cache_key = None
        self._cmap_cache_zi = None
        self._cmap_multi_cache = {}
        self._cmap_raw_key = None
        self.refresh_dataset_list(new_load=False)
        self.update_plot()

    def refresh_dataset_list(self, new_load=False):
        self.dataset_listbox.delete(0, tk.END)
        keys = list(self.datasets.keys())
        for k in keys: self.dataset_listbox.insert(tk.END, k)
        self.axis_ref_combo['values'] = keys
        if keys:
            if new_load and not self.dataset_listbox.curselection(): self.dataset_listbox.selection_set(0)
            if self.axis_ref_combo.get() not in keys: self.axis_ref_combo.current(0)
            self.populate_column_selectors(None)
        else:
            self.axis_ref_combo.set('');
            self.x_combo.set('');
            self.y_listbox.delete(0, tk.END)
            self.current_dataset_key = None;
            self.fig.clear();
            self.ax = self.fig.add_subplot(111);
            self.canvas.draw_idle()

    def on_dataset_selection_change(self, event):
        self.update_plot()

    def on_axis_ref_change(self, event):
        self.populate_column_selectors(event)

    def populate_column_selectors(self, event):
        columns = []
        if self.merge_cols_var.get():
            unique_cols = set()
            for df in self.datasets.values(): unique_cols.update(df.columns)
            columns = sorted(list(unique_cols))
            if self.datasets: self.current_dataset_key = list(self.datasets.keys())[0]
        else:
            key = self.axis_ref_combo.get()
            if key in self.datasets:
                self.current_dataset_key = key;
                columns = self.datasets[key].columns
        # Remember the current Y choices: the list is rebuilt below (e.g. when
        # another file is loaded) and the user's selection must survive it.
        prev_y = [self.y_listbox.get(i) for i in self.y_listbox.curselection()]
        prev_y1, prev_y2 = self.y1_combo.get(), self.y2_combo.get()
        self.x_combo['values'] = columns;
        self.z_combo['values'] = columns;
        self.y_listbox.delete(0, tk.END)
        for c in columns: self.y_listbox.insert(tk.END, c)
        self.y1_combo['values'] = columns;
        self.y2_combo['values'] = columns
        # Update XXY/XYXY combos
        if hasattr(self, '_update_xxy_xyxy_combos'):
            self._update_xxy_xyxy_combos()
        if columns:
            # Dual Y: keep the chosen columns if they still exist, else defaults
            if prev_y1 not in columns:
                self.y1_combo.current(0)
            if prev_y2 not in columns:
                self.y2_combo.current(1 if len(columns) > 1 else 0)
            if self.x_combo.get() not in columns: self.x_combo.set(columns[0])
            for i, c in enumerate(columns):
                if c in prev_y:
                    self.y_listbox.selection_set(i)
            if not self.y_listbox.curselection():
                idx = 1 if len(columns) > 1 else 0
                self.y_listbox.selection_set(idx)
        else:
            self.x_combo.set('')

    def on_plot_type_change(self, event):
        ptype = self.plot_type.get()
        # Auto-disable line drawing if switching away from Color Map
        if ptype != "Color Map" and self._cmap_draw_mode:
            self.toggle_draw_line_mode(force_disconnect=True)
            self._clear_cmap_lines()
        self._apply_plot_type_layout()
        self.update_plot()

    def _apply_plot_type_layout(self):
        """Show the axis-selector panel matching the current Plot Type.

        Called from on_plot_type_change AND load_session: plot_type.set()
        fires no <<ComboboxSelected>> event, so the panel would otherwise
        stay stale after a session load.
        """
        ptype = self.plot_type.get()
        self.y_dual_frame.pack_forget()
        self.xxy_frame.pack_forget()
        self.xyxy_frame.pack_forget()
        self.frame_3d.pack_forget()
        self.y_list_frame.pack_forget()
        if ptype == "3D Line":
            self.frame_3d.pack(fill='both', expand=True)
        elif ptype == "Dual Y-Axis":
            self.y_dual_frame.pack(fill='both', expand=True)
        elif ptype == "XXY (Dual X)":
            self.xxy_frame.pack(fill='both', expand=True)
        elif ptype == "XYXY (Dual X+Y)":
            self.xyxy_frame.pack(fill='both', expand=True)
        else:
            self.y_list_frame.pack(fill='both', expand=True)

    def _sync_file_listbox(self, listbox):
        """Sync a file listbox with current datasets, preserving selection."""
        old_sel_indices = listbox.curselection()
        keys = list(self.datasets.keys())
        old_sel = {keys[i] for i in old_sel_indices if i < len(keys)}
        listbox.delete(0, tk.END)
        for key in self.datasets:
            listbox.insert(tk.END, key)
            if key in old_sel:
                listbox.selection_set(tk.END)

    def _get_selected_files(self, listbox):
        """Get list of file keys selected in a listbox."""
        sel = listbox.curselection()
        keys = list(self.datasets.keys())
        return [keys[i] for i in sel if i < len(keys)]

    def _update_xxy_xyxy_combos(self):
        """Update all XXY/XYXY file listboxes and column combos."""
        columns = list(self.datasets[list(self.datasets.keys())[0]].columns) if self.datasets else []
        # Sync file listboxes
        for lb in [self.xxy_x1_files, self.xxy_x2_files, self.xyxy_x1y1_files, self.xyxy_x2y2_files]:
            self._sync_file_listbox(lb)
        # Update column combos
        for combo in [self.xxy_y_combo, self.xxy_x1_col, self.xxy_x2_col,
                      self.xyxy_x1_col, self.xyxy_y1_col, self.xyxy_x2_col, self.xyxy_y2_col]:
            combo['values'] = columns
        # Auto-set defaults if empty
        x_col = self.x_combo.get()
        for combo in [self.xxy_x1_col, self.xxy_x2_col, self.xyxy_x1_col, self.xyxy_x2_col]:
            if not combo.get() and x_col in columns:
                combo.set(x_col)
            elif not combo.get() and columns:
                combo.set(columns[0])
        y_col = self.y_listbox.curselection()
        if y_col:
            y_name = self.y_listbox.get(y_col[0])
            for combo in [self.xxy_y_combo, self.xyxy_y1_col]:
                if not combo.get() and y_name in columns:
                    combo.set(y_name)
        if columns:
            if not self.xyxy_y2_col.get():
                self.xyxy_y2_col.set(columns[0] if not y_col else self.y_listbox.get(y_col[0]))

    def get_selected_datasets(self):
        idxs = self.dataset_listbox.curselection()
        keys = [self.dataset_listbox.get(i) for i in idxs]
        return [(k, self.datasets[k]) for k in keys]

    def _display_series_pairs(self):
        """(file_key, y_col) pairs currently shown for the active plot type.

        Mirrors the series selection logic of update_plot / Style Config, so
        dialogs can offer per-series settings for exactly what is on display.
        """
        sel_ds = self.get_selected_datasets()
        ptype = self.plot_type.get()
        pairs = []
        if ptype == "Dual Y-Axis":
            y1, y2 = self.y1_combo.get(), self.y2_combo.get()
            for fk, _ in sel_ds:
                if y1: pairs.append((fk, y1))
                if y2: pairs.append((fk, y2))
        elif ptype == "XXY (Dual X)":
            y_col = self.xxy_y_combo.get()
            for fk in self._get_selected_files(self.xxy_x1_files) + self._get_selected_files(self.xxy_x2_files):
                if y_col and fk in self.datasets:
                    pairs.append((fk, y_col))
        elif ptype == "XYXY (Dual X+Y)":
            y1_col = self.xyxy_y1_col.get()
            y2_col = self.xyxy_y2_col.get()
            for fk in self._get_selected_files(self.xyxy_x1y1_files):
                if y1_col and fk in self.datasets:
                    pairs.append((fk, y1_col))
            for fk in self._get_selected_files(self.xyxy_x2y2_files):
                if y2_col and fk in self.datasets:
                    pairs.append((fk, y2_col))
        else:
            y_idxs = self.y_listbox.curselection()
            y_cols = [self.y_listbox.get(i) for i in y_idxs]
            for fk, _ in sel_ds:
                for yc in y_cols:
                    pairs.append((fk, yc))
        # De-duplicate, keep display order
        seen = set()
        uniq = []
        for p in pairs:
            if p not in seen:
                seen.add(p)
                uniq.append(p)
        return uniq

    def open_style_dialog(self):
        sel_ds = self.get_selected_datasets()
        ptype = self.plot_type.get()
        if not sel_ds: return messagebox.showinfo("Info", "Select data first.")
        pairs_to_style = []
        if ptype == "Dual Y-Axis":
            y1, y2 = self.y1_combo.get(), self.y2_combo.get()
            for fk, _ in sel_ds:
                if y1: pairs_to_style.append((fk, y1))
                if y2: pairs_to_style.append((fk, y2))
        elif ptype == "XXY (Dual X)":
            y_col = self.xxy_y_combo.get()
            x1_files = self._get_selected_files(self.xxy_x1_files)
            x2_files = self._get_selected_files(self.xxy_x2_files)
            for fk in x1_files:
                if y_col: pairs_to_style.append((fk, y_col))
            for fk in x2_files:
                if y_col: pairs_to_style.append((fk, y_col))
        elif ptype == "XYXY (Dual X+Y)":
            y1_col = self.xyxy_y1_col.get()
            y2_col = self.xyxy_y2_col.get()
            x1y1_files = self._get_selected_files(self.xyxy_x1y1_files)
            x2y2_files = self._get_selected_files(self.xyxy_x2y2_files)
            for fk in x1y1_files:
                if y1_col: pairs_to_style.append((fk, y1_col))
            for fk in x2y2_files:
                if y2_col: pairs_to_style.append((fk, y2_col))
        else:
            y_idxs = self.y_listbox.curselection()
            y_cols = [self.y_listbox.get(i) for i in y_idxs]
            for fk, _ in sel_ds:
                for yc in y_cols: pairs_to_style.append((fk, yc))
        if not pairs_to_style: return messagebox.showinfo("Info", "Select Y axes first.")

        # Use create_scrollable_dialog for consistent structure with wider window
        d, fr, cv, main_container, btn_container = self.create_scrollable_dialog(
            self.root, "Style Config",
            width_pct=0.60, height_pct=0.75, max_width=1000, max_height=650, min_width=700, min_height=300
        )

        ttk.Label(fr, text="Series").grid(row=0, column=0, padx=5, pady=5)
        ttk.Label(fr, text="Color").grid(row=0, column=1, padx=5, pady=5, columnspan=2)
        ttk.Label(fr, text="Width").grid(row=0, column=3, padx=5, pady=5)
        ttk.Label(fr, text="Type").grid(row=0, column=4, padx=5, pady=5)
        ttk.Label(fr, text="Legend").grid(row=0, column=5, padx=5, pady=5)
        ttk.Label(fr, text="In Leg.").grid(row=0, column=6, padx=5, pady=5)
        r = 1

        def pick_c(btn, k, default_color):
            c = colorchooser.askcolor(parent=d)[1]
            if c:
                if k not in self.styles: self.styles[k] = {}
                self.styles[k]['color'] = c;
                btn.config(bg=c);
                d.lift()

        def reset_c(btn, k):
            """Reset color to default (remove custom color from styles)."""
            if k in self.styles and 'color' in self.styles[k]:
                del self.styles[k]['color']
                # If styles dict is now empty, remove it
                if not self.styles[k]:
                    del self.styles[k]
            # Update button to show default state (gray placeholder)
            btn.config(bg='#d3d3d3')

        def up_w(v, k):
            if k not in self.styles: self.styles[k] = {}
            try:
                self.styles[k]['width'] = float(v)
            except:
                pass

        def up_ls(v, k):
            if k not in self.styles: self.styles[k] = {}
            self.styles[k]['linestyle'] = v

        def up_leg(v, k):
            if k not in self.styles: self.styles[k] = {}
            self.styles[k]['legend'] = v.get()

        def up_show_leg(var, k):
            """Update show_in_legend setting."""
            if k not in self.styles: self.styles[k] = {}
            self.styles[k]['show_in_legend'] = var.get()

        for fk, yc in pairs_to_style:
            k = (fk, yc);
            st = self.styles.get(k, {})
            # Show gray placeholder if no custom color is set
            has_custom_color = 'color' in st
            c = st.get('color', '#d3d3d3')
            w = st.get('width', 2.0);
            ls = st.get('linestyle', '-')
            show_in_leg = st.get('show_in_legend', True)
            
            ttk.Label(fr, text=f"{fk}\n{yc}").grid(row=r, column=0, padx=5, sticky='w')
            
            # Color button frame with color picker and reset button
            color_frame = ttk.Frame(fr)
            color_frame.grid(row=r, column=1, columnspan=2, padx=2)
            
            btn = tk.Button(color_frame, text=" ", bg=c, width=4)
            btn.config(command=lambda b=btn, k=k, dc=c: pick_c(b, k, dc))
            btn.pack(side='left', padx=1)
            
            # Reset button
            reset_btn = ttk.Button(color_frame, text="Reset", width=5)
            reset_btn.config(command=lambda b=btn, k=k: reset_c(b, k))
            reset_btn.pack(side='left', padx=1)
            
            wv = tk.StringVar(value=str(w))
            wv.trace("w", lambda n, i, m, v=wv, k=k: up_w(v.get(), k))
            ttk.Entry(fr, textvariable=wv, width=6).grid(row=r, column=3)
            lsb = ttk.Combobox(fr, values=['-', '--', '-.', ':', 'None'], width=5, state='readonly')
            lsb.set(ls);
            lsb.bind("<<ComboboxSelected>>", lambda e, b=lsb, k=k: up_ls(b.get(), k))
            lsb.grid(row=r, column=4);
            # Legend entry field
            leg_val = tk.StringVar(value=st.get('legend', ''))
            leg_entry = ttk.Entry(fr, textvariable=leg_val, width=15)
            leg_entry.grid(row=r, column=5, padx=5)
            leg_val.trace("w", lambda n, i, m, v=leg_val, k=k: up_leg(v, k))
            
            # Show in legend checkbox
            show_leg_var = tk.BooleanVar(value=show_in_leg)
            show_leg_cb = ttk.Checkbutton(fr, variable=show_leg_var, width=3)
            show_leg_cb.grid(row=r, column=6, padx=5)
            show_leg_var.trace("w", lambda n, i, m, v=show_leg_var, k=k: up_show_leg(v, k))
            
            r += 1
        
        # Add buttons to the fixed button container (outside scrollable area)
        btn_width = 12
        ttk.Button(btn_container, text="Update Plot", command=self.update_plot, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)

    def open_legend_order_dialog(self):
        """Open dialog to adjust legend order."""
        sel_ds = self.get_selected_datasets()
        ptype = self.plot_type.get()
        if not sel_ds: 
            return messagebox.showinfo("Info", "Select data first.")
        
        # Build list of series keys (same logic as update_plot)
        pairs_to_order = []
        if ptype == "Dual Y-Axis":
            y1, y2 = self.y1_combo.get(), self.y2_combo.get()
            for fk, _ in sel_ds:
                if y1: pairs_to_order.append((fk, y1))
                if y2: pairs_to_order.append((fk, y2))
        elif ptype == "XXY (Dual X)":
            y_col = self.xxy_y_combo.get()
            x1_files = self._get_selected_files(self.xxy_x1_files)
            x2_files = self._get_selected_files(self.xxy_x2_files)
            for fk in x1_files:
                if y_col: pairs_to_order.append((fk, y_col))
            for fk in x2_files:
                if y_col: pairs_to_order.append((fk, y_col))
        elif ptype == "XYXY (Dual X+Y)":
            y1_col = self.xyxy_y1_col.get()
            y2_col = self.xyxy_y2_col.get()
            x1y1_files = self._get_selected_files(self.xyxy_x1y1_files)
            x2y2_files = self._get_selected_files(self.xyxy_x2y2_files)
            for fk in x1y1_files:
                if y1_col: pairs_to_order.append((fk, y1_col))
            for fk in x2y2_files:
                if y2_col: pairs_to_order.append((fk, y2_col))
        else:
            y_idxs = self.y_listbox.curselection()
            y_cols = [self.y_listbox.get(i) for i in y_idxs]
            for fk, _ in sel_ds:
                for yc in y_cols:
                    pairs_to_order.append((fk, yc))
        
        if not pairs_to_order:
            return messagebox.showinfo("Info", "Select Y axes first.")
        
        # If legend_order is set and has valid items, use it; otherwise use default order
        # Filter legend_order to only include items that are currently in pairs_to_order
        current_order = []
        for item in self.legend_order:
            if item in pairs_to_order and item not in current_order:
                current_order.append(item)
        # Add any new items that weren't in legend_order
        for item in pairs_to_order:
            if item not in current_order:
                current_order.append(item)
        
        # Create dialog with dynamic sizing - ensure minimum width of 450 for buttons
        w, h = self.get_dialog_size(0.35, 0.70, max_width=500, max_height=500, min_width=450, min_height=350)
        
        d = tk.Toplevel(self.root)
        d.title("Legend Order")
        d.geometry(f"{w}x{h}")
        d.transient(self.root)
        frame = ttk.Frame(d, padding=10)
        frame.pack(fill='both', expand=True)
        
        ttk.Label(frame, text="Adjust the order of legend entries.\nTop item appears first in legend.", 
                  font=('Arial', 10)).pack(pady=(0, 10))
        
        # Listbox with scrollbar
        list_frame = ttk.Frame(frame)
        list_frame.pack(fill='both', expand=True)
        
        sb = ttk.Scrollbar(list_frame, orient='vertical')
        listbox = tk.Listbox(list_frame, yscrollcommand=sb.set, selectmode='single', height=10)
        sb.config(command=listbox.yview)
        listbox.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        
        # Populate listbox - show legend name if available, otherwise show key
        def get_display_text(key):
            st = self.styles.get(key, {})
            leg = st.get('legend', '').strip()
            if leg:
                return f"{leg} ({key[0]}: {key[1]})"
            return f"{key[0]}: {key[1]}"
        
        def refresh_listbox():
            listbox.delete(0, tk.END)
            for key in current_order:
                listbox.insert(tk.END, get_display_text(key))
        
        refresh_listbox()
        
        # Movement functions
        def move_up():
            sel_idx = listbox.curselection()
            if not sel_idx:
                return
            idx = sel_idx[0]
            if idx > 0:
                # Swap in current_order
                current_order[idx], current_order[idx-1] = current_order[idx-1], current_order[idx]
                refresh_listbox()
                listbox.selection_set(idx - 1)
        
        def move_down():
            sel_idx = listbox.curselection()
            if not sel_idx:
                return
            idx = sel_idx[0]
            if idx < len(current_order) - 1:
                # Swap in current_order
                current_order[idx], current_order[idx+1] = current_order[idx+1], current_order[idx]
                refresh_listbox()
                listbox.selection_set(idx + 1)
        
        def move_to_top():
            sel_idx = listbox.curselection()
            if not sel_idx:
                return
            idx = sel_idx[0]
            if idx > 0:
                item = current_order.pop(idx)
                current_order.insert(0, item)
                refresh_listbox()
                listbox.selection_set(0)
        
        def move_to_bottom():
            sel_idx = listbox.curselection()
            if not sel_idx:
                return
            idx = sel_idx[0]
            if idx < len(current_order) - 1:
                item = current_order.pop(idx)
                current_order.append(item)
                refresh_listbox()
                listbox.selection_set(len(current_order) - 1)
        
        def reset_order():
            nonlocal current_order
            current_order = pairs_to_order.copy()
            refresh_listbox()
        
        # Button frame
        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill='x', pady=10)
        
        ttk.Button(btn_frame, text="↑ Top", command=move_to_top, width=8).pack(side='left', padx=2)
        ttk.Button(btn_frame, text="↑ Up", command=move_up, width=8).pack(side='left', padx=2)
        ttk.Button(btn_frame, text="↓ Down", command=move_down, width=8).pack(side='left', padx=2)
        ttk.Button(btn_frame, text="↓ Bottom", command=move_to_bottom, width=8).pack(side='left', padx=2)
        ttk.Button(btn_frame, text="Reset", command=reset_order, width=8).pack(side='right', padx=2)
        
        # Standardized button frame at bottom
        def apply_order(close_dialog=True):
            """Apply the current order and optionally close the dialog."""
            # Merge current_order with existing legend_order
            # Preserve existing order for items not in current selection
            # Update order for items in current selection (keeping their relative positions)
            new_order = []
            added_keys = set()
            
            # First, preserve items from existing legend_order that aren't in current selection
            for key in self.legend_order:
                if key not in pairs_to_order:
                    new_order.append(key)
                    added_keys.add(key)
            
            # Then, add items from current_order (which has the user's desired order for current selection)
            for key in current_order:
                if key not in added_keys:
                    new_order.append(key)
                    added_keys.add(key)
            
            self.legend_order = new_order
            self.update_plot()
            if close_dialog:
                d.destroy()
        
        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill='x', pady=(10, 0))
        
        # Use fixed width buttons to prevent overflow
        btn_width = 12
        ttk.Button(btn_frame, text="Update Plot", command=lambda: apply_order(close_dialog=False), width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_frame, text="OK", command=lambda: apply_order(close_dialog=True), width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_frame, text="Cancel", command=d.destroy, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)

    @staticmethod
    def _auto_derive_inverse(formula_str):
        """Auto-derive the inverse of common transform formulas.
        
        Returns the inverse formula string, or None if pattern not recognized.
        """
        import re
        s = formula_str.strip()
        
        # Pattern: x * K or x*K → x / K
        m = re.match(r'^x\s*\*\s*(.+)$', s)
        if m:
            return f"x / {m.group(1)}"
        
        # Pattern: x / K or x/K → x * K
        m = re.match(r'^x\s*/\s*(.+)$', s)
        if m:
            return f"x * {m.group(1)}"
        
        # Pattern: x + K → x - K
        m = re.match(r'^x\s*\+\s*(.+)$', s)
        if m:
            return f"x - {m.group(1)}"
        
        # Pattern: x - K → x + K
        m = re.match(r'^x\s*-\s*(.+)$', s)
        if m:
            return f"x + {m.group(1)}"
        
        # Pattern: 1 / x → 1 / x (self-inverse)
        if s.strip() in ['1/x', '1 / x']:
            return '1 / x'
        
        # Pattern: K / x or K*x → swap (K*x → x/K, K/x → x/K ... actually these are trickier)
        # Pattern: K * x → x / K
        m = re.match(r'^(.+?)\s*\*\s*x$', s)
        if m:
            return f"x / {m.group(1)}"
        
        # Pattern: K / x → K / x (needs special handling — for now, not auto-inverted)
        
        # Pattern: x ** K → x ** (1/K)
        m = re.match(r'^x\s*\*\*\s*(.+)$', s)
        if m:
            try:
                k = float(m.group(1))
                inv_k = 1.0 / k
                # Use clean representation
                if inv_k == int(inv_k):
                    inv_k = int(inv_k)
                return f"x ** {inv_k}"
            except:
                pass
        
        # Pattern: np.sqrt(x) → x ** 2
        if s.strip() in ['np.sqrt(x)', 'np.sqrt( x )']:
            return 'x ** 2'
        
        # Pattern: np.log10(x) → 10 ** x
        if s.strip() in ['np.log10(x)', 'np.log10( x )']:
            return '10 ** x'
        
        # Pattern: np.log(x) → np.exp(x)
        if s.strip() in ['np.log(x)', 'np.log( x )']:
            return 'np.exp(x)'
        
        # Pattern: np.exp(x) → np.log(x)
        if s.strip() in ['np.exp(x)', 'np.exp( x )']:
            return 'np.log(x)'
        
        # Not recognized
        return None

    # --- AXIS DATA TRANSFORM (divide-by number OR formula, like secondary X-axis) ---

    @staticmethod
    def _axis_transform(data, expr_str):
        """Transform axis data using a plain number OR a formula.

        Backward compatible:
        - Empty / None -> data unchanged.
        - Pure number (e.g. "1e10", "2", "0.3048") -> divide data by it.

        Formula mode (same semantics as the secondary top X-axis):
        - Any expression that is NOT a pure number is evaluated as
          ``lambda x: <expr>`` with ``x`` bound to the data and ``np`` available.
        - Examples: "x * 4.1357e-15", "x / 1e10", "np.sqrt(x)", "1 / x", "x**2".

        On formula error, prints a message and returns the original data
        (so a typo never blanks the plot).
        """
        s = (expr_str or "").strip()
        if not s:
            return data
        # Backward-compatible: pure numeric divisor
        try:
            factor = float(s)
            if factor == 0:
                return data
            return data / factor
        except ValueError:
            pass
        # Formula mode (numpy available, like secondary X-axis)
        try:
            safe_dict = {"np": np, "__builtins__": {}}
            func = eval(f"lambda x: {s}", safe_dict)
            return func(np.asarray(data, dtype=float))
        except Exception as e:
            print(f"Axis transform error for '{s}': {e}")
            return data

    # --- AXIS BREAK HELPERS ---

    @staticmethod
    def _parse_breaks(break_list):
        """Parse a list of (start_var, end_var) tuples into sorted (start, end) pairs.
        Returns list of (start, end) tuples sorted by start, with gaps > 0."""
        breaks = []
        for s_var, e_var in break_list:
            try:
                s = float(s_var.get())
                e = float(e_var.get())
                if s < e:
                    breaks.append((s, e))
            except (ValueError, TypeError):
                pass
        breaks.sort(key=lambda x: x[0])
        # Merge overlapping breaks
        merged = []
        for s, e in breaks:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        return merged

    @staticmethod
    def _transform_data(data, breaks):
        """Transform data by subtracting cumulative break gaps.
        
        Args:
            data: numpy array of values
            breaks: sorted list of (start, end) tuples
            
        Returns:
            Transformed data array where gaps are collapsed.
            Points inside breaks are set to NaN so they are NOT drawn.
        """
        result = data.astype(float).copy()
        for s, e in breaks:
            gap = e - s
            # Use ORIGINAL data for masks to avoid incorrectly NaN'ing shifted values
            inside_original = (data >= s) & (data <= e)
            above_original = data > e
            result[inside_original] = np.nan
            result[above_original] -= gap
        return result

    @staticmethod
    def _make_break_formatter(original_breaks):
        """Create a FuncFormatter that maps display values back to original values.
        
        The formatter reverses the break transformation for tick labels.
        """
        def formatter(x, pos):
            val = x
            # Reverse: add back gaps for each break
            for s, e in original_breaks:
                gap = e - s
                if val >= s:
                    val += gap
                # Handle points that were clipped to break start
            return f'{val:.4g}'
        return formatter

    @staticmethod
    def _draw_break_indicators(ax, breaks, axis='y'):
        """Draw Origin-style axis break marks — two small diagonal slashes on the spine."""
        for s_disp, e_disp in breaks:
            mid = (s_disp + e_disp) / 2.0
            if axis == 'y':
                span = abs(ax.get_ylim()[1] - ax.get_ylim()[0]) or 1.0
                d = span * 0.01  # half-height of slash
                offset = span * 0.005  # vertical offset between the two slashes
                # Draw two parallel slashes on left and right spine
                for sx in [0.0, 1.0]:
                    for dy in [-offset, offset]:
                        ax.plot([sx - 0.010, sx + 0.010], [mid + dy - d, mid + dy + d],
                                transform=ax.get_yaxis_transform(),
                                color='k', clip_on=False, linewidth=0.8, zorder=10)
            else:
                span = abs(ax.get_xlim()[1] - ax.get_xlim()[0]) or 1.0
                d = span * 0.01
                offset = span * 0.005
                for sy in [0.0, 1.0]:
                    for dx in [-offset, offset]:
                        ax.plot([mid + dx - d, mid + dx + d], [sy - 0.010, sy + 0.010],
                                transform=ax.get_xaxis_transform(),
                                color='k', clip_on=False, linewidth=0.8, zorder=10)

    # --- COLOR MAP: SWEEP-ROW RESAMPLING (V-shaped / variable-width maps) ---

    @staticmethod
    def _axis_pitch(v):
        """Robust spacing of a (possibly jittered) 1D coordinate sweep.

        Perfect grid -> median diff. Jittered rows/columns (every value
        unique, values clustered around true sweep positions) -> median of
        the LARGE gaps between clusters. Returns None if not estimable."""
        v = np.sort(v[np.isfinite(v)])
        if v.size < 2:
            return None
        d = np.diff(v)
        med = float(np.median(d))
        if med <= 0:
            return None
        # Cluster gaps (sweep pitch) are typically 50-500x the within-cluster
        # jitter diffs; a 10x threshold keeps most of the within-cluster tail
        # out, and keeping only gaps within 4x of the LARGEST gap removes the
        # remaining stragglers.
        big = d[d > 10.0 * med]
        if big.size >= 2:
            hi = big[big > 0.25 * big.max()]
            if hi.size >= 1:
                return float(np.median(hi))
        return med

    @staticmethod
    def _cmap_pixel_extent(zi, x0, x1, y0, y1):
        """imshow extent for a grid whose first/last nodes sit AT the data
        min/max. imshow's extent is the outer EDGE of the image, so it is
        widened by half a cell on each side; otherwise every pixel is drawn
        up to half a step away from its measured position."""
        ny, nx = np.shape(zi)
        hx = (x1 - x0) / (2.0 * (nx - 1)) if nx > 1 and x1 > x0 else 0.5
        hy = (y1 - y0) / (2.0 * (ny - 1)) if ny > 1 and y1 > y0 else 0.5
        return (x0 - hx, x1 + hx, y0 - hy, y1 + hy)

    def _cmap_compute_grid(self, X, Y, Z, Xn, Yn):
        """Interpolate ONE file's (X, Y, Z) into a display grid.

        Xn/Yn are X/Y normalized to [0, 1] (unit-square geometry makes the
        interpolation invariant to X/Y divide factors).

        Returns (zi, mesh):
          zi   — 2D Z grid (NaN where unmeasured; drawn transparent)
          mesh — (mesh_x, mesh_y) when the grid is non-uniform (render with
                 pcolormesh at real coordinates), else None (imshow is exact).
        """
        # Fast path: data already forms a complete regular grid (typical for
        # measurement maps) → plain reshape, no interpolation at all.
        xu, x_inv = np.unique(Xn, return_inverse=True)
        yu, y_inv = np.unique(Yn, return_inverse=True)
        # Sweep-row path: each Y row is an X sweep with its own width / point
        # count (V-shaped maps). Resample per row instead of scattering
        # (avoids diagonal griddata streaks).
        row_res = (self._cmap_resample_rows(X, Y, Z)
                   if len(xu) * len(yu) != len(Xn) else None)
        if len(xu) * len(yu) == len(Xn):
            zi = np.full((len(yu), len(xu)), np.nan)
            zi[y_inv, x_inv] = Z
            # Sections with different x/y step widths -> non-uniform grid.
            fin_xy = np.isfinite(X) & np.isfinite(Y)
            mesh_x = np.unique(X[fin_xy])
            mesh_y = np.unique(Y[fin_xy])
            dx = np.diff(mesh_x)
            dy = np.diff(mesh_y)
            uniform = ((dx.size == 0 or np.allclose(dx, dx[0], rtol=1e-3, atol=0.0)) and
                       (dy.size == 0 or np.allclose(dy, dy[0], rtol=1e-3, atol=0.0)))
            return zi, (None if uniform else (mesh_x, mesh_y))
        if row_res is not None:
            zi, h_coords, v_coords = row_res
            dh = np.diff(h_coords)
            dv = np.diff(v_coords)
            h_uni = dh.size == 0 or np.allclose(dh, dh[0], rtol=1e-3, atol=0.0)
            v_uni = dv.size == 0 or np.allclose(dv, dv[0], rtol=1e-3, atol=0.0)
            return zi, (None if (h_uni and v_uni) else (h_coords, v_coords))
        try:
            gres = int(float(self._cmap_grid_res.get()))
        except (ValueError, TypeError):
            gres = 300
        gres = max(gres, 2)
        xi, yi = np.meshgrid(np.linspace(0.0, 1.0, gres),
                             np.linspace(0.0, 1.0, gres))
        zi = griddata((Xn, Yn), Z, (xi, yi),
                      method=self._cmap_interp_method.get())
        return zi, None

    def _cmap_resample_rows(self, X, Y, Z):
        """Resample sweep-structured data onto a common grid.

        Measurement maps where each Y row is an X sweep with its OWN start,
        end and point count (e.g. V-shaped maps whose x-range narrows with
        |gate voltage|) do not form a rectangular grid. Interpolating them
        as scattered points (griddata) smears the rows into diagonal streaks.
        Instead, every row is interpolated LINEARLY along the sweep onto a
        shared uniform grid (exact for 1D sweeps) and cells outside a
        row's measured range become NaN (masked, drawn as background).

        Also works for TRANSPOSED maps: if grouping by Y fails, the data is
        checked column-wise (group by X, sweep in Y) and the result transposed.

        Returns (zi, h_coords, v_coords) — zi[v_idx, h_idx] — or None when the
        data is not sweep-structured (caller falls back to griddata).
        """
        fin = np.isfinite(X) & np.isfinite(Y) & np.isfinite(Z)
        X, Y, Z = X[fin], Y[fin], Z[fin]
        if len(X) < 4:
            return None
        # Normal orientation: group by Y (rows), sweep along X.
        res = self._resample_sweep_groups(Y, X, Z)
        if res is not None:
            zi, sgrid, gvals = res
            return zi, sgrid, gvals
        # Transposed orientation: group by X (columns), sweep along Y.
        res = self._resample_sweep_groups(X, Y, Z)
        if res is not None:
            zi_t, sgrid, gvals = res
            return zi_t.T, gvals, sgrid
        return None

    def _resample_sweep_groups(self, g, s, z):
        """Group points by `g` (row/column coordinate) and resample each
        group's sweep in `s` onto a shared uniform grid.
        Returns (zi, sgrid, gvals) or None if the data is not sweep-structured."""
        gvals, g_inv, g_counts = np.unique(g, return_inverse=True, return_counts=True)
        n_groups = len(gvals)
        # Sweep-structured means: many groups, each with several points.
        if n_groups < 2 or 2 * n_groups > len(g) or g_counts.min() < 2:
            return None
        # Group points, sorted along the sweep within each group.
        idx = np.lexsort((s, g_inv))
        ss, zz = s[idx], z[idx]
        starts = np.concatenate(([0], np.cumsum(g_counts)[:-1]))
        # Shared sweep grid: fine enough for the densest group.
        try:
            gres = int(float(self._cmap_grid_res.get()))
        except (ValueError, TypeError):
            gres = 300
        ns = int(np.clip(max(int(g_counts.max()), gres), 2, 8000))
        sgrid = np.linspace(float(s.min()), float(s.max()), ns)
        zi = np.full((n_groups, ns), np.nan)
        for r in range(n_groups):
            a = starts[r]
            b = a + g_counts[r]
            # np.interp masks outside the group's own sweep range (left/right NaN)
            zi[r] = np.interp(sgrid, ss[a:b], zz[a:b], left=np.nan, right=np.nan)
        return zi, sgrid, gvals

    # --- GROUPS: per-series group assignment + Group color mode ---

    _GROUP_LINESTYLES = ['-', '--', '-.', ':']

    def _group_series_keys(self):
        """{(file, col): group} for non-empty assignments only."""
        return {k: g.strip() for k, g in self.series_groups.items() if g and g.strip()}

    def _ordered_groups(self):
        """Group names in stable color order.

        self.group_order entries come first (they fix each group's base
        color across selections), then any newer groups in arbitrary order.
        Groups with no members left are dropped automatically."""
        valid = set(self._group_series_keys().values())
        ordered = [g for g in self.group_order if g in valid]
        ordered += [g for g in valid if g not in ordered]
        return ordered

    @staticmethod
    def _group_member_colors(base_rgb, n_members, use_shade=True):
        """Member colors from one base hue.

        use_shade: members get a lightness ramp (dark -> light) of the
        group's base hue, so 'same family, different member' is instantly
        visible. Without shade, all members share the base color exactly
        (line style then carries the distinction)."""
        import colorsys
        base = tuple(base_rgb[:3])
        if n_members <= 1 or not use_shade:
            return [base] * max(n_members, 1)
        h, l, s = colorsys.rgb_to_hls(*base)
        out = []
        for i in range(n_members):
            li = 0.32 + (0.78 - 0.32) * (i / (n_members - 1))
            out.append(colorsys.hls_to_rgb(h, li, s))
        return out

    @staticmethod
    def _nat_key(s):
        """Natural-sort key: 'V2' < 'V10' (numeric chunks compared as ints)."""
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', str(s))]

    def _group_member_sortkey(self, key):
        """Deterministic member order inside a group: column name, then file."""
        fk, yc = key
        return (self._nat_key(yc), self._nat_key(fk))

    def _group_member_defaults(self, entries, fallback_color=None, fallback_ls='-', per_occurrence=False,
                               base_colors=None):
        """Group-based (color, linestyle) defaults for plotting entries.

        entries: list of (key, group_name) in PLOTTING order; group_name may
        be None (unassigned -> fallback values, usually the Cycle color).

        Member index (which shade / line style a series gets):
        - per_occurrence=False (default): position of the series in its
          group's FULL member list, naturally sorted by (column, file).
          This is stable and selection-independent — plotting only a subset
          of a group keeps every member's shade, so 'V=1 at 0°' and 'V=1 at
          30°' always share the same shade and line style.
        - per_occurrence=True (3D sweeps): every occurrence in `entries`
          counts as a separate member and gets its own shade.

        Returns a list of (color, linestyle) tuples aligned with `entries`.
        """
        members = {}
        for k, g in self._group_series_keys().items():
            members.setdefault(g, []).append(k)
        for g in members:
            members[g].sort(key=self._group_member_sortkey)
        counts = {g: len(m) for g, m in members.items()}
        if per_occurrence:
            occ = {}
            for _k, g in entries:
                if g:
                    occ[g] = occ.get(g, 0) + 1
            for g, n in occ.items():
                counts[g] = max(counts.get(g, 0), n)
        if not counts:
            return [(fallback_color, fallback_ls)] * len(entries)
        base_cmap = plt.get_cmap('tab10')
        ordered = [g for g in self._ordered_groups() if g in counts]
        mode = self.v_group_style.get()
        use_shade = mode in ("Shade", "Shade + Line Style")
        use_ls = mode in ("Line Style", "Shade + Line Style")
        colors_by_group = {g: self._group_member_colors((base_colors or {}).get(g, base_cmap(i % 10)[:3]),
                                                          counts[g], use_shade)
                           for i, g in enumerate(ordered)}
        pos = {g: {k: i for i, k in enumerate(mems)} for g, mems in members.items()}
        idx = {g: 0 for g in counts}
        out = []
        for key, g in entries:
            if not g:
                out.append((fallback_color, fallback_ls))
                continue
            if per_occurrence:
                i = idx[g]
                idx[g] = i + 1
            else:
                i = pos.get(g, {}).get(key, 0)
            ls = self._GROUP_LINESTYLES[i % len(self._GROUP_LINESTYLES)] if use_ls else '-'
            out.append((colors_by_group[g][i], ls))
        return out

    def _compose_group_label(self, key, fk, yc, style_leg='', member_fallback=None):
        """Legend label for a grouped series in 'Group' color mode: 'group — member'.

        The GROUP part is written once per group (Groups dialog). The MEMBER
        part is a short per-series name taken, in order of preference, from:
        1. the 'Member' field typed per series in the Groups dialog
           (e.g. '1' -> '0° — 1'),
        2. the per-series 'Legend' field in the Styles dialog (e.g. '1V'),
        3. member_fallback, when given (e.g. 3D sweep labels like 'Y=5'),
        4. the 'Legend text' mode chosen in the Groups dialog:
           Group — Member | Group — Column | Group — File |
           Group — File: Column | Group only (group name alone).
        Ungrouped series keep the legacy behaviour (custom legend as-is).
        """
        gname = (self.series_groups.get(key) or '').strip()
        if not gname:
            return style_leg or (member_fallback if member_fallback is not None else f"{fk}: {yc}")
        mode = self.v_group_legend_mode.get()
        if mode == "Group only":
            return gname
        member_name = (getattr(self, 'series_members', {}).get(key) or '').strip()
        if member_name:
            member = member_name
        elif style_leg:
            member = style_leg
        elif member_fallback is not None:
            member = member_fallback
        elif mode == "Group — File":
            member = fk
        elif mode == "Group — File: Column":
            member = f"{fk}: {yc}"
        else:  # "Group — Member" / "Group — Column" (default) -> column name
            member = yc
        return f"{gname} — {member}"

    def _group_base_colors_hex(self):
        """{group_name: hex base color} using the same tab10 mapping as plotting."""
        from matplotlib.colors import to_hex
        cmap = plt.get_cmap('tab10')
        return {g: to_hex(cmap(i % 10)) for i, g in enumerate(self._ordered_groups())}

    def open_groups_dialog(self):
        """Groups Manager: assign displayed series (file + Y column) to named
        color groups for the 'Group' color mode."""
        pairs = self._display_series_pairs()
        if not pairs:
            return messagebox.showinfo("Info", "Select data / Y axes first (pick files and Y columns in the main panel).")

        d = tk.Toplevel(self.root)
        d.title("Groups — Series Color Groups")
        w, h = self.get_dialog_size(0.55, 0.75, max_width=800, max_height=620,
                                    min_width=540, min_height=400)
        self._set_dialog_geometry(d, w, h, parent=self.root)
        d.transient(self.root)

        top = ttk.Frame(d, padding=10)
        top.pack(fill='both', expand=True)

        ttk.Label(top, text="Assign each displayed series to a group. In 'Group' color mode every group "
                            "gets one base color; members inside a group are distinguished by shade and/or "
                            "line style. Type a short name/number in a row's Member box — the legend then "
                            "shows 'group — member' (e.g. '0° — 1'). Type a new name in a row's Group box "
                            "to create a group.",
                  font=('Arial', 9, 'italic'), foreground='gray', wraplength=560,
                  justify='left').pack(anchor='w', pady=(0, 6))

        # How members within a group are told apart
        mf = ttk.Frame(top)
        mf.pack(fill='x', pady=(0, 2))
        ttk.Label(mf, text="Distinguish members by:").pack(side='left')
        _ms_cb = ttk.Combobox(mf, textvariable=self.v_group_style,
                              values=["Shade + Line Style", "Shade", "Line Style"],
                              state='readonly', width=18)
        _ms_cb.pack(side='left', padx=4)
        _ms_cb.bind('<<ComboboxSelected>>', lambda e: self.update_plot())

        # Legend label composition: write the group ONCE; each series shows
        # 'group — member' with a SHORT member name (Member field typed below,
        # else Styles legend, else column / file per this setting).
        lf = ttk.Frame(top)
        lf.pack(fill='x', pady=2)
        ttk.Label(lf, text="Legend text:").pack(side='left')
        _lt_cb = ttk.Combobox(lf, textvariable=self.v_group_legend_mode,
                              values=["Group — Member", "Group — Column", "Group — File",
                                      "Group — File: Column", "Group only"],
                              state='readonly', width=18)
        _lt_cb.pack(side='left', padx=4)
        _lt_cb.bind('<<ComboboxSelected>>', lambda e: self.update_plot())
        ttk.Label(lf, text="Member box / short Styles legend overrides the member part",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(side='left', padx=4)

        # Auto-assign groups from folder name / filename / column
        af = ttk.Frame(top)
        af.pack(fill='x', pady=2)
        auto_source = tk.StringVar(value="Folder name")
        pat_var = tk.StringVar()
        name_var = tk.StringVar()  # optional group-name template, {} = matched text
        ttk.Label(af, text="Auto-assign:").pack(side='left')
        ttk.Combobox(af, textvariable=auto_source,
                     values=["Folder name", "Filename", "Column"],
                     state='readonly', width=11).pack(side='left', padx=4)
        ttk.Entry(af, textvariable=pat_var, width=20).pack(side='left', padx=4)
        ttk.Label(af, text="Name:").pack(side='left')
        ttk.Entry(af, textvariable=name_var, width=18).pack(side='left', padx=4)
        ttk.Button(af, text="⚡ Auto-Assign", command=lambda: auto_assign()).pack(side='left', padx=4)
        ttk.Label(top, text="Group = the source text (folder / file stem / column) of each series. "
                            "Blank pattern = use the whole text; with a regex, the 1st capture group "
                            "of it becomes the group (e.g. angle_(\\d+) on folder 'angle_30' -> '30'). "
                            "Name (optional): template for the group name, {} = the matched text, "
                            "LaTeX allowed (e.g. $\\varphi = {}^\\circ$ -> φ = 30°). "
                            "You can still edit any group afterwards.",
                  font=('Arial', 8, 'italic'), foreground='gray', wraplength=560,
                  justify='left').pack(anchor='w', pady=(0, 2))

        # Scrollable series rows
        wrap = ttk.Frame(top)
        wrap.pack(fill='both', expand=True, pady=4)
        cv = tk.Canvas(wrap, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient='vertical', command=cv.yview)
        inner = ttk.Frame(cv)
        inner.bind('<Configure>', lambda e: cv.configure(scrollregion=cv.bbox('all')))
        _win = cv.create_window((0, 0), window=inner, anchor='nw')
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        cv.bind('<Configure>', lambda e: cv.itemconfigure(_win, width=cv.winfo_width()))

        def _wheel(e):
            cv.yview_scroll(int(-e.delta / 120), 'units')
        cv.bind('<MouseWheel>', _wheel)
        inner.bind('<MouseWheel>', _wheel)

        # Group management row
        gf = ttk.Frame(top)
        gf.pack(fill='x', pady=(6, 0))
        sel_group = tk.StringVar()
        grp_combo = ttk.Combobox(gf, textvariable=sel_group, state='readonly', width=16)
        ttk.Label(gf, text="Group:").pack(side='left')
        grp_combo.pack(side='left', padx=4)
        ttk.Button(gf, text="Rename", command=lambda: rename_group()).pack(side='left', padx=3)
        ttk.Button(gf, text="Remove", command=lambda: remove_group()).pack(side='left', padx=3)
        ttk.Button(gf, text="Clear All", command=lambda: clear_all()).pack(side='left', padx=3)
        ttk.Label(gf, text="(Remove unassigns the group's series)", font=('Arial', 8, 'italic'),
                  foreground='gray').pack(side='left', padx=6)

        def refresh_groups_ui():
            names = self._ordered_groups()
            grp_combo['values'] = names
            if names and sel_group.get() not in names:
                sel_group.set(names[0])

        def build_rows():
            for c in inner.winfo_children():
                c.destroy()
            names = self._ordered_groups()
            bases = self._group_base_colors_hex()
            hdr = ttk.Frame(inner)
            hdr.pack(fill='x', pady=2)
            ttk.Label(hdr, text="Series (file : column)", width=38, anchor='w',
                      font=('Arial', 9, 'bold')).pack(side='left')
            ttk.Label(hdr, text="Group", width=17, font=('Arial', 9, 'bold')).pack(side='left', padx=6)
            ttk.Label(hdr, text="Member", width=11, font=('Arial', 9, 'bold')).pack(side='left', padx=6)
            ttk.Label(hdr, text="Base color", font=('Arial', 9, 'bold')).pack(side='left', padx=6)
            for key in pairs:
                r = ttk.Frame(inner)
                r.pack(fill='x', pady=1)
                ttk.Label(r, text=f"{key[0]} : {key[1]}", width=38, anchor='w').pack(side='left')
                var = tk.StringVar(value=self.series_groups.get(key, ''))
                grp_cb = ttk.Combobox(r, textvariable=var, values=names, width=15)
                grp_cb.pack(side='left', padx=6)
                grp_cb.bind('<<ComboboxSelected>>', lambda e: self.update_plot())
                # Short member name typed by the user -> 'group — member' legend
                mem_var = tk.StringVar(value=getattr(self, 'series_members', {}).get(key, ''))
                mem_ent = ttk.Entry(r, textvariable=mem_var, width=10)
                mem_ent.pack(side='left', padx=6)
                # Replot as soon as the user finishes typing (Enter or focus leaves)
                mem_ent.bind('<Return>', lambda e: self.update_plot())
                mem_ent.bind('<FocusOut>', lambda e: self.update_plot())
                sw = tk.Label(r, text="        ")
                sw.pack(side='left', padx=6)

                def _up_mem(k=key, v=mem_var):
                    val = v.get().strip()
                    if val:
                        self.series_members[k] = val
                    else:
                        self.series_members.pop(k, None)

                mem_var.trace('w', lambda *_a, f=_up_mem: f())

                def _update(k=key, v=var, s=sw):
                    val = v.get().strip()
                    if val:
                        self.series_groups[k] = val
                        if val not in self.group_order:
                            self.group_order.append(val)
                    else:
                        self.series_groups.pop(k, None)
                    new_bases = self._group_base_colors_hex()
                    s.config(bg=new_bases.get(val, '#d3d3d3'))
                    refresh_groups_ui()

                var.trace('w', lambda *_a, f=_update: f())
                g0 = self.series_groups.get(key, '').strip()
                sw.config(bg=bases.get(g0, '#d3d3d3'))
            refresh_groups_ui()

        def auto_assign():
            pat = pat_var.get().strip()
            source = auto_source.get()
            template = name_var.get().strip()
            if template and "{}" not in template:
                messagebox.showerror("Bad Name",
                                     "The Name template needs {} where the matched text goes,\n"
                                     "e.g.  $\\varphi = {}^\\circ$", parent=d)
                return
            try:
                rx = re.compile(pat) if pat else None
            except re.error as e:
                messagebox.showerror("Bad Pattern", str(e), parent=d)
                return

            def _source_text(key):
                """Text the group is derived from, per the chosen source."""
                fk, yc = key
                if source == "Folder name":
                    p = self.dataset_paths.get(fk)
                    if p:
                        return os.path.basename(os.path.dirname(os.path.abspath(p)))
                    # Session-loaded files have no stored path — fall back to
                    # the '(folder)' suffix used to disambiguate same-name files.
                    m = re.match(r'^(.*) \([^)]+\)$', fk)
                    return m.group(1) if m else ""
                if source == "Filename":
                    return os.path.splitext(fk)[0]
                return yc

            matched = 0
            new_groups = {}  # new group name -> matched text (for ordering)
            for key in pairs:
                s = _source_text(key)
                if not s:
                    continue
                if rx is not None:
                    m = rx.search(s)
                    if not m:
                        continue
                    gname = (m.group(1) if m.groups() else m.group(0)).strip()
                else:
                    gname = s.strip()
                if gname:
                    raw = gname
                    if template:
                        # str.replace, not .format: LaTeX braces like ^{\circ} stay intact
                        gname = template.replace("{}", raw)
                    self.series_groups[key] = gname
                    if gname not in self.group_order and gname not in new_groups:
                        new_groups[gname] = raw
                    matched += 1
            # New groups in numeric order when the matched texts are numbers
            # (angles, voltages...: -10, 0, 9, 21 ...), otherwise as found.
            def _num(t):
                try:
                    return float(re.sub(r'[^0-9eE.+-]', '', t))
                except ValueError:
                    return None
            names = list(new_groups)
            if names and all(_num(new_groups[g]) is not None for g in names):
                names.sort(key=lambda g: _num(new_groups[g]))
            self.group_order.extend(names)
            build_rows()
            self.update_plot()
            messagebox.showinfo("Auto-Assign",
                                f"{matched} series assigned to groups (source: {source}).", parent=d)

        def rename_group():
            old = sel_group.get()
            if not old:
                return messagebox.showinfo("Info", "No group selected.", parent=d)
            from tkinter import simpledialog
            new = simpledialog.askstring("Rename Group", f"New name for group '{old}':",
                                         parent=d, initialvalue=old)
            if not new:
                return
            new = new.strip()
            if not new or new == old:
                return
            for k, g in list(self.series_groups.items()):
                if g == old:
                    self.series_groups[k] = new
            self.group_order = [new if g == old else g for g in self.group_order]
            build_rows()

        def remove_group():
            g = sel_group.get()
            if not g:
                return messagebox.showinfo("Info", "No group selected.", parent=d)
            for k in [k for k, v in self.series_groups.items() if v == g]:
                del self.series_groups[k]
            self.group_order = [x for x in self.group_order if x != g]
            build_rows()

        def clear_all():
            self.series_groups.clear()
            build_rows()

        build_rows()

        bf = ttk.Frame(top)
        bf.pack(fill='x', pady=(10, 0))
        btn_width = 12
        ttk.Button(bf, text="Update Plot", command=self.update_plot, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(bf, text="OK", command=lambda: [self.update_plot(), d.destroy()], width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(bf, text="Cancel", command=d.destroy, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)

    def update_plot(self):
        """Debounced replot: coalesce rapid triggers (arrow-key cycling,
        dialog traces, checkbox flips) into ONE full rebuild per ~50 ms.
        Immediate state is read inside _do_update_plot, so batched calls
        always plot the latest widget values."""
        if getattr(self, "_replot_after_id", None) is not None:
            try:
                self.root.after_cancel(self._replot_after_id)
            except Exception:
                pass
        self._replot_after_id = self.root.after(50, self._do_update_plot)

    @staticmethod
    def _decimate(x, y, max_pts=20000):
        """Display-only stride decimation for huge traces.

        Screen render at ~100 dpi cannot show more than ~20k points per
        line; striding keeps the visual identical while making plot()
        10-50x faster on multi-million-point sweeps. NaNs (axis breaks)
        survive striding. Export paths should keep the full data.
        ponytail: plain stride can drop a narrow spike between samples;
        swap for LTTB if peak fidelity on screen ever matters.
        """
        if x is None or len(x) <= max_pts:
            return x, y
        step = len(x) // max_pts
        return x[::step], y[::step]

    def _view_range_fields(self):
        """String snapshot of the axis-range fields (change detection).

        Editing a range field after a toolbar zoom hands axis control back
        to the fields (the remembered zoom is dropped), so a typed range
        always applies when the user actually edits it.
        """
        return tuple(v.get() for v in (self.v_x_min, self.v_x_max,
                                       self.v_y_min, self.v_y_max,
                                       self.v_y2_min, self.v_y2_max,
                                       self.v_x2_min, self.v_x2_max))

    def _view_data_signature(self):
        """Snapshot of WHAT is plotted: files, columns, divides, log scales.

        A remembered toolbar zoom belongs to the data it was made on. When a
        different file or column is shown, the old zoom would hide the new
        data (it needed 'Reset Ranges' every time), so the zoom is dropped
        and the axes autoscale to the new data. Style changes, legend clicks
        etc. leave this unchanged, so the zoom survives those redraws.
        """
        try:
            def lb(listbox):
                return tuple(listbox.get(i) for i in listbox.curselection())
            sig = [
                lb(self.dataset_listbox), lb(self.y_listbox),
                self.x_combo.get(), self.y1_combo.get(), self.y2_combo.get(), self.z_combo.get(),
                self.axis_ref_combo.get(), self.merge_cols_var.get(),
                self.v_x_div.get(), self.v_y_div.get(), self.v_x2_div.get(),
                self.v_y2_div.get(), self.v_z_div.get(),
                self.x_log.get(), self.y_log.get(), self.z_log.get(),
                repr(sorted((str(k), sorted(v.items())) for k, v in self.file_divs.items())),
            ]
            for n in getattr(self, "_SESSION_DUAL_X_COMBOS", []):
                if hasattr(self, n):
                    sig.append(getattr(self, n).get())
            for n in getattr(self, "_SESSION_DUAL_X_FILES", []):
                if hasattr(self, n):
                    sig.append(lb(getattr(self, n)))
            return tuple(sig)
        except Exception:
            return None

    def _do_update_plot(self):
        self._replot_after_id = None
        sel_ds = self.get_selected_datasets()
        if not sel_ds or self.current_dataset_key is None: return

        # --- Y-axis sticky label/range memory (Line / Scatter / Color Map) ---
        # Keyed on the FIRST selected Y column: when the selection changes,
        # swap in that column's remembered Y label / Y Min / Y Max before
        # anything is read (same behaviour as the X / Z column memory).
        try:
            if self.plot_type.get() not in ("Dual Y-Axis", "XXY (Dual X)",
                                            "XYXY (Dual X+Y)", "3D Line"):
                _ys = self.y_listbox.curselection()
                _yfirst = self.y_listbox.get(_ys[0]) if _ys else None
                if _yfirst and _yfirst != self._y_col_current:
                    self._swap_y_column_prefs(_yfirst)
        except Exception:
            pass
        
        # Save current subplot margins before clearing (preserves user toolbar adjustments)
        saved_margins = None
        try:
            sp = self.fig.subplotpars
            saved_margins = {
                'left': sp.left, 'right': sp.right,
                'top': sp.top, 'bottom': sp.bottom
            }
        except Exception:
            pass

        # --- VIEW STATE: keep toolbar zoom/pan alive across Update Plot ---
        # If the live limits differ from _view_end (the baseline recorded at
        # the end of the previous plot), the user zoomed/panned since ->
        # remember that view. _view_saved is STICKY: once zoomed, every later
        # rebuild restores it — INCLUDING over X/Y range fields set before the
        # zoom (most recent intent wins). Editing a range field after zooming
        # (fields snapshot changed) drops the zoom and hands control back to
        # the fields. Plot type / axes-layout change also clears it.
        try:
            _old_axes = list(getattr(self, '_view_axes', None) or [self.ax])
            _cur = [(a.get_xlim(), a.get_ylim(), a.get_xscale(), a.get_yscale())
                    for a in _old_axes]
            _fields_now = self._view_range_fields()
            if (getattr(self, '_view_ptype', None) != self.plot_type.get()
                    or len(_cur) != len(getattr(self, '_view_end', None) or [])
                    or _fields_now != getattr(self, '_view_fields', None)
                    # a different file / column / divide is shown: the old
                    # zoom doesn't fit the new data -> autoscale to it
                    or self._view_data_signature() != getattr(self, '_view_data', None)):
                self._view_saved = None
            elif _cur != self._view_end:
                self._view_saved = _cur
        except Exception:
            pass
        restore_view = getattr(self, '_view_saved', None)

        self.fig.clear()

        def val(var, default=None, type_fn=float):
            try:
                return type_fn(var.get())
            except:
                return default
        
        # Get custom label positions if enabled
        use_custom_pos = self.use_custom_label_positions.get()
        custom_title_pos = (0.5, 0.98)
        custom_xlabel_pos = (0.5, 0.04)
        custom_ylabel_pos = (0.04, 0.5)
        custom_y2label_pos = (0.96, 0.5)
        custom_zlabel_pos = (0.96, 0.5)
        custom_x2label_pos = (0.5, 0.98)
        
        if use_custom_pos:
            try:
                custom_title_pos = (val(self.title_x, 0.5), val(self.title_y, 0.98))
                custom_xlabel_pos = (val(self.xlabel_x, 0.5), val(self.xlabel_y, 0.04))
                custom_ylabel_pos = (val(self.ylabel_x, 0.04), val(self.ylabel_y, 0.5))
                custom_y2label_pos = (val(self.y2label_x, 0.96), val(self.y2label_y, 0.5))
                custom_zlabel_pos = (val(self.zlabel_x, 0.96), val(self.zlabel_y, 0.5))
                custom_x2label_pos = (val(self.x2label_x, 0.5), val(self.x2label_y, 0.98))
            except Exception as e:
                print(f"Error parsing custom positions: {e}")
                use_custom_pos = False
        
        # Get custom rotation settings if enabled
        use_custom_rot = self.use_custom_rotation.get()
        title_rot = 0
        xlabel_rot = 0
        ylabel_rot = 90
        y2label_rot = 90
        zlabel_rot = 90
        
        if use_custom_rot:
            title_rot = val(self.title_rotation, 0)
            xlabel_rot = val(self.xlabel_rotation, 0)
            ylabel_rot = val(self.ylabel_rotation, 90)
            y2label_rot = val(self.y2label_rotation, 90)
            zlabel_rot = val(self.zlabel_rotation, 90)

        xf_s = self.v_x_div.get()
        yf_s = self.v_y_div.get()
        y2f_s = self.v_y2_div.get()
        zf_s = self.v_z_div.get()
        t_sz = val(self.v_t_size, 14);
        l_sz = val(self.v_l_size, 12)
        # Per-axis label sizes (blank = global Axis Label Size)
        x_l_sz = val(self.v_xlabel_size, l_sz)
        y_l_sz = val(self.v_ylabel_size, l_sz)
        y2_l_sz = val(self.v_y2label_size, l_sz)
        x2_l_sz = val(self.v_x2label_size, l_sz)
        z_l_sz = val(self.v_zlabel_size, l_sz)
        leg_sz = val(self.v_leg_size, 10);
        xt_sz = val(self.v_xtick_size, 10);
        yt_sz = val(self.v_ytick_size, 10)
        # Per-axis tick sizes (blank = global Y Tick Size)
        y2t_sz = val(self.v_y2tick_size, yt_sz)
        zt_sz = val(self.v_ztick_size, yt_sz)
        font = self.v_font_fam.get()

        def get_tick_vals(prefix):
            maj = val(getattr(self, f"{prefix}_maj"), None)
            min_d = int(val(getattr(self, f"{prefix}_min_div"), 0))
            pad_attr = f"{prefix}_pad"
            if prefix == "v_x": pad_attr = "v_x_tick_pad"
            pad = val(getattr(self, pad_attr), 3.5)
            return maj, min_d, pad

        x_maj, x_min, x_pad_val = get_tick_vals("v_x")
        y1_maj, y1_min, y1_pad_val = get_tick_vals("v_y1")
        y2_maj, y2_min, y2_pad_val = get_tick_vals("v_y2")
        z_maj, z_min, z_pad_val = get_tick_vals("v_z")
        y_maj, y_min, y_pad_val = y1_maj, y1_min, y1_pad_val

        x_lab_pad = val(self.v_x_pad, 4.0);
        y_lab_pad = val(self.v_y_pad, 4.0)
        y_brk_off = val(self.v_y_broken_offset, -0.15);
        z_lab_pad = val(self.v_z_pad, 10.0)
        z_min_val = val(self.v_z_min);
        z_max_val = val(self.v_z_max)

        try:
            ptype = self.plot_type.get()
            is_3d = (ptype == "3D Line")
            xcol = self.x_combo.get()
            ycols = []
            if ptype == "Dual Y-Axis":
                if self.y1_combo.get(): ycols.append(self.y1_combo.get())
                if self.y2_combo.get(): ycols.append(self.y2_combo.get())
            elif ptype == "XYXY (Dual X+Y)":
                if self.y1_combo.get(): ycols.append(self.y1_combo.get())
                if self.y2_combo.get(): ycols.append(self.y2_combo.get())
            else:
                y_idxs = self.y_listbox.curselection()
                ycols = [self.y_listbox.get(i) for i in y_idxs]

            # XXY/XYXY use their own column selectors, skip ycols check
            if ptype not in ["XXY (Dual X)", "XYXY (Dual X+Y)"]:
                if not xcol or not ycols: raise ValueError("Select X and Y axes.")
            elif ptype == "XXY (Dual X)":
                if not self.xxy_y_combo.get(): raise ValueError("Select a Y column for XXY plot.")
            elif ptype == "XYXY (Dual X+Y)":
                if not self.xyxy_y1_col.get() or not self.xyxy_y2_col.get():
                    raise ValueError("Select Y columns for both X1Y1 and X2Y2.")

            l_txt = self.v_legend.get().strip()
            cust_legs = [l.strip() for l in l_txt.split(',')] if l_txt else []

            # --- BUILD SERIES LIST ---
            series_to_plot = []
            for fk, df in sel_ds:
                if ptype == "Dual Y-Axis":
                    if ycols and ycols[0] and ycols[0] in df.columns:
                        series_to_plot.append((fk, ycols[0], 0))
                    if len(ycols) > 1 and ycols[1] and ycols[1] in df.columns:
                        series_to_plot.append((fk, ycols[1], 1))
                elif ptype == "XXY (Dual X)":
                    # XXY uses its own file lists - skip the normal iteration
                    pass
                elif ptype == "XYXY (Dual X+Y)":
                    # XYXY uses its own file lists - skip the normal iteration
                    pass
                else:
                    for yc in ycols:
                        if yc in df.columns: series_to_plot.append((fk, yc, 0))

            # --- APPLY LEGEND ORDER TO PLOTTING ORDER ---
            # This ensures gradient colors are assigned in the correct order
            if self.legend_order:
                # Build a dict mapping (filename, column) to the full tuple (including ax_idx)
                series_dict = {}
                for item in series_to_plot:
                    key = (item[0], item[1])  # (filename, column)
                    if key not in series_dict:  # Keep first occurrence
                        series_dict[key] = item
                
                # Reorder series_to_plot according to legend_order
                ordered_series = []
                used_keys = set()
                for key in self.legend_order:
                    if key in series_dict and key not in used_keys:
                        ordered_series.append(series_dict[key])
                        used_keys.add(key)
                # Add any remaining items not in legend_order
                for item in series_to_plot:
                    key = (item[0], item[1])
                    if key not in used_keys:
                        ordered_series.append(item)
                        used_keys.add(key)
                
                if ordered_series:
                    series_to_plot = ordered_series

            X_master = None
            if self.use_ref_x_var.get():
                ref = self.axis_ref_combo.get()
                if ref in self.datasets and xcol in self.datasets[ref].columns:
                    X_master = self._axis_transform(self.datasets[ref][xcol].to_numpy(), xf_s)

            # --- PARSE AXIS BREAKS (universal — works with Line, Scatter, and Dual Y-Axis) ---
            y_breaks_orig = self._parse_breaks(self.v_y_breaks)
            x_breaks_orig = self._parse_breaks(self.v_x_breaks)
            has_y_breaks = len(y_breaks_orig) > 0 and ptype not in ("Color Map", "3D Line")
            has_x_breaks = len(x_breaks_orig) > 0 and ptype not in ("Color Map", "3D Line")

            # Build series for XXY/XYXY (uses its own file lists, not selected datasets)
            if ptype == "XXY (Dual X)":
                for fk in self._get_selected_files(self.xxy_x1_files):
                    if fk in self.datasets:
                        df = self.datasets[fk]
                        y_col = self.xxy_y_combo.get()
                        x1_col = self.xxy_x1_col.get()
                        if y_col and x1_col and y_col in df.columns and x1_col in df.columns:
                            series_to_plot.append((fk, y_col, 0))
                for fk in self._get_selected_files(self.xxy_x2_files):
                    if fk in self.datasets:
                        df = self.datasets[fk]
                        y_col = self.xxy_y_combo.get()
                        x2_col = self.xxy_x2_col.get()
                        if y_col and x2_col and y_col in df.columns and x2_col in df.columns:
                            series_to_plot.append((fk, y_col, 1))
            elif ptype == "XYXY (Dual X+Y)":
                for fk in self._get_selected_files(self.xyxy_x1y1_files):
                    if fk in self.datasets:
                        df = self.datasets[fk]
                        x1_col = self.xyxy_x1_col.get()
                        y1_col = self.xyxy_y1_col.get()
                        if x1_col and y1_col and x1_col in df.columns and y1_col in df.columns:
                            series_to_plot.append((fk, y1_col, 0))
                for fk in self._get_selected_files(self.xyxy_x2y2_files):
                    if fk in self.datasets:
                        df = self.datasets[fk]
                        x2_col = self.xyxy_x2_col.get()
                        y2_col = self.xyxy_y2_col.get()
                        if x2_col and y2_col and x2_col in df.columns and y2_col in df.columns:
                            series_to_plot.append((fk, y2_col, 1))

            # --- COLOR LOGIC: GRADIENT vs CYCLE (must be AFTER all series are built) ---
            total_lines = len(series_to_plot)
            generated_colors = []
            if self.v_color_mode.get() == "Gradient" and total_lines > 0:
                cmap = plt.get_cmap(self.v_cmap_name.get())
                generated_colors = [cmap(x) for x in np.linspace(0.0, 1.0, total_lines)] if total_lines > 1 else [
                    cmap(0.5)]
            else:
                cycle = plt.rcParams['axes.prop_cycle'].by_key()['color']
                generated_colors = [cycle[i % len(cycle)] for i in range(total_lines)]

            # --- GROUP MODE: per-series (color, linestyle) defaults ---
            # Base hue per group (tab10, order = group_order), members get a
            # shade / line-style variation inside their group. Ungrouped series
            # fall back to the Cycle color above. Manual per-series styles set
            # in the Style dialog still override these defaults.
            group_defaults = {}
            group_mode = self.v_color_mode.get() == "Group"
            # Group-aware GRADIENT: when groups exist, each GROUP gets one base
            # color sampled evenly from the selected colormap (stable via
            # group_order), members shaded inside the group — two groups can
            # never collide in color. Ungrouped series keep their own
            # per-series gradient slot.
            _grps = self._group_series_keys()
            _grad_groups = (self.v_color_mode.get() == "Gradient"
                            and any(_grps.get((fk, yc)) for (fk, yc, _axi) in series_to_plot))
            if (group_mode or _grad_groups) and total_lines > 0:
                _entries = [((fk, yc), _grps.get((fk, yc))) for (fk, yc, _axi) in series_to_plot]
                if _grad_groups:
                    _plotted = {g for _k, g in _entries if g}
                    _gnames = [g for g in self._ordered_groups() if g in _plotted]
                    _bases = {g: cmap((i + 0.5) / len(_gnames))[:3] for i, g in enumerate(_gnames)}
                    _defs = self._group_member_defaults(_entries, fallback_color=None,
                                                        base_colors=_bases)
                    for _e, _d in zip(_entries, _defs):
                        if _e[1]:  # grouped series only; ungrouped keep gradient slot
                            group_defaults.setdefault(_e[0], _d)
                else:
                    _defs = self._group_member_defaults(_entries, fallback_color=generated_colors[0] if generated_colors else None)
                    for _e, _d in zip(_entries, _defs):
                        group_defaults.setdefault(_e[0], _d)

            axes_list = []
            if ptype == "Dual Y-Axis":
                self.ax = self.fig.add_subplot(111);
                ax_right = self.ax.twinx()
                axes_list = [self.ax, ax_right]
            elif ptype == "XXY (Dual X)":
                self.ax = self.fig.add_subplot(111);
                ax_top = self.ax.twiny()
                axes_list = [self.ax, ax_top]
            elif ptype == "XYXY (Dual X+Y)":
                self.ax = self.fig.add_subplot(111);
                ax_right = self.ax.twinx()   # Independent right Y, shared bottom X
                ax2 = ax_right.twiny()       # Independent top X, shares right Y
                ax2.patch.set_visible(False)  # Transparent background so ax_right's ylabel is visible
                ax2.tick_params(top=True, bottom=False, labeltop=True, labelbottom=False)
                ax2.yaxis.tick_right()
                ax2.xaxis.tick_top()
                axes_list = [self.ax, ax2]
            elif ptype == "3D Line":
                self.ax = self.fig.add_subplot(111, projection="3d")
                axes_list = [self.ax]
            else:
                self.ax = self.fig.add_subplot(111);
                axes_list = [self.ax]

            lines, labels = [], []
            line_keys = []  # series key of each legend line (same order as `lines`)
            c_idx = 0
            
            # Track ALL line objects per series (for broken Y-axis, each series has 2 lines)
            self._series_line_groups = {}
            # Line -> legend text mapping for hover highlighting (filled when
            # the legend is created; empty otherwise)
            self._legend_text_by_line = {}
            self._hover_line = None
            self._hover_orig_width = {}
            
            # Initialize label text objects (for custom positioning later) - MUST be before plot type sections
            xlabel_text = None
            title_text = None
            ylabel_text = None
            y2label_text = None
            zlabel_text = None

            if ptype in ["Line", "Scatter", "Dual Y-Axis", "XXY (Dual X)", "XYXY (Dual X+Y)"]:
                for (fk, yc, ax_idx) in series_to_plot:
                    df = self.datasets[fk]
                    # XXY shares same Y axis — always use Y divisor (not Y2)
                    if ptype == "XXY (Dual X)":
                        curr_yf_s = yf_s
                    else:
                        curr_yf_s = yf_s if ax_idx == 0 else y2f_s

                    # Per-series divide override (compare files with different scale
                    # factors): keyed by (file, y-column); plain filename keys (older
                    # sessions) act as a file-level fallback. Blank = global divisor.
                    # Applies to the left/shared Y axis only; Y2 keeps Divide Y2.
                    _fdiv = self.file_divs.get((fk, yc)) or self.file_divs.get(fk) or {}
                    curr_xf_s = (_fdiv.get("x") or "").strip() or xf_s
                    _fydiv = (_fdiv.get("y") or "").strip()
                    if _fydiv and (ptype == "XXY (Dual X)" or ax_idx == 0):
                        curr_yf_s = _fydiv

                    x2f_s = self.v_x2_div.get()

                    if X_master is not None:
                        X_plot = X_master[:min(len(X_master), len(df))]
                        Y_plot = self._axis_transform(df[yc].to_numpy(), curr_yf_s)[:len(X_plot)]
                    elif ptype == "XXY (Dual X)" and ax_idx == 0:
                        x1c = self.xxy_x1_col.get()
                        X_plot = self._axis_transform(df[x1c].to_numpy(), curr_xf_s) if x1c and x1c in df.columns else self._axis_transform(df[xcol].to_numpy(), curr_xf_s) if xcol in df.columns else None
                        Y_plot = self._axis_transform(df[yc].to_numpy(), curr_yf_s) if yc in df.columns else None
                        if X_plot is None or Y_plot is None: continue
                    elif ptype == "XXY (Dual X)" and ax_idx == 1:
                        x2c = self.xxy_x2_col.get()
                        if x2c and x2c in df.columns:
                            X_plot = self._axis_transform(df[x2c].to_numpy(), x2f_s)
                        else: continue
                        Y_plot = self._axis_transform(df[yc].to_numpy(), curr_yf_s) if yc in df.columns else None
                        if Y_plot is None: continue
                    elif ptype == "XYXY (Dual X+Y)" and ax_idx == 0:
                        x1c = self.xyxy_x1_col.get()
                        X_plot = self._axis_transform(df[x1c].to_numpy(), curr_xf_s) if x1c and x1c in df.columns else self._axis_transform(df[xcol].to_numpy(), curr_xf_s) if xcol in df.columns else None
                        Y_plot = self._axis_transform(df[yc].to_numpy(), curr_yf_s) if yc in df.columns else None
                        if X_plot is None or Y_plot is None: continue
                    elif ptype == "XYXY (Dual X+Y)" and ax_idx == 1:
                        x2c = self.xyxy_x2_col.get()
                        if x2c and x2c in df.columns:
                            X_plot = self._axis_transform(df[x2c].to_numpy(), x2f_s)
                        else: continue
                        Y_plot = self._axis_transform(df[yc].to_numpy(), curr_yf_s) if yc in df.columns else None
                        if Y_plot is None: continue
                    elif xcol in df.columns:
                        X_plot = self._axis_transform(df[xcol].to_numpy(), curr_xf_s)
                        Y_plot = self._axis_transform(df[yc].to_numpy(), curr_yf_s)
                    else:
                        continue

                    # --- Apply axis break transformations ---
                    if has_x_breaks:
                        X_plot = self._transform_data(X_plot, x_breaks_orig)
                    if has_y_breaks:
                        Y_plot = self._transform_data(Y_plot, y_breaks_orig)

                    sk = (fk, yc);
                    st = self.styles.get(sk, {})
                    _gc, _gls = group_defaults.get(sk, (generated_colors[c_idx], '-'))
                    c = st.get('color', _gc)
                    w = st.get('width', 2.0 if "Scatter" not in ptype else 20.0)
                    ls = st.get('linestyle', _gls)
                    # Use per-series legend from styles, fallback to csv legend, then default
                    style_leg = st.get('legend', '').strip()
                    if (self.series_groups.get(sk) or '').strip():
                        # Series ASSIGNED to a group (Groups dialog): legend =
                        # 'group — member' — works in EVERY color mode. The group
                        # name is written ONCE; the member is the typed Member
                        # name, else the Styles legend entry, else the column /
                        # file per the Groups 'Legend text' mode. A Styles
                        # legend never removes the group prefix.
                        lbl = self._compose_group_label(sk, fk, yc, style_leg)
                    elif style_leg:
                        lbl = style_leg
                    elif c_idx < len(cust_legs) and cust_legs[c_idx]:
                        lbl = cust_legs[c_idx]
                    else:
                        lbl = f"{fk}: {yc}"

                    target_axes = [axes_list[ax_idx]]

                    # Track all line objects for this series (for visibility toggling)
                    series_lines = []
                    for ax_t in target_axes:
                        if "Scatter" in ptype:
                            ln = ax_t.scatter(X_plot, Y_plot, label=lbl, color=c, s=w, alpha=0.6)
                        else:
                            # Decimate huge traces for display (visual-identical
                            # stride; see _decimate) — Line plots only
                            X_disp, Y_disp = self._decimate(X_plot, Y_plot)
                            ln, = ax_t.plot(X_disp, Y_disp, label=lbl, color=c, linewidth=w, linestyle=ls)
                        series_lines.append(ln)
                        if ax_t == target_axes[0]:
                            lines.append(ln);
                            labels.append(lbl)
                            line_keys.append(sk)
                            if ptype == "Dual Y-Axis": ax_t.tick_params(axis='y', labelcolor=c)
                    # Store all lines for this series key (important for broken Y-axis)
                    self._series_line_groups[sk] = series_lines
                    c_idx += 1

            elif ptype == "Color Map":
                # ... (Existing Color Map Logic) ...
                if len(ycols) != 1 or not sel_ds: raise ValueError("Color Map: 1 Y column, at least 1 file.")
                zcol_name = self.z_combo.get()
                # Multiple files share ONE pair of axes: each file is gridded
                # separately and drawn on the same axes. NaN regions stay
                # transparent, so maps measured on the same axes sit together —
                # adjacent regions tile into one map, overlapping regions stack
                # (later files on top). One shared colorbar / Z scale.
                map_grids = []   # (zi, mesh, extent) per selected file
                raw_parts = []   # (X, Y, Z) per file for the raw profile cache
                z_parts = []     # finite Z per file -> shared color range
                zi_recomputed = False
                for fk, df in sel_ds:
                    X = self._axis_transform(df[xcol].to_numpy(), xf_s)
                    Y = self._axis_transform(df[ycols[0]].to_numpy(), yf_s)
                    Z = self._axis_transform(df[zcol_name].to_numpy(), zf_s)
                    X = np.asarray(X, dtype=float)
                    Y = np.asarray(Y, dtype=float)
                    Z = np.asarray(Z, dtype=float)
                    # A point with an empty X or Y cell has no position on the
                    # map: drop it (it made the map edges NaN and the whole map
                    # failed with "Axis limits cannot be NaN or Inf"). Empty Z
                    # cells are kept: they are just drawn as a gap.
                    fin_xy = np.isfinite(X) & np.isfinite(Y)
                    if not fin_xy.all():
                        X, Y, Z = X[fin_xy], Y[fin_xy], Z[fin_xy]
                    if X.size == 0:
                        continue
                    raw_parts.append((X, Y, Z))
                    zf_fin = Z[np.isfinite(Z)]
                    if zf_fin.size:
                        z_parts.append(zf_fin)
                    # --- Normalize X and Y to a unit square BEFORE interpolation ---
                    # griddata's cubic interpolator depends on the GEOMETRY of the
                    # (X, Y) point cloud. Normalizing to [0, 1] keeps the coloring
                    # invariant to any X/Y divide factor (see _cmap_compute_grid).
                    c_x0, c_x1 = float(X.min()), float(X.max())
                    c_y0, c_y1 = float(Y.min()), float(Y.max())
                    x_range = (c_x1 - c_x0) or 1.0
                    y_range = (c_y1 - c_y0) or 1.0
                    Xn = (X - c_x0) / x_range
                    Yn = (Y - c_y0) / y_range
                    # --- Interpolation with cache (recomputed only when the DATA
                    # changes; cosmetic updates reuse the cached grid) ---
                    cache_key = (fk, xcol, ycols[0], zcol_name, xf_s, yf_s, zf_s,
                                 self._cmap_interp_method.get(), self._cmap_grid_res.get())
                    if len(sel_ds) == 1:
                        # single file: original single-slot cache
                        if self._cmap_cache_key != cache_key:
                            zi, mesh = self._cmap_compute_grid(X, Y, Z, Xn, Yn)
                            self._cmap_cache_key = cache_key
                            self._cmap_cache_zi = zi
                            self._cmap_mesh = mesh
                            zi_recomputed = True
                        zi = self._cmap_cache_zi
                        mesh = self._cmap_mesh
                    else:
                        entry = self._cmap_multi_cache.get(fk)
                        if entry is None or entry[0] != cache_key:
                            zi, mesh = self._cmap_compute_grid(X, Y, Z, Xn, Yn)
                            self._cmap_multi_cache[fk] = (cache_key, zi, mesh)
                            zi_recomputed = True
                        else:
                            zi, mesh = entry[1], entry[2]
                    map_grids.append((zi, mesh, (c_x0, c_x1, c_y0, c_y1)))
                if not map_grids:
                    raise ValueError("Color Map: the selected file(s) have no rows with both an X and a Y value.")
                # --- Raw (uninterpolated) cache + KD-tree for line profiles ---
                # Concatenated across ALL selected files; keyed so cosmetic
                # updates reuse it.
                raw_key = (tuple(fk for fk, _ in sel_ds), xcol, ycols[0], zcol_name,
                           xf_s, yf_s, zf_s)
                if self._cmap_raw_key != raw_key:
                    cat_X, cat_Y, cat_Z = [], [], []
                    trees = []   # per-file: (tree, tol_f, tx, ty, px, py, Xf, Yf, Zf)
                    nn_min = None      # finest true point spacing across files
                    pitch_x_min = None  # finest robust X pitch across files
                    pitch_y_min = None  # finest robust Y pitch across files
                    for (X, Y, Z) in raw_parts:
                        fin = np.isfinite(X) & np.isfinite(Y) & np.isfinite(Z)
                        Xf, Yf, Zf = X[fin], Y[fin], Z[fin]
                        if Xf.size == 0:
                            continue
                        cat_X.append(Xf); cat_Y.append(Yf); cat_Z.append(Zf)
                        # Per-file tolerances: files with DIFFERENT resolutions
                        # must not share one tolerance (pooled median would be
                        # too tight for the coarser map -> NaN gaps in profiles).
                        try:
                            tx = float(np.median(np.diff(np.unique(Xf)))) / 2.0
                        except Exception:
                            tx = float('inf')
                        try:
                            ty = float(np.median(np.diff(np.unique(Yf)))) / 2.0
                        except Exception:
                            ty = float('inf')
                        tree_f = None
                        med_nn = None
                        try:
                            from scipy.spatial import cKDTree
                            tree_f = cKDTree(np.column_stack((Xf, Yf)))
                            # True point spacing from nearest-neighbor distances.
                            # Coordinate-diff medians COLLAPSE when the scan has
                            # jitter (every value unique) — NN distance does not.
                            if Xf.size >= 2:
                                nn_d, _ = tree_f.query(np.column_stack((Xf, Yf)), k=2)
                                med_nn = float(np.median(nn_d[:, 1]))
                        except Exception:
                            tree_f = None
                        # Robust per-axis pitch (jitter-proof, see _axis_pitch).
                        # When jitter ~ pitch the clusters MERGE and the estimate
                        # collapses — floor it with the NN spacing (true point
                        # spacing) in that case.
                        px = self._axis_pitch(Xf)
                        py = self._axis_pitch(Yf)
                        if med_nn is not None and np.isfinite(med_nn) and med_nn > 0:
                            if px is None or px < med_nn:
                                px = med_nn
                            if py is None or py < med_nn:
                                py = med_nn
                        # Tolerance = the generous of (grid-based, NN-based,
                        # pitch-based): grid keeps anisotropic sweep maps wide,
                        # NN rescues jittered scans, pitch covers a line crossing
                        # BETWEEN sweep rows (worst-case ~ half the row pitch).
                        tol_f = 2.0 * max(tx, ty)
                        if med_nn is not None and np.isfinite(med_nn):
                            tol_f = max(tol_f, 8.0 * med_nn)
                            nn_min = min(nn_min, med_nn) if nn_min is not None else med_nn
                        for p in (px, py):
                            if p is not None and np.isfinite(p):
                                tol_f = max(tol_f, 0.5 * p)
                        if px is not None and np.isfinite(px):
                            pitch_x_min = min(pitch_x_min, px) if pitch_x_min is not None else px
                        if py is not None and np.isfinite(py):
                            pitch_y_min = min(pitch_y_min, py) if pitch_y_min is not None else py
                        trees.append((tree_f, tol_f, tx, ty, px, py, Xf, Yf, Zf))
                    RX = np.concatenate(cat_X)
                    RY = np.concatenate(cat_Y)
                    RZ = np.concatenate(cat_Z)
                    self._cmap_raw_xyz = (RX, RY, RZ)
                    self._cmap_raw_kdtrees = trees
                    # Pooled tolerances (sampling-density floor + legacy fallbacks)
                    try:
                        self._cmap_raw_tol_x = (float(np.median(np.diff(np.unique(RX)))) / 2.0
                                                if RX.size > 1 else float('inf'))
                        self._cmap_raw_tol_y = (float(np.median(np.diff(np.unique(RY)))) / 2.0
                                                if RY.size > 1 else float('inf'))
                    except Exception:
                        pass
                    self._cmap_raw_tol = 2.0 * max(self._cmap_raw_tol_x, self._cmap_raw_tol_y)
                    self._cmap_kdtree = trees[0][0] if trees else None
                    self._cmap_raw_step = nn_min  # true data spacing (jitter-proof)
                    self._cmap_pitch = (pitch_x_min, pitch_y_min)  # per-axis robust pitch
                    self._cmap_raw_key = raw_key
                # Derive the color range from the ACTUAL Z data (finite values only,
                # pooled across ALL selected files) when the user has not set
                # Z Min/Max — keeps the coloring stable and independent of any
                # X/Y divide factor (see note above).
                if z_parts:
                    z_finite = np.concatenate(z_parts)
                    z_auto_min = float(np.min(z_finite))
                    z_auto_max = float(np.max(z_finite))
                else:
                    z_finite = np.array([])
                    z_auto_min = z_auto_max = None
                cmap_vmin = z_min_val if z_min_val is not None else z_auto_min
                cmap_vmax = z_max_val if z_max_val is not None else z_auto_max
                # Z log scale → use LogNorm for the colormap/colorbar. Ensure vmin > 0.
                norm = None
                if self.z_log.get():
                    from matplotlib.colors import LogNorm
                    if cmap_vmin is not None and cmap_vmin <= 0:
                        pos_finite = z_finite[z_finite > 0]
                        cmap_vmin = float(np.min(pos_finite)) if pos_finite.size > 0 else 1e-9
                        if cmap_vmax is not None and cmap_vmax <= cmap_vmin:
                            cmap_vmax = float(np.max(pos_finite)) if pos_finite.size > 0 else 1.0
                    if cmap_vmin is not None and cmap_vmax is not None and cmap_vmax > cmap_vmin > 0:
                        norm = LogNorm(vmin=cmap_vmin, vmax=cmap_vmax)
                # Display extent uses the real (scaled) X/Y so tick labels are correct.
                # NOTE: when a norm is supplied (LogNorm), vmin/vmax must be None —
                # matplotlib doesn't allow passing both vmin/vmax and a Normalize instance.
                im_vmin = None if norm is not None else cmap_vmin
                im_vmax = None if norm is not None else cmap_vmax
                # Display interpolation: Sharp = crisp pixels (can look pixelated
                # when zoomed), Bilinear/Bicubic = smooth upscale (recommended),
                # Auto = matplotlib default (nearest on upscale, antialiased on downscale).
                _disp_map = {"Sharp": "nearest", "Bilinear": "bilinear",
                             "Bicubic": "bicubic", "Auto": "auto"}
                im = None
                for zi, mesh, (c_x0, c_x1, c_y0, c_y1) in map_grids:
                    if mesh is not None:
                        # Non-uniform grid (sections with different step widths):
                        # pcolormesh places every cell at its real measured coordinates.
                        mesh_x, mesh_y = mesh
                        im = self.ax.pcolormesh(mesh_x, mesh_y, zi, shading='nearest',
                                                cmap=self.v_cmap_name.get(), vmin=im_vmin, vmax=im_vmax, norm=norm)
                    else:
                        im = self.ax.imshow(zi, extent=self._cmap_pixel_extent(zi, c_x0, c_x1, c_y0, c_y1),
                                            origin='lower', aspect='auto',
                                            cmap=self.v_cmap_name.get(), vmin=im_vmin, vmax=im_vmax, norm=norm,
                                            interpolation=_disp_map.get(self.cmap_display_interp.get(), "auto"))
                # Each imshow call RESETS the axes autoscale limits to its own
                # extent (last image would win) — apply the COMBINED extent
                # explicitly so every map is visible. User X/Y ranges, if set,
                # are applied later in the common formatting and override this.
                if len(map_grids) > 1:
                    _edges = [(self._cmap_pixel_extent(g[0], *g[2]) if g[1] is None else
                               (float(np.min(g[1][0])), float(np.max(g[1][0])),
                                float(np.min(g[1][1])), float(np.max(g[1][1]))))
                              for g in map_grids]
                    self.ax.set_xlim(min(e[0] for e in _edges), max(e[1] for e in _edges))
                    self.ax.set_ylim(min(e[2] for e in _edges), max(e[3] for e in _edges))
                # Track ylabel_text for custom positioning
                ylabel_text = self.ax.set_ylabel(self.v_ylabel.get() or ycols[0], fontsize=y_l_sz, labelpad=y_lab_pad, fontname=font,
                                   color=self.ylabel_color, rotation=ylabel_rot)
                # Colorbar placement: location + size (blank fields = defaults)
                _cb_loc_map = {"Right": "right", "Left": "left", "Top": "top", "Bottom": "bottom"}
                cbar_loc = _cb_loc_map.get(self.v_cbar_location.get(), "right")
                cbar_vert = cbar_loc in ("right", "left")
                # Horizontal colorbars (Top/Bottom) carry Z ticks/label on their X axis
                cbar_ax_char = 'y' if cbar_vert else 'x'
                cbar = self.fig.colorbar(im, ax=self.ax, location=cbar_loc,
                                         fraction=val(self.v_cbar_fraction, 0.15),
                                         pad=val(self.v_cbar_pad, 0.02),
                                         shrink=val(self.v_cbar_shrink, 1.0),
                                         aspect=val(self.v_cbar_aspect, 20))
                cbar_ax = cbar.ax.yaxis if cbar_vert else cbar.ax.xaxis
                # Set colorbar label and get the text object for custom positioning
                cbar.set_label(self.v_zlabel.get() or self.z_combo.get(), fontsize=z_l_sz, labelpad=z_lab_pad,
                               fontname=font, color=self.zlabel_color, rotation=zlabel_rot)
                # Get the actual label text object from the colorbar
                zlabel_text = cbar.ax.yaxis.label if cbar_vert else cbar.ax.xaxis.label
                # Tick locators for the colorbar.
                # Linear: MultipleLocator / AutoMinorLocator (Z Maj Step / Z Min Divs).
                # Log: LogLocator with user-controlled base (Z Maj Step, e.g. 2 or 10)
                # and minor subs (Z Min Divs = 1 -> decades only, else auto sub-ticks).
                if not self.z_log.get():
                    if z_maj: cbar_ax.set_major_locator(ticker.MultipleLocator(z_maj))
                    if z_min > 1: cbar_ax.set_minor_locator(ticker.AutoMinorLocator(z_min))
                    # Z notation (Scientific / Plain / Engineering) on linear colorbars
                    z_not = self.v_z_not.get()
                    try:
                        if z_not == "Scientific":
                            cbar.ax.ticklabel_format(axis=cbar_ax_char, style='sci', scilimits=(-2, 2), useMathText=True)
                        elif z_not == "Plain":
                            cbar.ax.ticklabel_format(axis=cbar_ax_char, style='plain', useOffset=False)
                        elif z_not == "Engineering":
                            cbar_ax.set_major_formatter(ticker.EngFormatter())
                    except Exception:
                        pass
                else:
                    try:
                        z_base = float(z_maj) if z_maj else 10.0
                    except (TypeError, ValueError):
                        z_base = 10.0
                    if z_base <= 1.0:
                        z_base = 10.0
                    z_subs = None if z_min == 1 else 'auto'
                    cbar_ax.set_major_locator(ticker.LogLocator(base=z_base))
                    cbar_ax.set_minor_locator(ticker.LogLocator(base=z_base, subs=z_subs))
                    # 'Plain' notation on log colorbars: plain numbers instead of 10^k
                    # (applies to minor ticks too — they default to 10^k style labels)
                    if self.v_z_not.get() == "Plain":
                        z_plain_fmt = ticker.FuncFormatter(lambda v, p: f'{v:g}')
                        cbar_ax.set_major_formatter(z_plain_fmt)
                        cbar_ax.set_minor_formatter(z_plain_fmt)
                cbar.ax.tick_params(labelsize=zt_sz, pad=z_pad_val, labelcolor=self.z_tick_color, color=self.z_tick_color)
                if not self.z_log.get() and z_min > 1:
                    min_z_dir = self.v_minor_tick_dir_z.get()
                    min_z_len = val(self.v_minor_tick_length, 2.0)
                    cbar.ax.tick_params(axis=cbar_ax_char, which='minor',
                        direction=min_z_dir if min_z_dir != "none" else "out",
                        length=0 if min_z_dir == "none" else min_z_len,
                        labelcolor=self.z_tick_color, color=self.z_tick_color)
                
                # --- Store data for line drawing feature ---
                # Single file: keep the interpolated grid (grid-based profiles work).
                # Multi file: no single grid — line tools fall back to raw
                # nearest-point sampling on the concatenated measured data.
                self._cmap_zi_data = map_grids[0][0].copy() if len(sel_ds) == 1 else None
                # node coordinates of that grid when it is unevenly spaced
                # (None = evenly spaced between the data min and max)
                self._cmap_zi_mesh = map_grids[0][1] if len(sel_ds) == 1 else None
                all_ext = [g[2] for g in map_grids]
                self._cmap_extent = (min(e[0] for e in all_ext), max(e[1] for e in all_ext),
                                     min(e[2] for e in all_ext), max(e[3] for e in all_ext))
                # Re-draw any previously drawn lines on the new color map.
                # Re-extract profiles ONLY when the interpolated grid was
                # recomputed (cosmetic updates keep the cached profiles).
                self._redraw_cmap_lines(reextract=zi_recomputed)

            elif ptype == "3D Line":
                # 3D waterfall of sweep traces: X = swept SMU column, the single
                # selected Y column = stepped SMU (depth of each sweep), Z column
                # = measured lock-in voltage. One 3D line per unique stepped value.
                if len(ycols) != 1 or not sel_ds:
                    raise ValueError("3D Line: select exactly 1 Y column (stepped values) and at least 1 file.")
                zcol_name = self.z_combo.get()
                if not zcol_name:
                    raise ValueError("3D Line: select a Z Axis (Color) column (measured voltage).")

                # Gather transformed finite (X, Y, Z) per file first (both sweep
                # families share it; Gradient colors span every line).
                file_data = []  # (file_key, X, Y, Z)
                for fk, df in sel_ds:
                    if xcol not in df.columns or ycols[0] not in df.columns or zcol_name not in df.columns:
                        continue
                    X = self._axis_transform(df[xcol].to_numpy(), xf_s)
                    Y = self._axis_transform(df[ycols[0]].to_numpy(), yf_s)
                    Z = self._axis_transform(df[zcol_name].to_numpy(), zf_s)
                    fin = np.isfinite(X) & np.isfinite(Y) & np.isfinite(Z)
                    file_data.append((fk, X[fin], Y[fin], Z[fin]))

                # Sweep direction:
                #   "Along X (per Y step)" — one 3D line per stepped Y value
                #   "Along Y (per X step)" — perpendicular: one line per X step
                #   "Both directions"      — both families (grid of lines)
                sweep_dir = self.v_3d_sweep_dir.get()
                if sweep_dir not in ("Along X (per Y step)", "Along Y (per X step)", "Both directions"):
                    sweep_dir = "Along X (per Y step)"
                show_x_sweeps = sweep_dir in ("Along X (per Y step)", "Both directions")
                show_y_sweeps = sweep_dir in ("Along Y (per X step)", "Both directions")

                # Family 1: sweep along X — one line per unique stepped Y value
                sweeps = []  # (file_key, y_value, xs, zs)
                if show_x_sweeps:
                    for fk, X, Y, Z in file_data:
                        # Group rows by stepped value — np.unique grouping is sufficient.
                        yv, y_inv = np.unique(Y, return_inverse=True)
                        for gi in range(len(yv)):
                            m = y_inv == gi
                            order = np.argsort(X[m])
                            sweeps.append((fk, float(yv[gi]), X[m][order], Z[m][order]))

                # Family 2: sweep along Y (perpendicular) — one line per unique X step
                cross_sweeps = []  # (file_key, x_value, ys, zs)
                if show_y_sweeps:
                    for fk, X, Y, Z in file_data:
                        xv, x_inv = np.unique(X, return_inverse=True)
                        for gi in range(len(xv)):
                            m = x_inv == gi
                            order = np.argsort(Y[m])
                            cross_sweeps.append((fk, float(xv[gi]), Y[m][order], Z[m][order]))

                total_3d = len(sweeps) + len(cross_sweeps)
                if total_3d == 0:
                    raise ValueError("3D Line: no finite data for the selected X/Y/Z columns.")

                # Colors: Gradient = selected colormap across ALL lines, Cycle = default
                # cycle, Group = group base hue with one shade per sweep (member)
                if self.v_color_mode.get() == "Group":
                    _grps3d = self._group_series_keys()
                    _entries3d = [((fk, ycols[0]), _grps3d.get((fk, ycols[0])))
                                  for fk, *_rest in sweeps] + \
                                 [((fk, ycols[0]), _grps3d.get((fk, ycols[0])))
                                  for fk, *_rest in cross_sweeps]
                    _cyc0 = plt.rcParams['axes.prop_cycle'].by_key()['color']
                    colors3d = [col for col, _ls in
                                self._group_member_defaults(_entries3d, fallback_color=_cyc0[0],
                                                            per_occurrence=True)]
                elif self.v_color_mode.get() == "Gradient" and total_3d > 1:
                    cmap3d = plt.get_cmap(self.v_cmap_name.get())
                    colors3d = [cmap3d(t) for t in np.linspace(0.0, 1.0, total_3d)]
                elif self.v_color_mode.get() == "Gradient":
                    colors3d = [plt.get_cmap(self.v_cmap_name.get())(0.5)]
                else:
                    cyc = plt.rcParams['axes.prop_cycle'].by_key()['color']
                    colors3d = [cyc[i % len(cyc)] for i in range(total_3d)]

                def _plot_3d_series(sk, c_idx, xs_p, ys_p, zs_p, lbl):
                    st = self.styles.get(sk, {})
                    c = st.get('color', colors3d[c_idx])
                    w = st.get('width', 2.0)
                    ls = st.get('linestyle', '-')
                    style_leg = st.get('legend', '').strip()
                    if (self.series_groups.get(sk) or '').strip():
                        # Assigned to a group: 'group — member' (member = typed
                        # Member name / short Styles legend if set, else the
                        # sweep label, e.g. 'Y=5') — any color mode.
                        lbl = self._compose_group_label(sk, sk[0], sk[1], style_leg,
                                                        member_fallback=lbl)
                    else:
                        lbl = style_leg if style_leg else lbl
                    ln3, = self.ax.plot(xs_p, ys_p, zs_p,
                                        color=c, linewidth=w, linestyle=ls, label=lbl)
                    lines.append(ln3)
                    labels.append(lbl)
                    line_keys.append(sk)
                    # All sweeps of one file share the series key (legend/context
                    # menu toggles hide the whole file's set of traces)
                    self._series_line_groups.setdefault(sk, []).append(ln3)

                si = 0
                for fk, yval, xs3, zs3 in sweeps:
                    _plot_3d_series((fk, ycols[0]), si, xs3,
                                    np.full_like(xs3, yval), zs3,
                                    f"{fk}: Y={yval:.6g}")
                    si += 1
                for fk, xval, ys3, zs3 in cross_sweeps:
                    _plot_3d_series((fk, ycols[0]), si,
                                    np.full_like(ys3, xval), ys3, zs3,
                                    f"{fk}: X={xval:.6g}")
                    si += 1

                # Y / Z labels (X label is set by the common formatting below)
                self.ax.set_ylabel(self.v_ylabel.get() or ycols[0], fontsize=y_l_sz,
                                   labelpad=y_lab_pad, fontname=font,
                                   color=self.ylabel_color, rotation=ylabel_rot)
                zlabel_text = self.ax.set_zlabel(self.v_zlabel.get() or zcol_name, fontsize=z_l_sz,
                                                 labelpad=z_lab_pad, fontname=font,
                                                 color=self.zlabel_color, rotation=zlabel_rot)
                # Tick label sizes / colors (3D axes: no side/tick-direction control)
                self.ax.tick_params(labelsize=yt_sz)
                self.ax.tick_params(axis='x', labelcolor=self.xtick_color, color=self.xtick_color)
                self.ax.tick_params(axis='y', labelcolor=self.ytick_color, color=self.ytick_color)
                self.ax.tick_params(axis='z', labelcolor=self.z_tick_color, color=self.z_tick_color)
                # Ranges
                if val(self.v_x_min) is not None: self.ax.set_xlim(left=val(self.v_x_min))
                if val(self.v_x_max) is not None: self.ax.set_xlim(right=val(self.v_x_max))
                if val(self.v_y_min) is not None: self.ax.set_ylim(bottom=val(self.v_y_min))
                if val(self.v_y_max) is not None: self.ax.set_ylim(top=val(self.v_y_max))
                if z_min_val is not None: self.ax.set_zlim(bottom=z_min_val)
                if z_max_val is not None: self.ax.set_zlim(top=z_max_val)
                # Apply the view angle from the Elev/Azim controls (drag-to-rotate
                # keeps them in sync, so they are the single source of truth)
                try:
                    elev0 = float(self.v_3d_elev.get())
                    azim0 = float(self.v_3d_azim.get())
                except (TypeError, ValueError):
                    elev0, azim0 = 22.0, -60.0
                self.ax.view_init(elev=max(-90.0, min(90.0, elev0)), azim=azim0)
                self._3d_view = (self.ax.elev, self.ax.azim)

            # --- COMMON FORMATTING ---
            def apply_format(ax_obj, char, mode):
                if mode == "Scientific":
                    ax_obj.ticklabel_format(axis=char, style='sci', scilimits=(-2, 2), useMathText=True)
                elif mode == "Plain":
                    ax_obj.ticklabel_format(axis=char, style='plain', useOffset=False)
                elif mode == "Engineering":
                    (ax_obj.xaxis if char == 'x' else ax_obj.yaxis).set_major_formatter(ticker.EngFormatter())

            # X2 / Y2 notation: None = leave matplotlib's automatic format
            def _x2_mode(default):
                m = self.v_x2_not.get()
                return default if m == "Default" else m

            def _y2_mode(default):
                m = self.v_y2_not.get()
                return default if m == "Default" else m

            def apply_log_locator(axis_obj, base_val, subs_divs):
                """Log-scale tick control.

                base_val comes from the axis 'Maj Step' field: interpreted as the
                logarithm base (e.g. 2 gives ticks 1, 2, 4, 8...). Blank/None = 10.
                subs_divs comes from 'Min Divs': 1 = decades only (no sub-ticks),
                anything else = automatic sub-ticks (2..9).
                """
                try:
                    base = float(base_val) if base_val else 10.0
                except (TypeError, ValueError):
                    base = 10.0
                if base <= 1.0:
                    base = 10.0
                subs = None if subs_divs == 1 else 'auto'
                axis_obj.set_major_locator(ticker.LogLocator(base=base))
                axis_obj.set_minor_locator(ticker.LogLocator(base=base, subs=subs))

            def apply_log_format(ax_obj, char, mode):
                """On log axes the default labels are scientific (10^k).
                'Plain' switches to plain numeric labels (e.g. 0.01, 100, 10000),
                for both major and minor ticks (minor default to 10^k style)."""
                if mode == "Plain":
                    fmt = ticker.FuncFormatter(lambda v, p: f'{v:g}')
                    axis_obj = ax_obj.xaxis if char == 'x' else ax_obj.yaxis
                    axis_obj.set_major_formatter(fmt)
                    axis_obj.set_minor_formatter(fmt)

            # Apply figure background color and alpha
            self.fig.patch.set_facecolor(self.fig_bg_color)
            try:
                fig_alpha = float(self.fig_bg_alpha.get())
                self.fig.patch.set_alpha(max(0.0, min(1.0, fig_alpha)))
            except:
                pass
            
            # Apply plot background color with alpha
            try:
                plot_alpha = float(self.plot_bg_alpha.get())
                plot_alpha = max(0.0, min(1.0, plot_alpha))
            except:
                plot_alpha = 1.0
            
            # --- LOG SCALES: set BEFORE the tick-formatting loop ---
            # (set_xscale/set_yscale reset locators+formatters to defaults, so the
            #  user-controlled LogLocator applied inside the loop must come after.)
            if self.x_log.get() and ptype not in ("Color Map", "3D Line"):
                self.ax.set_xscale('log')
            if self.y_log.get() and ptype not in ("Color Map", "3D Line"):
                for a in axes_list:
                    a.set_yscale('log')

            # Determine which axes are "top" axes (skip bottom-X formatting for them)
            is_top_x_axis = set()
            if ptype == "XXY (Dual X)" and len(axes_list) > 1:
                is_top_x_axis.add(id(axes_list[1]))
            elif ptype == "XYXY (Dual X+Y)" and len(axes_list) > 1:
                is_top_x_axis.add(id(axes_list[1]))

            for ax_curr in axes_list:
                # Apply background color with alpha
                ax_curr.set_facecolor(self.plot_bg_color)
                ax_curr.patch.set_alpha(plot_alpha)

                if is_3d:
                    # 3D axes: side/tick-direction/locator control from the 2D
                    # loop does not apply; labels & colors set in the 3D branch.
                    continue

                # Tick direction, length, and side visibility
                x_dir = self.v_tick_dir_x.get()
                y_dir = self.v_tick_dir_y.get()
                maj_len = val(self.v_major_tick_length, 4.0)
                min_len = val(self.v_minor_tick_length, 2.0)
                min_x_dir = self.v_minor_tick_dir_x.get()
                min_y_dir = self.v_minor_tick_dir_y.get()

                # --- X-axis formatting (skip for top axes in XXY/XYXY) ---
                is_top = id(ax_curr) in is_top_x_axis
                if is_top:
                    # Top axis: only top ticks, apply same formatting as bottom but on top side
                    if not self.x_log.get():
                        apply_format(ax_curr, 'x', _x2_mode(self.v_x_not.get()))
                        x2_maj_val = val(self.v_x2_maj)
                        if x2_maj_val: ax_curr.xaxis.set_major_locator(ticker.MultipleLocator(x2_maj_val))
                        x2_min_div = int(val(self.v_x2_min_div, 0))
                        if x2_min_div > 1: ax_curr.xaxis.set_minor_locator(ticker.AutoMinorLocator(x2_min_div))
                    else:
                        # Top-axis X log scale: LogLocator (X2 Maj Step = base, X2 Min Divs = 1 -> decades only)
                        apply_log_locator(ax_curr.xaxis, val(self.v_x2_maj), int(val(self.v_x2_min_div, 0)))
                        apply_log_format(ax_curr, 'x', _x2_mode(self.v_x_not.get()))
                    # X2 settings (direction / minor direction / pad / size)
                    x2_dir = self.v_tick_dir_x2.get() or x_dir
                    min_x2_dir = self.v_minor_tick_dir_x2.get() or min_x_dir
                    x2_pad_val = val(self.v_x2_tick_pad, x_pad_val)
                    x2t_sz = val(self.v_sec_x_tick_size, xt_sz)
                    x_tick_len = 0 if x2_dir == "none" else maj_len
                    ax_curr.tick_params(axis='x', direction=x2_dir if x2_dir != "none" else "out",
                        length=x_tick_len, labelsize=x2t_sz, pad=x2_pad_val, labelcolor=self.x2tick_color,
                        color=self.x2tick_color,
                        bottom=False, top=True, labeltop=True, labelbottom=False)
                    # Minor ticks on top
                    x2_min_div = int(val(self.v_x2_min_div, 0))
                    if x2_min_div > 1:
                        min_x_len = 0 if min_x2_dir == "none" else min_len
                        ax_curr.tick_params(axis='x', which='minor', direction=min_x2_dir if min_x2_dir != "none" else "out",
                            length=min_x_len, bottom=False, top=True)
                elif not self.x_log.get():
                    apply_format(ax_curr, 'x', self.v_x_not.get())
                    if x_maj: ax_curr.xaxis.set_major_locator(ticker.MultipleLocator(x_maj))
                    if x_min > 1: ax_curr.xaxis.set_minor_locator(ticker.AutoMinorLocator(x_min))
                    x_tick_len = 0 if x_dir == "none" else maj_len
                    ax_curr.tick_params(axis='x', direction=x_dir if x_dir != "none" else "out",
                        length=x_tick_len, labelsize=xt_sz, pad=x_pad_val, labelcolor=self.xtick_color,
                        color=self.xtick_color,
                        bottom=self.v_x_tick_bottom.get(), top=self.v_x_tick_top.get())
                    # Apply minor tick direction for X (also apply side visibility)
                    if x_min > 1:
                        min_x_len = 0 if min_x_dir == "none" else min_len
                        ax_curr.tick_params(axis='x', which='minor', direction=min_x_dir if min_x_dir != "none" else "out",
                            length=min_x_len,
                            bottom=self.v_x_tick_bottom.get(), top=self.v_x_tick_top.get())
                else:
                    # X log scale: LogLocator (Maj Step = log base, Min Divs = 1 -> decades only)
                    apply_log_locator(ax_curr.xaxis, x_maj, x_min)
                    apply_log_format(ax_curr, 'x', self.v_x_not.get())
                    x_tick_len = 0 if x_dir == "none" else maj_len
                    ax_curr.tick_params(axis='x', direction=x_dir if x_dir != "none" else "out",
                        length=x_tick_len, labelsize=xt_sz, pad=x_pad_val, labelcolor=self.xtick_color,
                        color=self.xtick_color,
                        bottom=self.v_x_tick_bottom.get(), top=self.v_x_tick_top.get())
                    min_x_len = 0 if min_x_dir == "none" else min_len
                    ax_curr.tick_params(axis='x', which='minor', direction=min_x_dir if min_x_dir != "none" else "out",
                        length=min_x_len,
                        bottom=self.v_x_tick_bottom.get(), top=self.v_x_tick_top.get())

                if (ptype == "XYXY (Dual X+Y)" and id(ax_curr) in is_top_x_axis) or \
                   (ptype == "Dual Y-Axis" and ax_curr == axes_list[1]):
                    # Right Y-axis for XYXY / Dual Y-Axis: ticks on right side only, apply formatting
                    y_dir_y2 = self.v_tick_dir_y2.get()
                    min_y_dir_y2 = self.v_minor_tick_dir_y2.get()
                    y2_maj_val = val(self.v_y2_maj)
                    y2_min_div = int(val(self.v_y2_min_div, 0))
                    y2_pad_val = val(self.v_y2_pad, 3.5)
                    if not self.y_log.get():
                        # Dual Y right axis: automatic unless a Y2 notation is chosen
                        _y2m = _y2_mode(None if ptype == "Dual Y-Axis" else self.v_y_not.get())
                        if _y2m:
                            apply_format(ax_curr, 'y', _y2m)
                        if y2_maj_val: ax_curr.yaxis.set_major_locator(ticker.MultipleLocator(y2_maj_val))
                        if y2_min_div > 1: ax_curr.yaxis.set_minor_locator(ticker.AutoMinorLocator(y2_min_div))
                    else:
                        # Right Y log scale: LogLocator (Y2 Maj Step = base, Y2 Min Divs = 1 -> decades only)
                        apply_log_locator(ax_curr.yaxis, y2_maj_val, y2_min_div)
                        apply_log_format(ax_curr, 'y', _y2_mode(self.v_y_not.get()))
                    y_tick_len = 0 if y_dir_y2 == "none" else maj_len
                    ax_curr.tick_params(axis='y', direction=y_dir_y2 if y_dir_y2 != "none" else "out",
                        length=y_tick_len, labelsize=y2t_sz, pad=y2_pad_val, labelcolor=self.y2tick_color,
                        color=self.y2tick_color,
                        left=False, right=True, labelright=True, labelleft=False)
                    if y2_min_div > 1:
                        min_y_len = 0 if min_y_dir_y2 == "none" else min_len
                        ax_curr.tick_params(axis='y', which='minor', direction=min_y_dir_y2 if min_y_dir_y2 != "none" else "out",
                            length=min_y_len, left=False, right=True)
                elif ptype != "Dual Y-Axis" or ax_curr == axes_list[0]:
                    y_tick_len = 0 if y_dir == "none" else maj_len
                    ax_curr.tick_params(axis='y', direction=y_dir if y_dir != "none" else "out",
                        length=y_tick_len, labelsize=yt_sz, pad=y_pad_val, labelcolor=self.ytick_color,
                        color=self.ytick_color,
                        left=self.v_y_tick_left.get(), right=self.v_y_tick_right.get())
                    # Apply minor tick direction for Y (also apply side visibility)
                    if y_min > 1:
                        min_y_len = 0 if min_y_dir == "none" else min_len
                        ax_curr.tick_params(axis='y', which='minor', direction=min_y_dir if min_y_dir != "none" else "out",
                            length=min_y_len,
                            left=self.v_y_tick_left.get(), right=self.v_y_tick_right.get())
                    if not self.y_log.get():
                        if ptype != "Color Map":
                            apply_format(ax_curr, 'y', self.v_y_not.get())
                        if y_maj: ax_curr.yaxis.set_major_locator(ticker.MultipleLocator(y_maj))
                        if y_min > 1: ax_curr.yaxis.set_minor_locator(ticker.AutoMinorLocator(y_min))
                    else:
                        # Y log scale: LogLocator (Y Maj Step = base, Y Min Divs = 1 -> decades only)
                        apply_log_locator(ax_curr.yaxis, y_maj, y_min)
                        apply_log_format(ax_curr, 'y', self.v_y_not.get())

            # --- APPLY DECIMAL PLACES PER AXIS ---
            # Parse decimal settings
            x_dec = val(self.v_x_dec, None, type_fn=int)
            y_dec = val(self.v_y_dec, None, type_fn=int)
            y2_dec = val(self.v_y2_dec, None, type_fn=int)
            x2_dec = val(self.v_x2_dec, None, type_fn=int)
            z_dec = val(self.v_z_dec, None, type_fn=int)
            
            for ax_curr in ([] if is_3d else axes_list):
                is_top = id(ax_curr) in is_top_x_axis
                # X axis decimals
                if is_top and x2_dec is not None and not has_x_breaks:
                    ax_curr.xaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{x2_dec}f'))
                elif not is_top and x_dec is not None and not has_x_breaks:
                    ax_curr.xaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{x_dec}f'))
                # Y axis decimals
                if ptype == "XYXY (Dual X+Y)" and is_top:
                    if y2_dec is not None and not has_y_breaks:
                        ax_curr.yaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{y2_dec}f'))
                elif ptype == "Dual Y-Axis" and ax_curr == axes_list[1]:
                    if y2_dec is not None and not has_y_breaks:
                        ax_curr.yaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{y2_dec}f'))
                elif ptype not in ["Dual Y-Axis", "XYXY (Dual X+Y)"] or ax_curr == axes_list[0]:
                    if y_dec is not None and not has_y_breaks:
                        ax_curr.yaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{y_dec}f'))

            # Z axis (colorbar) decimals (cbar_ax_char/cbar set in the Color Map branch)
            if ptype == "Color Map" and z_dec is not None:
                (cbar.ax.yaxis if cbar_vert else cbar.ax.xaxis).set_major_formatter(
                    ticker.FormatStrFormatter(f'%.{z_dec}f'))

            target_ax = self.ax
            # (log scales were already applied BEFORE the tick-formatting loop;
            #  calling set_xscale again here would reset the custom log locators)

            # Set xlabel with rotation (use mode-specific column name for XXY/XYXY)
            if ptype == "XXY (Dual X)":
                x_fallback = self.xxy_x1_col.get() or xcol
            elif ptype == "XYXY (Dual X+Y)":
                x_fallback = self.xyxy_x1_col.get() or xcol
            else:
                x_fallback = xcol
            xlabel_text = target_ax.set_xlabel(self.v_xlabel.get() or x_fallback, fontsize=x_l_sz, labelpad=x_lab_pad, fontname=font,
                                 color=self.xlabel_color, rotation=xlabel_rot)
            
            # Set title with rotation
            title_ax = self.ax
            title_text = title_ax.set_title(self.v_title.get(), fontsize=t_sz,
                                                                              fontweight='bold', fontname=font,
                                                                              color=self.title_color, rotation=title_rot)

            # --- Apply axis break formatters and indicators ---
            if has_y_breaks or has_x_breaks:
                for ax_curr in axes_list:
                    if has_y_breaks:
                        ax_curr.yaxis.set_major_formatter(ticker.FuncFormatter(
                            self._make_break_formatter(y_breaks_orig)))
                        # Transform Y axis limits
                        y_min_val = val(self.v_y_min)
                        y_max_val = val(self.v_y_max)
                        if y_min_val is not None:
                            ax_curr.set_ylim(bottom=self._transform_data(np.array([y_min_val]), y_breaks_orig)[0])
                        if y_max_val is not None:
                            ax_curr.set_ylim(top=self._transform_data(np.array([y_max_val]), y_breaks_orig)[0])
                    if has_x_breaks:
                        ax_curr.xaxis.set_major_formatter(ticker.FuncFormatter(
                            self._make_break_formatter(x_breaks_orig)))
                        # Transform X axis limits
                        x_min_val = val(self.v_x_min)
                        x_max_val = val(self.v_x_max)
                        if x_min_val is not None:
                            ax_curr.set_xlim(left=self._transform_data(np.array([x_min_val]), x_breaks_orig)[0])
                        if x_max_val is not None:
                            ax_curr.set_xlim(right=self._transform_data(np.array([x_max_val]), x_breaks_orig)[0])
                # Draw break indicators on the primary axis
                if has_y_breaks:
                    y_breaks_display = [(s, s) for s, e in y_breaks_orig]
                    self._draw_break_indicators(axes_list[0], y_breaks_display, axis='y')
                if has_x_breaks:
                    x_breaks_display = [(s, s) for s, e in x_breaks_orig]
                    self._draw_break_indicators(axes_list[0], x_breaks_display, axis='x')

            def _y_break_lim(v):
                # a typed Y limit in break-compressed coordinates (as the data)
                if has_y_breaks:
                    return float(self._transform_data(np.array([v]), y_breaks_orig)[0])
                return v

            if val(self.v_x_min) is not None and not has_x_breaks: target_ax.set_xlim(left=val(self.v_x_min))
            if val(self.v_x_max) is not None and not has_x_breaks: target_ax.set_xlim(right=val(self.v_x_max))

            if ptype == "Dual Y-Axis":
                y1_label = self.v_ylabel.get() or (ycols[0] if ycols else "Y1")
                ylabel_text = self.ax.set_ylabel(y1_label, fontsize=y_l_sz, labelpad=y_lab_pad, fontname=font,
                                   color=self.ylabel_color, rotation=ylabel_rot)
                if use_custom_pos:
                    ylabel_text.set_position(custom_ylabel_pos)
                    ylabel_text.set_transform(self.fig.transFigure)
                y2_label = self.v_y2label.get() or (ycols[1] if len(ycols) > 1 else "Y2")
                y2label_text = axes_list[1].set_ylabel(y2_label, fontsize=y2_l_sz, labelpad=y_lab_pad, fontname=font,
                                        color=self.y2label_color, rotation=y2label_rot)
                if use_custom_pos:
                    y2label_text.set_position(custom_y2label_pos)
                    y2label_text.set_transform(self.fig.transFigure)
                # With Y breaks the Y1 range was already applied (break-corrected)
                # above; the Y2 data is break-transformed too, so its range is.
                if val(self.v_y_min) is not None and not has_y_breaks: self.ax.set_ylim(bottom=val(self.v_y_min))
                if val(self.v_y_max) is not None and not has_y_breaks: self.ax.set_ylim(top=val(self.v_y_max))
                if val(self.v_y2_min) is not None: axes_list[1].set_ylim(bottom=_y_break_lim(val(self.v_y2_min)))
                if val(self.v_y2_max) is not None: axes_list[1].set_ylim(top=_y_break_lim(val(self.v_y2_max)))
            elif ptype == "XXY (Dual X)":
                ylabel_text = self.ax.set_ylabel(self.v_ylabel.get() or "Values", fontsize=y_l_sz, labelpad=y_lab_pad, fontname=font,
                                   color=self.ylabel_color, rotation=ylabel_rot)
                if use_custom_pos:
                    ylabel_text.set_position(custom_ylabel_pos)
                    ylabel_text.set_transform(self.fig.transFigure)
                # Set X2 (top axis) label
                x2_fallback = self.xxy_x2_col.get() if self.xxy_x2_col.get() else "X2"
                x2_label = self.v_x2label.get() or x2_fallback
                x2_lbl_rot = float(self.x2label_rotation.get() or 0) if use_custom_rot else 0
                axes_list[1].set_xlabel(x2_label, fontsize=x2_l_sz, fontname=font, color=self.x2label_color, rotation=x2_lbl_rot)
                # Apply custom X2 label position if enabled
                if use_custom_pos:
                    try:
                        axes_list[1].xaxis.set_label_coords(float(self.x2label_x.get()), float(self.x2label_y.get()))
                    except (ValueError, TypeError):
                        pass
                # Set X1 range
                if val(self.v_x_min) is not None and not has_x_breaks: self.ax.set_xlim(left=val(self.v_x_min))
                if val(self.v_x_max) is not None and not has_x_breaks: self.ax.set_xlim(right=val(self.v_x_max))
                # Set X2 range
                if val(self.v_x2_min) is not None: axes_list[1].set_xlim(left=val(self.v_x2_min))
                if val(self.v_x2_max) is not None: axes_list[1].set_xlim(right=val(self.v_x2_max))
                if val(self.v_y_min) is not None and not has_y_breaks: self.ax.set_ylim(bottom=val(self.v_y_min))
                if val(self.v_y_max) is not None and not has_y_breaks: self.ax.set_ylim(top=val(self.v_y_max))
            elif ptype == "XYXY (Dual X+Y)":
                y1_label = self.v_ylabel.get() or "Y1"
                ylabel_text = self.ax.set_ylabel(y1_label, fontsize=y_l_sz, labelpad=y_lab_pad, fontname=font,
                                   color=self.ylabel_color, rotation=ylabel_rot)
                if use_custom_pos:
                    ylabel_text.set_position(custom_ylabel_pos)
                    ylabel_text.set_transform(self.fig.transFigure)
                y2_label = self.v_y2label.get() or "Y2"
                # XYXY: ax2 = ax_right.twiny() shares the y-axis with ax_right
                # Must set ylabel on ax_right (the twinx owner of the right Y axis)
                # ax2's yaxis is shared and won't properly render the label
                y2label_text = ax_right.set_ylabel(y2_label, fontsize=y2_l_sz, labelpad=y_lab_pad, fontname=font,
                                        color=self.y2label_color, rotation=y2label_rot)
                if use_custom_pos:
                    y2label_text.set_position(custom_y2label_pos)
                    y2label_text.set_transform(self.fig.transFigure)
                # Set X2 (top axis) label
                x2_fallback_xyxy = self.xyxy_x2_col.get() if self.xyxy_x2_col.get() else "X2"
                x2_label = self.v_x2label.get() or x2_fallback_xyxy
                x2_lbl_rot = float(self.x2label_rotation.get() or 0) if use_custom_rot else 0
                axes_list[1].set_xlabel(x2_label, fontsize=x2_l_sz, fontname=font, color=self.x2label_color, rotation=x2_lbl_rot)
                # Apply custom X2 label position if enabled
                if use_custom_pos:
                    try:
                        axes_list[1].xaxis.set_label_coords(float(self.x2label_x.get()), float(self.x2label_y.get()))
                    except (ValueError, TypeError):
                        pass
                # Set X1 range
                if val(self.v_x_min) is not None and not has_x_breaks: self.ax.set_xlim(left=val(self.v_x_min))
                if val(self.v_x_max) is not None and not has_x_breaks: self.ax.set_xlim(right=val(self.v_x_max))
                # Set X2 range
                if val(self.v_x2_min) is not None: axes_list[1].set_xlim(left=val(self.v_x2_min))
                if val(self.v_x2_max) is not None: axes_list[1].set_xlim(right=val(self.v_x2_max))
                # With Y breaks the Y1 range was already applied (break-corrected)
                # above; the Y2 data is break-transformed too, so its range is.
                if val(self.v_y_min) is not None and not has_y_breaks: self.ax.set_ylim(bottom=val(self.v_y_min))
                if val(self.v_y_max) is not None and not has_y_breaks: self.ax.set_ylim(top=val(self.v_y_max))
                if val(self.v_y2_min) is not None: axes_list[1].set_ylim(bottom=_y_break_lim(val(self.v_y2_min)))
                if val(self.v_y2_max) is not None: axes_list[1].set_ylim(top=_y_break_lim(val(self.v_y2_max)))
            elif ptype == "3D Line":
                # Labels + ranges were already applied inside the 3D branch above
                pass
            elif ptype != "Color Map":
                ylabel_text = self.ax.set_ylabel(self.v_ylabel.get() or "Values", fontsize=y_l_sz, labelpad=y_lab_pad, fontname=font,
                                   color=self.ylabel_color, rotation=ylabel_rot)
                if use_custom_pos:
                    ylabel_text.set_position(custom_ylabel_pos)
                    ylabel_text.set_transform(self.fig.transFigure)
                if val(self.v_y_min) is not None and not has_y_breaks: self.ax.set_ylim(bottom=val(self.v_y_min))
                if val(self.v_y_max) is not None and not has_y_breaks: self.ax.set_ylim(top=val(self.v_y_max))
            elif ptype == "Color Map":
                if val(self.v_y_min) is not None: self.ax.set_ylim(bottom=val(self.v_y_min))
                if val(self.v_y_max) is not None: self.ax.set_ylim(top=val(self.v_y_max))

            # --- ALWAYS track series keys for context menu toggle (even without legend) ---
            series_keys_all = [(fk, yc) for (fk, yc, _) in series_to_plot]
            
            # Apply hidden_legend_items visibility (works with or without legend)
            for key in series_keys_all:
                if key in self.hidden_legend_items:
                    if key in self._series_line_groups:
                        for line_obj in self._series_line_groups[key]:
                            line_obj.set_visible(False)
            
            # Store all series keys for context menu toggle
            self._all_series_keys = series_keys_all
            
            if self.show_legend.get() and ptype != "Color Map":
                # Apply legend order if set
                if self.legend_order and len(line_keys) == len(lines):
                    # Items in legend_order first (in that order), then the
                    # rest in plotting order. Keys come from line_keys, which
                    # was recorded as each line was drawn, so a skipped series
                    # (e.g. a file without the X column) can't shift the
                    # entries onto the wrong series.
                    _pos = {k: i for i, k in enumerate(self.legend_order)}
                    _idx = sorted(range(len(lines)),
                                  key=lambda i: (_pos.get(line_keys[i], len(_pos)), i))
                    lines = [lines[i] for i in _idx]
                    labels = [labels[i] for i in _idx]
                    line_keys = [line_keys[i] for i in _idx]
                
                # Filter lines/labels based on show_in_legend setting AND hidden_legend_items
                series_keys_for_legend = [(fk, yc) for (fk, yc, _) in series_to_plot]
                # 'Group only' legend mode: ONE entry per group (first line of
                # the group) instead of a duplicate entry per member.
                _group_only_dedupe = (self.v_group_legend_mode.get() == "Group only" and
                                      any((self.series_groups.get(k) or '').strip()
                                          for k in series_keys_for_legend))
                _seen_leg_labels = set()
                filtered_lines = []
                filtered_labels = []
                filtered_keys = []  # Track which keys are still visible
                for i, (ln, lbl) in enumerate(zip(lines, labels)):
                    if i < len(line_keys):
                        key = line_keys[i]
                        st = self.styles.get(key, {})
                        # Default to TRUE if show_in_legend is not set
                        # Also check if item is in hidden_legend_items
                        if key in self.hidden_legend_items:
                            # Hide ALL lines for this series (toggled via legend click / context menu)
                            if key in self._series_line_groups:
                                for line_obj in self._series_line_groups[key]:
                                    line_obj.set_visible(False)
                            else:
                                ln.set_visible(False)
                            # 'Group only' mode: keep ONE legend entry per group even
                            # when the whole group is hidden, so the entry stays
                            # clickable to re-show the group.
                            if (_group_only_dedupe and lbl not in _seen_leg_labels
                                    and st.get('show_in_legend', True)):
                                _seen_leg_labels.add(lbl)
                                filtered_lines.append(ln)
                                filtered_labels.append(lbl)
                                filtered_keys.append(key)
                        elif st.get('show_in_legend', True):
                            # Show in legend — include in legend entries
                            # (unless 'Group only' already showed this label)
                            if _group_only_dedupe and lbl in _seen_leg_labels:
                                pass
                            else:
                                if _group_only_dedupe:
                                    _seen_leg_labels.add(lbl)
                                filtered_lines.append(ln)
                                filtered_labels.append(lbl)
                                filtered_keys.append(key)
                        else:
                            # show_in_legend=False — keep line visible but exclude from legend
                            pass
                    else:
                        # Keep items we can't map (shouldn't happen, but safety)
                        filtered_lines.append(ln)
                        filtered_labels.append(lbl)
                
                lines, labels = filtered_lines, filtered_labels
                
                # Store the keys for legend toggle functionality
                self.current_legend_keys = filtered_keys
                
                # If no visible lines, skip legend creation but still render the plot
                if not lines:
                    self.current_lines = []
                    self.current_legend_keys = []
                
                if lines:
                    # Get legend settings
                    ncol = int(self.legend_columns.get())
                    position = self.legend_position.get()
                    
                    # Map position string to matplotlib loc and bbox_to_anchor
                    loc_map = {
                        "Best": "best",
                        "Upper Right": "upper right",
                        "Upper Left": "upper left",
                        "Lower Right": "lower right",
                        "Lower Left": "lower left",
                        "Center Left": "center left",
                        "Center Right": "center right",
                        "Lower Center": "lower center",
                        "Upper Center": "upper center",
                        "Center": "center",
                        "Outside Right": "center left",
                        "Outside Bottom": "upper center"
                    }
                    
                    loc = loc_map.get(position, "best")
                    bbox_to_anchor = None
                    
                    if position == "Outside Right":
                        bbox_to_anchor = (1.02, 0.5)
                    elif position == "Outside Bottom":
                        bbox_to_anchor = (0.5, -0.15)
                    
                    # Store lines for legend toggle functionality
                    self.current_lines = lines
                    
                    # Create legend
                    legend_ax = self.ax
                    legend = legend_ax.legend(lines, labels, loc=loc, ncol=ncol,
                                              bbox_to_anchor=bbox_to_anchor,
                                              prop={'size': leg_sz, 'family': font})

                    # Line -> legend text mapping for hover highlighting
                    # (hovering a data line bolds its legend entry)
                    self._legend_text_by_line = dict(zip(lines, legend.get_texts()))
                    
                    # Apply legend fill color and transparency
                    legend.get_frame().set_facecolor(self.legend_fill_color)
                    legend.get_frame().set_edgecolor(self.legend_frame_color)
                    try:
                        leg_alpha = float(self.legend_fill_alpha.get())
                        legend.get_frame().set_alpha(max(0.0, min(1.0, leg_alpha)))
                    except:
                        pass
                    
                    # Make legend draggable if enabled
                    if self.legend_draggable.get():
                        legend.set_draggable(True)
                    
                    # Connect pick event for legend toggle (click on legend to hide/show lines)
                    self.canvas.mpl_connect('pick_event', self.on_legend_pick)
                    legend.set_picker(10)  # Set pick radius for legend

            # --- GRID SETTINGS (Origin Pro-like: major/minor grid control) ---
            grid_alpha = val(self.v_grid_alpha, 0.3)
            grid_ls = self.v_grid_linestyle.get()
            grid_lw = val(self.v_grid_linewidth, 0.5)
            for a in axes_list:
                if self.show_major_grid.get():
                    a.grid(True, which='major', alpha=grid_alpha, linestyle=grid_ls, linewidth=grid_lw)
                else:
                    a.grid(False, which='major')
                if self.show_minor_grid.get():
                    a.grid(True, which='minor', alpha=grid_alpha * 0.7, linestyle=grid_ls, linewidth=grid_lw * 0.7)
                else:
                    a.grid(False, which='minor')

            # --- SECONDARY TOP X-AXIS --- (not supported on 3D axes)
            if (self.enable_secondary_x.get() and not is_3d
                    and ptype not in ("XXY (Dual X)", "XYXY (Dual X+Y)")):
                try:
                    fwd_formula = self.v_sec_x_forward.get().strip()
                    
                    if fwd_formula:
                        # Auto-derive inverse if not manually set
                        inv_formula = self.v_sec_x_inverse.get().strip()
                        if not inv_formula or inv_formula == fwd_formula:
                            auto_inv = self._auto_derive_inverse(fwd_formula)
                            if auto_inv:
                                inv_formula = auto_inv
                        
                        if inv_formula:
                            # Create safe lambda functions from the formulas
                            # Support numpy operations via 'np' in the namespace
                            safe_dict = {"np": np, "__builtins__": {}}
                            fwd_func = eval(f"lambda x: {fwd_formula}", safe_dict)
                            inv_func = eval(f"lambda x: {inv_formula}", safe_dict)
                            
                            # Create the secondary axis
                            sec_x_ax = target_ax.secondary_xaxis('top', functions=(fwd_func, inv_func))
                            
                            # Apply label (custom position/rotation work for ANY plot
                            # type). NOTE: set_label_coords is useless on a
                            # secondary_xaxis — its coordinate bbox is the flat top
                            # spine (height ~0), so Y moves do nothing. Use a
                            # figure-level text instead, like the title/X/Y labels.
                            sec_label = self.v_x2label.get().strip()
                            if sec_label:
                                sec_x_lbl_rot = val(self.x2label_rotation, 0) if use_custom_rot else 0
                                sec_x_lbl = sec_x_ax.set_xlabel(sec_label, fontsize=x2_l_sz, fontname=font,
                                                                color=self.x2label_color, rotation=sec_x_lbl_rot)
                                if use_custom_pos:
                                    sec_x_lbl.set_visible(False)
                                    self.fig.text(custom_x2label_pos[0], custom_x2label_pos[1], sec_label,
                                                  fontsize=x2_l_sz, fontname=font,
                                                  color=self.x2label_color,
                                                  ha='center', va='top', rotation=sec_x_lbl_rot)
                            
                            # Apply tick settings
                            sec_xt_sz = val(self.v_sec_x_tick_size, xt_sz)
                            sec_x_ax.tick_params(axis='x', labelsize=sec_xt_sz, labelcolor=self.x2tick_color, color=self.x2tick_color,
                                                 pad=val(self.v_x2_tick_pad, 3.5))
                            
                            # Apply major tick step if specified
                            sec_x_maj_val = val(self.v_x2_maj)
                            if sec_x_maj_val:
                                sec_x_ax.xaxis.set_major_locator(ticker.MultipleLocator(sec_x_maj_val))
                            
                            # Apply minor tick divisions if specified
                            sec_x_min_div = int(val(self.v_x2_min_div, 0))
                            if sec_x_min_div > 1:
                                sec_x_ax.xaxis.set_minor_locator(ticker.AutoMinorLocator(sec_x_min_div))

                            # X2 notation (Default = automatic, as before)
                            _sxm = _x2_mode(None)
                            if _sxm:
                                try:
                                    if sec_x_ax.get_xscale() == 'log':
                                        apply_log_format(sec_x_ax, 'x', _sxm)
                                    else:
                                        apply_format(sec_x_ax, 'x', _sxm)
                                except Exception:
                                    pass
                            
                            # X2 decimals
                            _x2d = val(self.v_x2_dec, None, type_fn=int)
                            if _x2d is not None and sec_x_ax.get_xscale() != 'log':
                                sec_x_ax.xaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{_x2d}f'))

                            # Apply the X2 tick direction
                            x_dir = self.v_tick_dir_x2.get() or self.v_tick_dir_x.get()
                            maj_len = val(self.v_major_tick_length, 4.0)
                            min_len = val(self.v_minor_tick_length, 2.0)
                            x_tick_len = 0 if x_dir == "none" else maj_len
                            sec_x_ax.tick_params(axis='x', direction=x_dir if x_dir != "none" else "out",
                                                length=x_tick_len)
                            # Apply minor tick direction for secondary X
                            if sec_x_min_div > 1:
                                min_x_dir = self.v_minor_tick_dir_x2.get() or self.v_minor_tick_dir_x.get()
                                min_x_len = 0 if min_x_dir == "none" else min_len
                                sec_x_ax.tick_params(axis='x', which='minor', 
                                    direction=min_x_dir if min_x_dir != "none" else "out",
                                    length=min_x_len)
                except Exception as sec_e:
                    print(f"Secondary X-Axis error: {sec_e}")

            # --- SECONDARY RIGHT Y-AXIS --- (not supported on 3D axes)
            if (self.enable_secondary_y.get() and not is_3d
                    and ptype not in ("Dual Y-Axis", "XYXY (Dual X+Y)")):
                try:
                    fwd_y_formula = self.v_sec_y_forward.get().strip()

                    if fwd_y_formula:
                        # Auto-derive inverse if not manually set
                        # (same pattern table as the X version, with 'y' as variable)
                        inv_y_formula = self.v_sec_y_inverse.get().strip()
                        if not inv_y_formula or inv_y_formula == fwd_y_formula:
                            auto_inv_y = self._auto_derive_inverse(fwd_y_formula.replace('y', 'x'))
                            if auto_inv_y:
                                inv_y_formula = auto_inv_y.replace('x', 'y')

                        if inv_y_formula:
                            # Create safe lambda functions from the formulas
                            # Support numpy operations via 'np' in the namespace
                            safe_dict_y = {"np": np, "__builtins__": {}}
                            fwd_y_func = eval(f"lambda y: {fwd_y_formula}", safe_dict_y)
                            inv_y_func = eval(f"lambda y: {inv_y_formula}", safe_dict_y)

                            # Create the secondary right Y-axis
                            sec_y_ax = target_ax.secondary_yaxis('right', functions=(fwd_y_func, inv_y_func))

                            # Apply label (custom position/rotation work for ANY plot
                            # type). Same as secondary X: use figure-level text for
                            # custom positions (secondary_yaxis label coords are
                            # relative to its flat right-spine bbox).
                            sec_y_label = self.v_y2label.get().strip()
                            if sec_y_label:
                                sec_y_lbl_rot = val(self.y2label_rotation, 90) if use_custom_rot else 90
                                sec_y_lbl = sec_y_ax.set_ylabel(sec_y_label, fontsize=y2_l_sz, fontname=font,
                                                                color=self.y2label_color, rotation=sec_y_lbl_rot)
                                if use_custom_pos:
                                    sec_y_lbl.set_visible(False)
                                    self.fig.text(custom_y2label_pos[0], custom_y2label_pos[1], sec_y_label,
                                                  fontsize=y2_l_sz, fontname=font,
                                                  color=self.y2label_color,
                                                  ha='right', va='center', rotation=sec_y_lbl_rot)

                            # Apply tick settings
                            sec_yt_sz = y2t_sz
                            sec_y_ax.tick_params(axis='y', labelsize=sec_yt_sz, labelcolor=self.y2tick_color, color=self.y2tick_color,
                                                 pad=val(self.v_y2_pad, 3.5))

                            # Apply major tick step if specified
                            sec_y_maj_val = val(self.v_y2_maj)
                            if sec_y_maj_val:
                                sec_y_ax.yaxis.set_major_locator(ticker.MultipleLocator(sec_y_maj_val))

                            # Apply minor tick divisions if specified
                            sec_y_min_div = int(val(self.v_y2_min_div, 0))
                            if sec_y_min_div > 1:
                                sec_y_ax.yaxis.set_minor_locator(ticker.AutoMinorLocator(sec_y_min_div))

                            # Y2 notation (Default = automatic, as before)
                            _sym = _y2_mode(None)
                            if _sym:
                                try:
                                    if sec_y_ax.get_yscale() == 'log':
                                        apply_log_format(sec_y_ax, 'y', _sym)
                                    else:
                                        apply_format(sec_y_ax, 'y', _sym)
                                except Exception:
                                    pass

                            # Y2 decimals
                            _y2d = val(self.v_y2_dec, None, type_fn=int)
                            if _y2d is not None and sec_y_ax.get_yscale() != 'log':
                                sec_y_ax.yaxis.set_major_formatter(ticker.FormatStrFormatter(f'%.{_y2d}f'))

                            # Apply tick direction to match right ticks
                            y_dir_y2 = self.v_tick_dir_y2.get()
                            maj_len_y2 = val(self.v_major_tick_length, 4.0)
                            min_len_y2 = val(self.v_minor_tick_length, 2.0)
                            y_tick_len = 0 if y_dir_y2 == "none" else maj_len_y2
                            sec_y_ax.tick_params(axis='y', direction=y_dir_y2 if y_dir_y2 != "none" else "out",
                                                 length=y_tick_len)
                            # Apply minor tick direction for secondary Y
                            if sec_y_min_div > 1:
                                min_y_dir_y2 = self.v_minor_tick_dir_y2.get()
                                min_y_len = 0 if min_y_dir_y2 == "none" else min_len_y2
                                sec_y_ax.tick_params(axis='y', which='minor',
                                    direction=min_y_dir_y2 if min_y_dir_y2 != "none" else "out",
                                    length=min_y_len)
                except Exception as sec_y_e:
                    print(f"Secondary Y-Axis error: {sec_y_e}")

            self.fig.tight_layout(pad=3.0)
            
            # For XYXY and Dual Y-Axis, ensure room for right-side labels
            # Must come AFTER tight_layout since tight_layout overrides subplots_adjust
            if ptype in ["XYXY (Dual X+Y)", "Dual Y-Axis"]:
                self.fig.subplots_adjust(right=0.82)
            
            # Restore saved subplot margins (preserves user toolbar adjustments across Update Plot)
            # Only restore if the plot has been initialized at least once (first call uses default layout)
            if self._plot_initialized and saved_margins is not None and not is_3d:
                try:
                    self.fig.subplots_adjust(
                        left=saved_margins['left'],
                        right=saved_margins['right'],
                        top=saved_margins['top'],
                        bottom=saved_margins['bottom']
                    )
                except Exception:
                    pass
            
            # Mark plot as initialized so future updates preserve user margin adjustments
            self._plot_initialized = True
            
            # Apply custom label positions AFTER tight_layout
            if use_custom_pos:
                # Title - use fig.text for reliable figure coordinates
                if title_text is not None:
                    # Remove the axis-level title and create a figure-level text
                    title_text.set_visible(False)
                    self.fig.text(custom_title_pos[0], custom_title_pos[1], 
                                  self.v_title.get(), fontsize=t_sz,
                                  fontweight='bold', fontname=font,
                                  color=self.title_color, ha='center', va='top', rotation=title_rot)
                # X label
                if xlabel_text is not None:
                    xlabel_text.set_visible(False)
                    self.fig.text(custom_xlabel_pos[0], custom_xlabel_pos[1],
                                  self.v_xlabel.get() or xcol, fontsize=x_l_sz,
                                  fontname=font, color=self.xlabel_color, ha='center', va='bottom', rotation=xlabel_rot)
                # Y label
                if ylabel_text is not None:
                    ylabel_text.set_visible(False)
                    self.fig.text(custom_ylabel_pos[0], custom_ylabel_pos[1],
                                  self.v_ylabel.get() or "Values", fontsize=y_l_sz,
                                  fontname=font, color=self.ylabel_color, ha='left', va='center', rotation=ylabel_rot)
                # Y2 label (for Dual Y-Axis)
                if y2label_text is not None:
                    y2label_text.set_visible(False)
                    self.fig.text(custom_y2label_pos[0], custom_y2label_pos[1],
                                  self.v_y2label.get() or (ycols[1] if len(ycols) > 1 else "Y2"),
                                  fontsize=y2_l_sz, fontname=font, color=self.y2label_color, ha='right', va='center', rotation=y2label_rot)
                # Z label (for Color Map)
                if zlabel_text is not None:
                    zlabel_text.set_visible(False)
                    self.fig.text(custom_zlabel_pos[0], custom_zlabel_pos[1],
                                  self.v_zlabel.get() or self.z_combo.get(), fontsize=z_l_sz,
                                  fontname=font, color=self.zlabel_color, ha='left', va='center', rotation=zlabel_rot)

            # --- SESSION BADGE: which session file the data came from ---
            # small gray caption, bottom-right of the figure (fig was cleared
            # at the top of update_plot, so it never duplicates)
            if getattr(self, "session_name", None):
                self.fig.text(0.995, 0.004, f"session: {self.session_name}",
                              ha="right", va="bottom", fontsize=8, color="gray",
                              fontname=font, style="italic")

            # --- RESTORE USER ZOOM (toolbar pan/zoom survives Update Plot) ---
            # The saved zoom outranks X/Y range fields that were set BEFORE
            # the zoom (most recent intent wins); editing a field afterwards
            # already cleared the saved view in the capture step, so the
            # fields apply instead. Skipped for 3D (persists via _3d_view).
            # home_views = the PRE-restore view (autoscale / typed ranges) —
            # used below to re-seed the toolbar's Home button.
            home_views = None
            if restore_view is not None and not is_3d and len(axes_list) == len(restore_view):
                try:
                    home_views = [a._get_view() for a in axes_list]
                except Exception:
                    home_views = None
                for a_new, (xlim, ylim, xs, ys) in zip(axes_list, restore_view):
                    try:
                        # Only restore when the scale type matches (a log
                        # flip since the snapshot invalidates old limits).
                        if a_new.get_xscale() == xs:
                            a_new.set_xlim(xlim)
                        if a_new.get_yscale() == ys:
                            a_new.set_ylim(ylim)
                    except Exception:
                        pass

            # Record the fresh view state (baseline for the NEXT update's
            # zoom/pan detection; _view_saved itself stays sticky).
            self._view_axes = list(axes_list)
            self._view_end = [(a.get_xlim(), a.get_ylim(), a.get_xscale(), a.get_yscale())
                              for a in axes_list]
            self._view_ptype = ptype
            self._view_fields = self._view_range_fields()
            self._view_data = self._view_data_signature()

            # --- RE-SEED THE TOOLBAR NAV STACK (Home / Back buttons) ---
            # fig.clear() orphans the previous axes; the toolbar's nav stack
            # holds axes as WEAK references, so after every rebuild its
            # entries die and Home/Back stop reacting (mpl >= 3.6 behavior).
            # Rebuild the stack: entry 0 = the pre-zoom view (what Home
            # returns to), entry 1 = the current (possibly zoomed) view.
            try:
                from weakref import WeakKeyDictionary
                tb = getattr(self, 'toolbar', None)
                stack = getattr(tb, '_nav_stack', None) if tb is not None else None
                if stack is not None and axes_list and not is_3d:
                    if home_views is None or len(home_views) != len(axes_list):
                        home_views = [a._get_view() for a in axes_list]
                    home_entry = WeakKeyDictionary()
                    cur_entry = WeakKeyDictionary()
                    for a, hv in zip(axes_list, home_views):
                        pos = (a.get_position(True).frozen(), a.get_position().frozen())
                        home_entry[a] = (hv, pos)
                        cur_entry[a] = (a._get_view(), pos)
                    stack.clear()
                    stack.push(home_entry)
                    stack.push(cur_entry)
                    tb.set_history_buttons()
            except Exception:
                pass

            self.canvas.draw_idle()

        except Exception as e:
            print(f"Error plotting: {e}")
            messagebox.showerror("Plot Error", str(e))

    def _on_z_col_change(self, event=None):
        """Z Axis column changed (Color Map / 3D): swap in that column's
        remembered colorbar label and Z color range, then replot.

        The OLD column's current label / Z Min / Z Max are stored first, so
        switching back and forth never loses a setting. A fresh column gets
        blanks (label falls back to the column name, Z range = auto).
        """
        new = self.z_combo.get()
        old = self._z_col_current
        if old and old != new:
            self.z_prefs[old] = {"zlabel": self.v_zlabel.get(),
                                 "z_min": self.v_z_min.get(),
                                 "z_max": self.v_z_max.get()}
        if new != old:
            p = self.z_prefs.get(new)
            self.v_zlabel.set(p.get("zlabel", "") if p else "")
            self.v_z_min.set(p.get("z_min", "") if p else "")
            self.v_z_max.set(p.get("z_max", "") if p else "")
            self._z_col_current = new
        self.update_plot()

    def _on_x_col_change(self, event=None):
        """X Axis column changed: swap in that column's remembered axis label
        and X range, then replot (same memory as the Z axis feature)."""
        new = self.x_combo.get()
        old = self._x_col_current
        if old and old != new:
            self.x_prefs[old] = {"xlabel": self.v_xlabel.get(),
                                 "x_min": self.v_x_min.get(),
                                 "x_max": self.v_x_max.get()}
        if new != old:
            p = self.x_prefs.get(new)
            self.v_xlabel.set(p.get("xlabel", "") if p else "")
            self.v_x_min.set(p.get("x_min", "") if p else "")
            self.v_x_max.set(p.get("x_max", "") if p else "")
            self._x_col_current = new
        self.update_plot()

    def _swap_y_column_prefs(self, new):
        """Swap in the Y column's remembered axis label and Y range.

        Called from update_plot when the FIRST selected Y column changes
        (Line / Scatter / Color Map modes): the previous column's label /
        Y Min / Y Max are stored, the new column's remembered values (or
        blanks = column-name label + auto range) are loaded.
        """
        old = self._y_col_current
        if old:
            self.y_prefs[old] = {"ylabel": self.v_ylabel.get(),
                                 "y_min": self.v_y_min.get(),
                                 "y_max": self.v_y_max.get()}
        p = self.y_prefs.get(new)
        self.v_ylabel.set(p.get("ylabel", "") if p else "")
        self.v_y_min.set(p.get("y_min", "") if p else "")
        self.v_y_max.set(p.get("y_max", "") if p else "")
        self._y_col_current = new

    def _combo_arrow_step(self, event):
        """Down/Up on a readonly combobox: step to adjacent value and commit
        immediately (fires <<ComboboxSelected>>) without opening the popdown.
        """
        w = event.widget
        vals = list(w['values'])
        if not vals:
            return 'break'
        idx = w.current()
        idx = 0 if idx < 0 else min(max(idx + (1 if event.keysym == 'Down' else -1), 0), len(vals) - 1)
        w.set(vals[idx])
        w.event_generate('<<ComboboxSelected>>')
        return 'break'  # suppress Tk's default open-the-list navigation

    def _ylist_arrow_step(self, event):
        """Down/Up on the Y-axis multi-select listbox: replace the selection
        with the adjacent column and replot. Mouse clicks still multi-select.
        """
        lb = self.y_listbox
        size = lb.size()
        if not size:
            return 'break'
        delta = 1 if event.keysym == 'Down' else -1
        try:
            cur = lb.index('active')
        except Exception:
            cur = 0
        if cur < 0:
            cur = 0
        idx = min(max(cur + delta, 0), size - 1)
        lb.selection_clear(0, tk.END)
        lb.selection_set(idx)
        lb.activate(idx)
        lb.see(idx)
        self.update_plot()
        return 'break'

    def _setup_autocomplete_combobox(self, combobox, all_values, parent_window):
        """Setup autocomplete functionality for a combobox.
        
        When typing in the combobox, it filters the list to show only matching fonts.
        - Type letters to filter the list
        - Press Down arrow to open dropdown with filtered results
        - Press Enter or Tab to accept the selection
        """
        # Store all values for filtering
        combobox._all_values = all_values
        
        def on_keyrelease(event):
            """Handle key release to filter combobox values."""
            typed = combobox.get().lower()
            
            # Filter values that start with or contain the typed text
            if typed:
                # First prioritize fonts that start with the typed text
                starts_with = [v for v in all_values if v.lower().startswith(typed)]
                contains = [v for v in all_values if typed in v.lower() and v not in starts_with]
                filtered = starts_with + contains
            else:
                filtered = all_values
            
            # Update combobox values
            combobox['values'] = filtered
            
            # If we have a match and user typed something, show the dropdown
            if filtered and typed:
                # Find the best match and set it
                if filtered:
                    combobox.event_generate('<Down>')
        
        def on_enter(event):
            """Handle Enter key to accept selection."""
            # If there's a filtered list and the current text matches a font, select it
            current = combobox.get()
            if current in all_values:
                combobox.set(current)
            elif combobox['values']:
                # Select the first match
                combobox.set(combobox['values'][0])
            return "break"  # Prevent default behavior
        
        def on_focus_out(event):
            """Handle focus out - reset to full list if valid selection."""
            current = combobox.get()
            if current in all_values:
                # Valid selection, keep it
                pass
            elif not current:
                # Empty, reset to default
                pass
            # Reset the full list for next time
            combobox['values'] = all_values
        
        # Bind events
        combobox.bind('<KeyRelease>', on_keyrelease)
        combobox.bind('<Return>', on_enter)
        combobox.bind('<FocusOut>', on_focus_out)
        
        # Make combobox editable so user can type
        combobox.configure(state='normal')
    
    def reset_ranges(self):
        for v in [self.v_x_min, self.v_x_max, self.v_y_min, self.v_y_max, self.v_y2_min, self.v_y2_max, self.v_z_min,
                  self.v_z_max, self.v_x2_min, self.v_x2_max, self.v_break_start, self.v_break_end]:
            v.set("")
        for s_var, e_var in self.v_y_breaks + self.v_x_breaks:
            s_var.set("")
            e_var.set("")
        # Also drop the remembered toolbar zoom so Reset Ranges really
        # returns to the full auto range (not the last zoomed view).
        # _view_end is synced to the LIVE limits too — otherwise the next
        # update's change detection would see zoomed != baseline and simply
        # re-save the zoom we just cleared.
        self._view_saved = None
        try:
            self._view_end = [(a.get_xlim(), a.get_ylim(), a.get_xscale(), a.get_yscale())
                              for a in (self._view_axes or [self.ax])]
        except Exception:
            self._view_end = None
        self.update_plot()

    def export_plot(self):
        filepath = filedialog.asksaveasfilename(defaultextension=".svg",
                                                filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")])
        if filepath:
            try:
                self.fig.savefig(filepath, dpi=300, bbox_inches='tight'); messagebox.showinfo("Success",
                                                                                              f"Plot saved to {filepath}")
            except Exception as e:
                messagebox.showerror("Error", str(e))

    # --- SESSION CACHE METHODS ---
    def set_cache_folder(self):
        """Let user choose a folder for saving/loading cache files."""
        folder = filedialog.askdirectory(title="Select Cache Folder")
        if folder:
            self.cache_folder = folder
            messagebox.showinfo("Cache Folder Set", f"Cache files will be saved to:\n{folder}")

    # Settings added to sessions later (stored under "extra_settings").
    # Older session files simply don't have them and keep the defaults.
    _SESSION_EXTRA_VARS = [
        # backgrounds / legend transparency
        "plot_bg_alpha", "fig_bg_alpha", "legend_fill_alpha",
        # decimal places per axis
        "v_x_dec", "v_y_dec", "v_y2_dec", "v_x2_dec", "v_z_dec",
        # top / right axis notation
        "v_x2_not", "v_y2_not",
        # top X axis (XXY / XYXY)
        "v_x2_min", "v_x2_max", "v_x2_maj", "v_x2_min_div", "v_x2_tick_pad",
        "v_tick_dir_x2", "v_minor_tick_dir_x2",
        # color map
        "z_log", "_cmap_interp_method", "_cmap_grid_res", "cmap_display_interp",
        # line-profile tool
        "_cmap_line_mode", "_cmap_profile_xmode", "_cmap_profile_source",
        "_cmap_coord_x", "_cmap_coord_y", "_cmap_h_y", "_cmap_h_xmin", "_cmap_h_xmax",
        "_cmap_v_x", "_cmap_v_ymin", "_cmap_v_ymax", "_cmap_hv_width",
    ]
    _SESSION_EXTRA_COLORS = ["plot_bg_color", "fig_bg_color",
                             "legend_fill_color", "legend_frame_color"]
    _SESSION_DUAL_X_COMBOS = ["xxy_y_combo", "xxy_x1_col", "xxy_x2_col",
                              "xyxy_x1_col", "xyxy_y1_col", "xyxy_x2_col", "xyxy_y2_col"]
    _SESSION_DUAL_X_FILES = ["xxy_x1_files", "xxy_x2_files",
                             "xyxy_x1y1_files", "xyxy_x2y2_files"]

    def save_session(self):
        """Save current session (datasets + all settings) to a JSON cache file."""
        if not self.datasets:
            messagebox.showwarning("No Data", "No datasets loaded to save.")
            return
        
        # Determine where to save
        if self.cache_folder:
            initial_dir = self.cache_folder
        else:
            # Ask user to select folder first if not set
            folder = filedialog.askdirectory(title="Select Folder to Save Cache")
            if not folder:
                return
            self.cache_folder = folder
            initial_dir = folder
        
        # Generate default filename with timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"session_{timestamp}"
        
        filepath = filedialog.asksaveasfilename(
            initialdir=initial_dir,
            initialfile=default_name,
            defaultextension=".json",
            filetypes=[("JSON Cache", "*.json"), ("All files", "*.*")],
            title="Save Session Cache"
        )
        
        if not filepath:
            return
        
        try:
            # Prepare session data
            session_data = {
                "timestamp": datetime.now().isoformat(),
                "plot_type": self.plot_type.get(),
            }
            
            # === DATASETS ===
            session_data["datasets"] = {}
            for filename, df in self.datasets.items():
                session_data["datasets"][filename] = {
                    "columns": df.columns,
                    "data": df.to_numpy().tolist()
                }
            # Source paths (Groups dialog folder-name auto-assign survives sessions)
            session_data["dataset_paths"] = dict(getattr(self, 'dataset_paths', {}))
            
            # === STYLES (per-series) ===
            session_data["styles"] = {}
            for k, v in self.styles.items():
                str_key = f"{k[0]}|||{k[1]}"
                session_data["styles"][str_key] = v
            
            # === LEGEND ORDER ===
            session_data["legend_order"] = [f"{k[0]}|||{k[1]}" for k in self.legend_order]

            # === SERIES GROUPS (Group color mode) ===
            # Tuple keys serialize as "file|||column" (same scheme as styles).
            session_data["series_groups"] = {f"{k[0]}|||{k[1]}": g for k, g in self.series_groups.items()}
            # Typed member names ('group — member' legend in Group color mode)
            session_data["series_members"] = {f"{k[0]}|||{k[1]}": m
                                              for k, m in getattr(self, 'series_members', {}).items()}
            session_data["group_settings"] = {
                "group_order": list(self.group_order),
                "member_style": self.v_group_style.get(),
                "legend_mode": self.v_group_legend_mode.get(),
            }
            
            # === LEGEND SETTINGS ===
            session_data["legend_settings"] = {
                "columns": self.legend_columns.get(),
                "position": self.legend_position.get(),
                "draggable": self.legend_draggable.get(),
                "show_legend": self.show_legend.get(),
                "legend_size": self.v_leg_size.get(),
                "legend_csv": self.v_legend.get(),
            }
            
            # === TITLES & LABELS ===
            session_data["titles_labels"] = {
                "title": self.v_title.get(),
                "xlabel": self.v_xlabel.get(),
                "ylabel": self.v_ylabel.get(),
                "y2label": self.v_y2label.get(),
                "zlabel": self.v_zlabel.get(),
                "x2label": self.v_x2label.get(),
                "title_color": self.title_color,
                "xlabel_color": self.xlabel_color,
                "ylabel_color": self.ylabel_color,
                "y2label_color": self.y2label_color,
                "zlabel_color": self.zlabel_color,
                "x2label_color": self.x2label_color,
                "xtick_color": self.xtick_color,
                "ytick_color": self.ytick_color,
                "y2tick_color": self.y2tick_color,
                "x2tick_color": self.x2tick_color,
                "z_tick_color": self.z_tick_color,
            }

            # === LABEL POSITIONS (figure coordinates) ===
            session_data["label_positions"] = {
                "use_custom_positions": self.use_custom_label_positions.get(),
                "title_x": self.title_x.get(), "title_y": self.title_y.get(),
                "xlabel_x": self.xlabel_x.get(), "xlabel_y": self.xlabel_y.get(),
                "ylabel_x": self.ylabel_x.get(), "ylabel_y": self.ylabel_y.get(),
                "y2label_x": self.y2label_x.get(), "y2label_y": self.y2label_y.get(),
                "x2label_x": self.x2label_x.get(), "x2label_y": self.x2label_y.get(),
                "zlabel_x": self.zlabel_x.get(), "zlabel_y": self.zlabel_y.get(),
            }

            # === LABEL ROTATIONS (degrees) ===
            session_data["label_rotations"] = {
                "use_custom_rotation": self.use_custom_rotation.get(),
                "title": self.title_rotation.get(),
                "xlabel": self.xlabel_rotation.get(),
                "ylabel": self.ylabel_rotation.get(),
                "y2label": self.y2label_rotation.get(),
                "x2label": self.x2label_rotation.get(),
                "zlabel": self.zlabel_rotation.get(),
            }
            
            # === DATA TRANSFORMATION ===
            session_data["data_transformation"] = {
                "x_div": self.v_x_div.get(),
                "y_div": self.v_y_div.get(),
                "y2_div": self.v_y2_div.get(),
                "z_div": self.v_z_div.get(),
                "x2_div": self.v_x2_div.get(),
            }

            # === PER-SERIES DIVIDE (Line/Scatter comparison) ===
            # Tuple keys (file, ycol) serialize as "file|||ycol" (same scheme as styles);
            # plain-string keys (legacy file-level entries) are stored as-is.
            session_data["per_file_divs"] = {
                (f"{k[0]}|||{k[1]}" if isinstance(k, tuple) else k): dict(v)
                for k, v in self.file_divs.items()
            }
            
            # === AXIS RANGES ===
            session_data["axis_ranges"] = {
                "x_min": self.v_x_min.get(),
                "x_max": self.v_x_max.get(),
                "y_min": self.v_y_min.get(),
                "y_max": self.v_y_max.get(),
                "y2_min": self.v_y2_min.get(),
                "y2_max": self.v_y2_max.get(),
                "z_min": self.v_z_min.get(),
                "z_max": self.v_z_max.get(),
                "break_start": self.v_break_start.get(),
                "break_end": self.v_break_end.get(),
            }
            
            # === AXIS BREAKS ===
            session_data["axis_breaks"] = {
                "y_breaks": [(s.get(), e.get()) for s, e in self.v_y_breaks],
                "x_breaks": [(s.get(), e.get()) for s, e in self.v_x_breaks],
            }
            
            # === PADDING ===
            session_data["padding"] = {
                "x_pad": self.v_x_pad.get(),
                "y_pad": self.v_y_pad.get(),
                "y_broken_offset": self.v_y_broken_offset.get(),
                "z_pad": self.v_z_pad.get(),
            }
            
            # === TICK SETTINGS ===
            session_data["tick_settings"] = {
                "x_maj": self.v_x_maj.get(),
                "x_min_div": self.v_x_min_div.get(),
                "x_tick_pad": self.v_x_tick_pad.get(),
                "y_maj": self.v_y_maj.get(),
                "y_min_div": self.v_y_min_div.get(),
                "y_tick_pad": self.v_y_tick_pad.get(),
                "y1_maj": self.v_y1_maj.get(),
                "y1_min_div": self.v_y1_min_div.get(),
                "y1_pad": self.v_y1_pad.get(),
                "y2_maj": self.v_y2_maj.get(),
                "y2_min_div": self.v_y2_min_div.get(),
                "y2_pad": self.v_y2_pad.get(),
                "z_maj": self.v_z_maj.get(),
                "z_min_div": self.v_z_min_div.get(),
                "z_tick_pad": self.v_z_tick_pad.get(),
            }
            
            # === FONT SETTINGS ===
            session_data["font_settings"] = {
                "font_family": self.v_font_fam.get(),
                "title_size": self.v_t_size.get(),
                "label_size": self.v_l_size.get(),
                "xtick_size": self.v_xtick_size.get(),
                "ytick_size": self.v_ytick_size.get(),
                "xlabel_size": self.v_xlabel_size.get(),
                "ylabel_size": self.v_ylabel_size.get(),
                "y2label_size": self.v_y2label_size.get(),
                "x2label_size": self.v_x2label_size.get(),
                "zlabel_size": self.v_zlabel_size.get(),
                "y2tick_size": self.v_y2tick_size.get(),
                "ztick_size": self.v_ztick_size.get(),
                "x_notation": self.v_x_not.get(),
                "y_notation": self.v_y_not.get(),
                "z_notation": self.v_z_not.get(),
            }
            
            # === TICK APPEARANCE SETTINGS ===
            session_data["tick_appearance"] = {
                "tick_dir_x": self.v_tick_dir_x.get(),
                "tick_dir_y": self.v_tick_dir_y.get(),
                "tick_dir_y2": self.v_tick_dir_y2.get(),
                "tick_dir_z": self.v_tick_dir_z.get(),
                "minor_tick_dir_x": self.v_minor_tick_dir_x.get(),
                "minor_tick_dir_y": self.v_minor_tick_dir_y.get(),
                "minor_tick_dir_y2": self.v_minor_tick_dir_y2.get(),
                "minor_tick_dir_z": self.v_minor_tick_dir_z.get(),
                "major_tick_length": self.v_major_tick_length.get(),
                "minor_tick_length": self.v_minor_tick_length.get(),
            }

            # === TICK SIDE VISIBILITY ===
            session_data["tick_sides"] = {
                "x_tick_bottom": self.v_x_tick_bottom.get(),
                "x_tick_top": self.v_x_tick_top.get(),
                "y_tick_left": self.v_y_tick_left.get(),
                "y_tick_right": self.v_y_tick_right.get(),
            }

            # === GRID SETTINGS ===
            session_data["grid_settings"] = {
                "show_major_grid": self.show_major_grid.get(),
                "show_minor_grid": self.show_minor_grid.get(),
                "grid_alpha": self.v_grid_alpha.get(),
                "grid_linestyle": self.v_grid_linestyle.get(),
                "grid_linewidth": self.v_grid_linewidth.get(),
            }

            # === SECONDARY X-AXIS ===
            session_data["secondary_x_axis"] = {
                "enabled": self.enable_secondary_x.get(),
                "forward": self.v_sec_x_forward.get(),
                "inverse": self.v_sec_x_inverse.get(),
                "label": self.v_sec_x_label.get(),
                "tick_size": self.v_sec_x_tick_size.get(),
                "major_step": self.v_sec_x_maj.get(),
                "minor_divisions": self.v_sec_x_min_div.get(),
                "label_color": self.sec_x_label_color,
            }

            # === SECONDARY Y-AXIS ===
            session_data["secondary_y_axis"] = {
                "enabled": self.enable_secondary_y.get(),
                "forward": self.v_sec_y_forward.get(),
                "inverse": self.v_sec_y_inverse.get(),
                "label": self.v_sec_y_label.get(),
                "tick_size": self.v_sec_y_tick_size.get(),
                "major_step": self.v_sec_y_maj.get(),
                "minor_divisions": self.v_sec_y_min_div.get(),
                "label_color": self.sec_y_label_color,
            }

            # === COLORBAR PLACEMENT ===
            session_data["colorbar"] = {
                "location": self.v_cbar_location.get(),
                "fraction": self.v_cbar_fraction.get(),
                "pad": self.v_cbar_pad.get(),
                "shrink": self.v_cbar_shrink.get(),
                "aspect": self.v_cbar_aspect.get(),
            }

            # === PLOT SETTINGS ===
            session_data["plot_settings"] = {
                "plot_type": self.plot_type.get(),
                "color_mode": self.v_color_mode.get(),
                "colormap": self.v_cmap_name.get(),
                "show_grid": self.show_major_grid.get(),
                "x_log": self.x_log.get(),
                "y_log": self.y_log.get(),
                "sweep_dir_3d": self.v_3d_sweep_dir.get(),
                "elev_3d": self.v_3d_elev.get(),
                "azim_3d": self.v_3d_azim.get(),
            }
            
            # === AXIS SELECTIONS ===
            y_idxs = self.y_listbox.curselection()
            y_columns = [self.y_listbox.get(i) for i in y_idxs]
            
            session_data["axis_selections"] = {
                "axis_ref_file": self.axis_ref_combo.get(),
                "x_column": self.x_combo.get(),
                "y_column": y_columns,
                "z_column": self.z_combo.get(),
                "y1_column": self.y1_combo.get(),
                "y2_column": self.y2_combo.get(),
                "merge_cols": self.merge_cols_var.get(),
                "use_ref_x": self.use_ref_x_var.get(),
            }
            
            # === PER-Z-COLUMN SETTINGS (Color Map label / range memory) ===
            # sync the CURRENT Z column into the memory before saving
            cur_z = self.z_combo.get()
            if cur_z:
                self.z_prefs[cur_z] = {"zlabel": self.v_zlabel.get(),
                                       "z_min": self.v_z_min.get(),
                                       "z_max": self.v_z_max.get()}
            session_data["z_column_prefs"] = self.z_prefs

            # === PER-X / PER-Y-COLUMN SETTINGS (label / range memory) ===
            # sync the CURRENT columns into the memories before saving
            cur_x = self.x_combo.get()
            if cur_x:
                self.x_prefs[cur_x] = {"xlabel": self.v_xlabel.get(),
                                       "x_min": self.v_x_min.get(),
                                       "x_max": self.v_x_max.get()}
            session_data["x_column_prefs"] = self.x_prefs
            if self.plot_type.get() not in ("Dual Y-Axis", "XXY (Dual X)",
                                            "XYXY (Dual X+Y)", "3D Line"):
                _ys = self.y_listbox.curselection()
                _yfirst = self.y_listbox.get(_ys[0]) if _ys else None
                if _yfirst:
                    self.y_prefs[_yfirst] = {"ylabel": self.v_ylabel.get(),
                                             "y_min": self.v_y_min.get(),
                                             "y_max": self.v_y_max.get()}
            session_data["y_column_prefs"] = self.y_prefs

            # === EXTRA SETTINGS (colors, decimals, top X axis, color map,
            # line-profile tool, XXY / XYXY file & column choices) ===
            session_data["extra_settings"] = {
                "vars": {n: getattr(self, n).get() for n in self._SESSION_EXTRA_VARS
                         if hasattr(self, n)},
                "colors": {n: getattr(self, n) for n in self._SESSION_EXTRA_COLORS
                           if hasattr(self, n)},
                "dual_x_columns": {n: getattr(self, n).get() for n in self._SESSION_DUAL_X_COMBOS
                                   if hasattr(self, n)},
                "dual_x_files": {n: self._get_selected_files(getattr(self, n))
                                 for n in self._SESSION_DUAL_X_FILES if hasattr(self, n)},
            }

            # === UI STATE ===
            # Save selected datasets
            selected_indices = list(self.dataset_listbox.curselection())
            session_data["ui_state"] = {
                "selected_datasets": selected_indices,
            }
            
            # Save to file
            with open(filepath, 'w', encoding='utf-8') as f:
                # compact: no indentation, so big datasets don't double the file size
                json.dump(session_data, f, separators=(',', ':'))

            # the on-screen state now IS this session file
            self.session_name = os.path.basename(filepath)
            self.root.title(f"Interactive Plotter — {self.session_name}")

            # Count saved items for info message
            saved_items = [
                "Datasets", "Styles", "Legend Order", "Legend Settings",
                "Titles & Labels", "Data Transformation", "Axis Ranges",
                "Tick Settings", "Font Settings", "Plot Settings", "Axis Selections"
            ]
            
            messagebox.showinfo("Session Saved", 
                f"Session saved successfully to:\n{filepath}\n\n"
                f"Saved {len(self.datasets)} datasets\n"
                f"Saved settings: {', '.join(saved_items)}")
            
        except Exception as e:
            messagebox.showerror("Save Error", f"Failed to save session:\n{str(e)}")

    def open_dataset_window(self):
        """Open a separate window for managing datasets with better visibility."""
        if self.dataset_window is not None and self.dataset_window.winfo_exists():
            self.dataset_window.lift()
            return
        
        # Use dynamic sizing for the dataset manager
        w, h = self.get_dialog_size(0.40, 0.80, max_width=600, max_height=700, min_width=400, min_height=400)
        
        self.dataset_window = tk.Toplevel(self.root)
        self.dataset_window.title("Dataset Manager")
        self.dataset_window.geometry(f"{w}x{h}")
        self.dataset_window.transient(self.root)
        
        frame = ttk.Frame(self.dataset_window, padding=10)
        frame.pack(fill='both', expand=True)
        
        # Load buttons at top
        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill='x', pady=(0, 10))
        ttk.Button(btn_frame, text="Load Data File", command=self.load_files).pack(side='left', padx=2)
        ttk.Button(btn_frame, text="Unload Selected", command=self.unload_files).pack(side='left', padx=2)
        ttk.Button(btn_frame, text="Refresh", command=lambda: self.refresh_dataset_window_list()).pack(side='left', padx=2)
        
        # Main listbox with scrollbar
        list_frame = ttk.Frame(frame)
        list_frame.pack(fill='both', expand=True)
        
        sb = ttk.Scrollbar(list_frame, orient='vertical')
        self.ds_window_listbox = tk.Listbox(list_frame, selectmode='extended', 
                                             yscrollcommand=sb.set, exportselection=False,
                                             font=('Consolas', 10))
        sb.config(command=self.ds_window_listbox.yview)
        self.ds_window_listbox.pack(side='left', fill='both', expand=True)
        sb.pack(side='right', fill='y')
        
        # Bind selection event to sync with main listbox
        self.ds_window_listbox.bind('<<ListboxSelect>>', self.on_ds_window_selection_change)
        
        # Info label
        self.ds_info_label = ttk.Label(frame, text="", font=('Arial', 9))
        self.ds_info_label.pack(fill='x', pady=(10, 5))
        
        # Populate listbox
        self.refresh_dataset_window_list()
        
        # Handle window close
        self.dataset_window.protocol("WM_DELETE_WINDOW", self.on_ds_window_close)
    
    def refresh_dataset_window_list(self):
        """Refresh the dataset list in the separate window."""
        if self.dataset_window is None or not self.dataset_window.winfo_exists():
            return
        
        self.ds_window_listbox.delete(0, tk.END)
        for k in self.datasets.keys():
            df = self.datasets[k]
            cols = len(df.columns)
            rows = len(df)
            self.ds_window_listbox.insert(tk.END, f"{k}  ({rows} rows, {cols} cols)")
        
        # Sync selection with main listbox
        main_sel = list(self.dataset_listbox.curselection())
        self.ds_window_listbox.selection_clear(0, tk.END)
        for idx in main_sel:
            if idx < self.ds_window_listbox.size():
                self.ds_window_listbox.selection_set(idx)
        
        # Update info
        total_rows = sum(len(df) for df in self.datasets.values())
        self.ds_info_label.config(text=f"Total: {len(self.datasets)} datasets, {total_rows} rows")
    
    def on_ds_window_selection_change(self, event):
        """Sync selection from window listbox to main listbox."""
        sel_idxs = list(self.ds_window_listbox.curselection())
        self.dataset_listbox.selection_clear(0, tk.END)
        for idx in sel_idxs:
            if idx < self.dataset_listbox.size():
                self.dataset_listbox.selection_set(idx)
        self.update_plot()
    
    def on_ds_window_close(self):
        """Handle dataset window close."""
        if self.dataset_window:
            self.dataset_window.destroy()
        self.dataset_window = None

    def show_all_lines(self):
        """Show all hidden lines and reset visibility state."""
        self.hidden_legend_items.clear()
        self.update_plot()

    def _show_line_toggle_menu(self, screen_x, screen_y):
        """Create and show the line visibility toggle menu. Re-posts itself after each toggle."""
        all_keys = getattr(self, '_all_series_keys', [])
        if not all_keys:
            return
        
        # Create context menu
        menu = tk.Menu(self.root, tearoff=0)
        
        # Add "Show All Lines" option at top
        def show_all_and_repost():
            self.hidden_legend_items.clear()
            self.update_plot()
            self.root.after(10, lambda: self._show_line_toggle_menu(screen_x, screen_y))
        
        menu.add_command(label="Show All Lines", command=show_all_and_repost)
        
        # Add separator
        menu.add_separator()
        
        # --- Group toggles: hide/show every member of a group at once ---
        gmap = self._group_series_keys()  # {key: group} for non-empty assignments only
        group_names = []
        for k in all_keys:
            g = gmap.get(k)
            if g and g not in group_names:
                group_names.append(g)
        
        if group_names:
            menu.add_command(label="Toggle Group Visibility:", state='disabled')
            
            def make_group_callback(member_keys, hide):
                def toggle():
                    for k in member_keys:
                        if hide:
                            self.hidden_legend_items.add(k)
                        else:
                            self.hidden_legend_items.discard(k)
                    self.update_plot()
                    # Re-post the menu after a short delay so it stays open
                    self.root.after(10, lambda: self._show_line_toggle_menu(screen_x, screen_y))
                return toggle
            
            for g in group_names:
                member_keys = [k for k in all_keys if gmap.get(k) == g]
                all_hidden = all(k in self.hidden_legend_items for k in member_keys)
                prefix = "✓ " if not all_hidden else "✗ "
                # Any visible -> click hides all; fully hidden -> click shows all
                menu.add_command(label=prefix + "Group: " + g,
                                 command=make_group_callback(member_keys, not all_hidden))
            menu.add_separator()
        
        # Add ALL series with visibility toggle
        menu.add_command(label="Toggle Line Visibility:", state='disabled')
        for key in all_keys:
            # Get display name
            st = self.styles.get(key, {})
            leg = st.get('legend', '').strip()
            if leg:
                display_name = leg
            else:
                display_name = f"{key[0]}: {key[1]}"
            
            # Show checkmark prefix based on visibility
            is_visible = key not in self.hidden_legend_items
            prefix = "✓ " if is_visible else "✗ "
            
            # Create closure to capture key
            def make_toggle_callback(k):
                def toggle():
                    if k in self.hidden_legend_items:
                        self.hidden_legend_items.discard(k)
                    else:
                        self.hidden_legend_items.add(k)
                    self.update_plot()
                    # Re-post the menu after a short delay so it stays open
                    self.root.after(10, lambda: self._show_line_toggle_menu(screen_x, screen_y))
                return toggle
            menu.add_command(label=prefix + display_name, command=make_toggle_callback(key))
        
        # Show menu at given position
        menu.tk_popup(screen_x, screen_y)
    
    # --- 3D LINE: DRAG-TO-ROTATE ---

    def _on_3d_view_entry(self, *_args):
        """Elev/Azim entry changed: apply the view live (no replot)."""
        if self._3d_syncing:
            return
        if self.plot_type.get() != "3D Line":
            return
        if not isinstance(getattr(self, "ax", None), Axes3D):
            return
        try:
            elev = float(self.v_3d_elev.get())
            azim = float(self.v_3d_azim.get())
        except (TypeError, ValueError):
            return  # mid-edit / blank: keep the current view
        elev = max(-90.0, min(90.0, elev))
        self.ax.view_init(elev=elev, azim=azim)
        self._3d_view = (elev, azim)
        self.canvas.draw_idle()

    def _3d_rotate_active(self, event):
        """True when a left-drag should orbit the 3D view."""
        if self.plot_type.get() != "3D Line":
            return False
        if not isinstance(getattr(self, "ax", None), Axes3D):
            return False
        tb = getattr(self, "toolbar", None)
        if tb is not None and tb.mode:
            return False  # toolbar zoom/pan active
        if self.canvas.widgetlock.locked():
            return False
        return event.inaxes is not None or self._rot3d_last is not None

    def _on_3d_rotate_press(self, event):
        if event.button != 1 or event.dblclick:
            return
        if self._3d_rotate_active(event):
            self._rot3d_last = (event.x, event.y)

    def _on_3d_rotate_drag(self, event):
        if self._rot3d_last is None:
            return
        if not self._3d_rotate_active(event):
            return
        x0, y0 = self._rot3d_last
        dx, dy = event.x - x0, event.y - y0
        self._rot3d_last = (event.x, event.y)
        elev = max(-90.0, min(90.0, self.ax.elev - dy * 0.3))
        azim = self.ax.azim - dx * 0.3
        self.ax.view_init(elev=elev, azim=azim)
        self._3d_view = (elev, azim)  # persisted across Update Plot
        # Mirror the new angle into the Elev/Azim entries (guard blocks the
        # write-trace from re-applying the view we just set)
        self._3d_syncing = True
        try:
            self.v_3d_elev.set(f"{elev:.1f}")
            self.v_3d_azim.set(f"{azim:.1f}")
        finally:
            self._3d_syncing = False
        self.canvas.draw_idle()

    def _on_3d_rotate_release(self, event):
        self._rot3d_last = None

    def _on_canvas_right_click(self, event):
        """Handle right-click on canvas to show context menu with all series toggle (works even with no legend)."""
        if event.button != 3:  # Only handle right-click
            return
        
        # Need at least one series to show the menu
        all_keys = getattr(self, '_all_series_keys', [])
        if not all_keys:
            return
        
        # Calculate screen position and delegate to menu builder
        screen_x = self.canvas.get_tk_widget().winfo_rootx() + int(event.x)
        screen_y = self.canvas.get_tk_widget().winfo_rooty() + int(event.y)
        self._show_line_toggle_menu(screen_x, screen_y)

    def _on_plot_hover(self, event):
        """Hover a data line -> bold its legend entry + thicken the line.

        Runs on every mouse move over the canvas; hit-tests only the lines
        that currently have a legend entry (first hit wins).
        """
        mapping = getattr(self, '_legend_text_by_line', None)
        if not mapping or event.inaxes is None:
            self._set_hover_line(None)
            return
        hovered = None
        for ln in mapping:
            try:
                if ln.get_visible() and ln.axes is event.inaxes and ln.contains(event)[0]:
                    hovered = ln
                    break
            except Exception:
                pass
        self._set_hover_line(hovered)

    def _set_hover_line(self, ln):
        """Apply/remove the hover emphasis (bold legend text + thick line)."""
        if ln is getattr(self, '_hover_line', None):
            return
        changed = False
        prev = getattr(self, '_hover_line', None)
        if prev is not None:
            try:
                txt = self._legend_text_by_line.get(prev)
                if txt is not None:
                    txt.set_fontweight('normal')
                w = getattr(self, '_hover_orig_width', {}).pop(prev, None)
                if w is not None and hasattr(prev, 'set_linewidth'):
                    prev.set_linewidth(w)
                changed = True
            except Exception:
                pass
        self._hover_line = ln
        if ln is not None:
            try:
                txt = self._legend_text_by_line.get(ln)
                if txt is not None:
                    txt.set_fontweight('bold')
                if hasattr(ln, 'set_linewidth'):
                    if getattr(self, '_hover_orig_width', None) is None:
                        self._hover_orig_width = {}
                    self._hover_orig_width[ln] = ln.get_linewidth()
                    ln.set_linewidth(ln.get_linewidth() * 1.8 + 0.8)
                changed = True
            except Exception:
                pass
        if changed:
            self.canvas.draw_idle()

    def on_legend_pick(self, event):
        """Handle click on legend to toggle line and legend entry visibility."""
        if event.artist is None:
            return
        
        # Find which legend entry was clicked
        legend = event.artist
        if not hasattr(legend, 'get_texts'):
            return
        
        # Get the clicked label index
        mouseevent = event.mouseevent
        if mouseevent is None:
            return
        
        # Handle right-click for context menu
        if mouseevent.button == 3:  # Right click
            self._show_legend_context_menu(mouseevent, legend)
            return
        
        # Handle left-click for toggle
        # Find clicked legend item
        for i, text in enumerate(legend.get_texts()):
            bbox = text.get_window_extent()
            if bbox.contains(mouseevent.x, mouseevent.y):
                # Toggle visibility by adding/removing from hidden_legend_items
                if i < len(self.current_lines) and hasattr(self, 'current_legend_keys') and i < len(self.current_legend_keys):
                    key = self.current_legend_keys[i]
                    
                    # 'Group only' legend mode: click toggles the WHOLE group,
                    # not just the single first-member entry.
                    gname = (self.series_groups.get(key) or '').strip()
                    if (self.v_group_legend_mode.get() == "Group only" and gname):
                        member_keys = [k for k in getattr(self, '_all_series_keys', [])
                                       if (self.series_groups.get(k) or '').strip() == gname]
                        if all(k in self.hidden_legend_items for k in member_keys):
                            for k in member_keys:
                                self.hidden_legend_items.discard(k)
                        else:
                            for k in member_keys:
                                self.hidden_legend_items.add(k)
                    elif key in self.hidden_legend_items:
                        # Show the line
                        self.hidden_legend_items.discard(key)
                    else:
                        # Hide the line
                        self.hidden_legend_items.add(key)
                    
                    # Re-render the plot to update both line and legend
                    self.update_plot()
                break
    
    def _show_legend_context_menu(self, mouseevent, legend):
        """Show context menu on right-click of legend — uses the same persistent toggle menu."""
        x = self.canvas.get_tk_widget().winfo_rootx() + int(mouseevent.x)
        y = self.canvas.get_tk_widget().winfo_rooty() + int(mouseevent.y)
        self._show_line_toggle_menu(x, y)
                
    # --- LINE DRAWING ON COLOR MAP ---

    def _extent_or_axes_limits(self):
        """Return (xmin, xmax, ymin, ymax) from stored extent, or fall back to current axes limits."""
        if self._cmap_extent is not None:
            return self._cmap_extent
        try:
            return (self.ax.get_xlim()[0], self.ax.get_xlim()[1],
                    self.ax.get_ylim()[0], self.ax.get_ylim()[1])
        except Exception:
            return (0.0, 1.0, 0.0, 1.0)

    def _refresh_line_select_combo(self):
        """Refresh the 'Delete' combobox with the current completed lines."""
        try:
            vals = [f"{i+1}: {ld.get('name', 'Line')}" for i, ld in enumerate(self._cmap_completed_lines)]
            self._cmap_line_select['values'] = vals
            if vals:
                self._cmap_line_select.current(len(vals) - 1)
        except Exception:
            pass

    def _on_line_mode_change(self):
        """Rebuild the parameter panel inside _cmap_config_frame based on selected line type."""
        # Ensure the config frame exists
        if not hasattr(self, '_cmap_config_frame'):
            return
        for child in self._cmap_config_frame.winfo_children():
            child.destroy()

        mode = self._cmap_line_mode.get()

        # If switching to a click-based mode while draw mode is off, that's fine —
        # the user can still press "Draw Line" to start clicking.
        # For Horizontal/Vertical, the panel itself contains an "Add" button, so
        # no click interaction is required.

        if mode in ("Freehand", "Coordinates"):
            hint = ("Click on the color map to add points, double-click to finish.\n"
                    "Use 'Draw Line' to start/stop clicking.") if mode == "Freehand" else \
                   ("Click on the color map OR type X,Y and press Add Point.\n"
                    "Double-click (or press Finish) to complete the line.")
            ttk.Label(self._cmap_config_frame, text=hint, font=('Arial', 8, 'italic'),
                      foreground='gray', wraplength=360, justify='left').pack(anchor='w', pady=2)

            if mode == "Coordinates":
                ef = ttk.Frame(self._cmap_config_frame)
                ef.pack(fill='x', pady=4)
                ttk.Label(ef, text="X:").pack(side='left')
                ttk.Entry(ef, textvariable=self._cmap_coord_x, width=10).pack(side='left', padx=4)
                ttk.Label(ef, text="Y:").pack(side='left')
                ttk.Entry(ef, textvariable=self._cmap_coord_y, width=10).pack(side='left', padx=4)
                ttk.Button(ef, text="➕ Add Point", command=self._add_coord_point).pack(side='left', padx=4)
                ttk.Button(ef, text="⏎ Finish Line", command=self._finish_cmap_line).pack(side='left', padx=4)
                ttk.Button(ef, text="↩ Undo Point", command=self._undo_last_cmap_point).pack(side='left', padx=4)

            # common width control for freehand/coord completed lines
            wf = ttk.Frame(self._cmap_config_frame)
            wf.pack(fill='x', pady=2)
            ttk.Label(wf, text="Line width:").pack(side='left')
            ttk.Entry(wf, textvariable=self._cmap_hv_width, width=6).pack(side='left', padx=4)
            ttk.Label(wf, text="(applied to newly finished lines)", font=('Arial', 8, 'italic'),
                      foreground='gray').pack(side='left')

        elif mode == "Horizontal":
            xmin, xmax, ymin, ymax = self._extent_or_axes_limits()
            ttk.Label(self._cmap_config_frame, text="Horizontal line: constant Y, spans X range.",
                      font=('Arial', 8, 'italic'), foreground='gray').pack(anchor='w')
            f1 = ttk.Frame(self._cmap_config_frame); f1.pack(fill='x', pady=2)
            ttk.Label(f1, text="Y:").pack(side='left')
            ttk.Entry(f1, textvariable=self._cmap_h_y, width=10).pack(side='left', padx=4)
            ttk.Label(f1, text="X min:").pack(side='left', padx=(8, 0))
            eh1 = ttk.Entry(f1, textvariable=self._cmap_h_xmin, width=8); eh1.pack(side='left', padx=4)
            ttk.Label(f1, text="X max:").pack(side='left', padx=(8, 0))
            eh2 = ttk.Entry(f1, textvariable=self._cmap_h_xmax, width=8); eh2.pack(side='left', padx=4)
            f2 = ttk.Frame(self._cmap_config_frame); f2.pack(fill='x', pady=2)
            ttk.Label(f2, text="Width:").pack(side='left')
            ttk.Entry(f2, textvariable=self._cmap_hv_width, width=6).pack(side='left', padx=4)
            ttk.Button(f2, text="➕ Add Horizontal Line", command=self._add_horizontal_line).pack(side='left', padx=8)
            ttk.Label(f2, text=f"(blank → {xmin:.4g} … {xmax:.4g})", font=('Arial', 8, 'italic'),
                      foreground='gray').pack(side='left')

        elif mode == "Vertical":
            xmin, xmax, ymin, ymax = self._extent_or_axes_limits()
            ttk.Label(self._cmap_config_frame, text="Vertical line: constant X, spans Y range.",
                      font=('Arial', 8, 'italic'), foreground='gray').pack(anchor='w')
            f1 = ttk.Frame(self._cmap_config_frame); f1.pack(fill='x', pady=2)
            ttk.Label(f1, text="X:").pack(side='left')
            ttk.Entry(f1, textvariable=self._cmap_v_x, width=10).pack(side='left', padx=4)
            ttk.Label(f1, text="Y min:").pack(side='left', padx=(8, 0))
            ev1 = ttk.Entry(f1, textvariable=self._cmap_v_ymin, width=8); ev1.pack(side='left', padx=4)
            ttk.Label(f1, text="Y max:").pack(side='left', padx=(8, 0))
            ev2 = ttk.Entry(f1, textvariable=self._cmap_v_ymax, width=8); ev2.pack(side='left', padx=4)
            f2 = ttk.Frame(self._cmap_config_frame); f2.pack(fill='x', pady=2)
            ttk.Label(f2, text="Width:").pack(side='left')
            ttk.Entry(f2, textvariable=self._cmap_hv_width, width=6).pack(side='left', padx=4)
            ttk.Button(f2, text="➕ Add Vertical Line", command=self._add_vertical_line).pack(side='left', padx=8)
            ttk.Label(f2, text=f"(blank → {ymin:.4g} … {ymax:.4g})", font=('Arial', 8, 'italic'),
                      foreground='gray').pack(side='left')

    def _undo_last_cmap_point(self):
        """Remove the last added point during freehand/coordinate drawing."""
        if not self._cmap_line_points:
            return
        self._cmap_line_points.pop()
        # remove last point marker
        if self._cmap_point_artists:
            try: self._cmap_point_artists.pop().remove()
            except Exception: pass
        # rebuild live line
        for a in self._cmap_line_artists:
            try: a.remove()
            except Exception: pass
        self._cmap_line_artists = []
        if len(self._cmap_line_points) >= 2:
            xs = [p[0] for p in self._cmap_line_points]
            ys = [p[1] for p in self._cmap_line_points]
            ln, = self.ax.plot(xs, ys, 'r-', linewidth=2, zorder=19)
            self._cmap_line_artists.append(ln)
        n = len(self._cmap_line_points)
        self.draw_line_status.set(f"{n} point(s). Add more, or finish.")
        self.canvas.draw_idle()

    def _add_coord_point(self):
        """Add a point from the X,Y entry fields (Coordinates mode)."""
        try:
            x = float(self._cmap_coord_x.get())
            y = float(self._cmap_coord_y.get())
        except ValueError:
            messagebox.showinfo("Info", "Please enter numeric X and Y values.")
            return
        self._cmap_line_points.append((x, y))
        pt, = self.ax.plot(x, y, 'ro', markersize=6, zorder=20)
        self._cmap_point_artists.append(pt)
        if len(self._cmap_line_points) >= 2:
            xs = [p[0] for p in self._cmap_line_points]
            ys = [p[1] for p in self._cmap_line_points]
            for a in self._cmap_line_artists:
                try: a.remove()
                except Exception: pass
            self._cmap_line_artists = []
            ln, = self.ax.plot(xs, ys, 'r-', linewidth=2, zorder=19)
            self._cmap_line_artists.append(ln)
        self.draw_line_status.set(f"{len(self._cmap_line_points)} point(s). Add more, or finish.")
        self.canvas.draw_idle()

    def _add_horizontal_line(self):
        """Create a horizontal line from the parameter panel."""
        try:
            y = float(self._cmap_h_y.get())
        except ValueError:
            messagebox.showinfo("Info", "Please enter a numeric Y value.")
            return
        xmin, xmax, _, _ = self._extent_or_axes_limits()
        try:
            x0 = float(self._cmap_h_xmin.get()) if self._cmap_h_xmin.get().strip() else xmin
        except ValueError:
            x0 = xmin
        try:
            x1 = float(self._cmap_h_xmax.get()) if self._cmap_h_xmax.get().strip() else xmax
        except ValueError:
            x1 = xmax
        try:
            w = float(self._cmap_hv_width.get())
            if w <= 0: w = 2.5
        except ValueError:
            w = 2.5
        self._add_cmap_line([(x0, y), (x1, y)], line_type='horizontal', width=w)

    def _add_vertical_line(self):
        """Create a vertical line from the parameter panel."""
        try:
            x = float(self._cmap_v_x.get())
        except ValueError:
            messagebox.showinfo("Info", "Please enter a numeric X value.")
            return
        _, _, ymin, ymax = self._extent_or_axes_limits()
        try:
            y0 = float(self._cmap_v_ymin.get()) if self._cmap_v_ymin.get().strip() else ymin
        except ValueError:
            y0 = ymin
        try:
            y1 = float(self._cmap_v_ymax.get()) if self._cmap_v_ymax.get().strip() else ymax
        except ValueError:
            y1 = ymax
        try:
            w = float(self._cmap_hv_width.get())
            if w <= 0: w = 2.5
        except ValueError:
            w = 2.5
        self._add_cmap_line([(x, y0), (x, y1)], line_type='vertical', width=w)

    def _add_cmap_line(self, points, line_type='free', color=None, name=None, width=None, linestyle=None):
        """Generic helper: add a completed line from an explicit list of points.

        Args:
            points: list of (x, y) tuples (>=2 points).
            line_type: 'free' | 'horizontal' | 'vertical' | 'coord'
            color, name, width, linestyle: optional overrides; otherwise auto-assigned.
        """
        if len(points) < 2:
            return
        # Ensure unique points (avoid degenerate duplicates)
        pts = [tuple(p) for p in points]

        line_color = color or self._cmap_default_colors[self._cmap_color_index % len(self._cmap_default_colors)]
        self._cmap_color_index += 1
        line_num = len(self._cmap_completed_lines) + 1
        line_name = name or f"Line {line_num}"
        line_width = width if width is not None else float(self._cmap_hv_width.get() or 2.5)
        line_style = linestyle or '-'

        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        persistent_line, = self.ax.plot(xs, ys, color=line_color, linestyle=line_style,
                                        linewidth=line_width, zorder=19)
        persistent_outline, = self.ax.plot(xs, ys, 'k-', linewidth=line_width + 1, zorder=18)
        persistent_dots, = self.ax.plot(xs, ys, 'o', color=line_color, markersize=5,
                                        zorder=20, markeredgecolor='k')

        profile_data = self._extract_line_profile(pts)

        self._cmap_completed_lines.append({
            'artists': [persistent_outline, persistent_line, persistent_dots],
            'points': pts,
            'color': line_color,
            'name': line_name,
            'profile_data': profile_data,
            'linestyle': line_style,
            'width': line_width,
            'type': line_type,
        })
        self.canvas.draw_idle()
        self._refresh_line_select_combo()
        self.draw_line_status.set(f"{line_name} added.")

    def _open_line_tools_dialog(self):
        """Open a dedicated window containing all line-drawing/profile controls.

        Keeps the main control panel uncluttered by moving the previously
        embedded line-drawing widgets into their own popup.
        """
        # Reuse an existing window if one is already open
        if self._line_tools_window is not None and self._line_tools_window.winfo_exists():
            self._line_tools_window.lift()
            self._line_tools_window.focus_force()
            return

        win = tk.Toplevel(self.root)
        win.title("🛠  Line Profile Tools")
        win.transient(self.root)
        # Size the popup relative to the screen and position it nicely
        w, h = self.get_dialog_size(0.34, 0.72, max_width=460, max_height=700,
                                     min_width=360, min_height=450)
        self._set_dialog_geometry(win, w, h, parent=self.root)
        self._line_tools_window = win

        # Frame to hold all controls
        top = ttk.Frame(win, padding=10)
        top.pack(fill='both', expand=True)

        # Header
        ttk.Label(top, text="Line Drawing & Profiles", font=('Arial', 11, 'bold')).pack(anchor='w', pady=(0, 5))

        # --- Status label (mirrors self.draw_line_status) ---
        self.draw_line_status = getattr(self, 'draw_line_status', None) or tk.StringVar(value="")
        status_lbl = ttk.Label(top, textvariable=self.draw_line_status, foreground='red',
                               font=('Arial', 9, 'italic'))
        status_lbl.pack(fill='x', pady=(0, 5))

        # --- Draw / Clear buttons ---
        cmap_line_frame = ttk.Frame(top)
        cmap_line_frame.pack(fill='x', pady=4)
        self.btn_draw_line = ttk.Button(cmap_line_frame, text="✏ Draw Line on Color Map",
                                        command=self.toggle_draw_line_mode)
        self.btn_draw_line.pack(side='left', expand=True, fill='x', padx=2)
        self.btn_clear_lines = ttk.Button(cmap_line_frame, text="✖ Clear All",
                                          command=self._clear_cmap_lines)
        self.btn_clear_lines.pack(side='left', expand=True, fill='x', padx=2)

        # --- Type + Profile X + Source selectors ---
        type_mode_frame = ttk.Frame(top)
        type_mode_frame.pack(fill='x', pady=4)
        ttk.Label(type_mode_frame, text="Type:").pack(side='left')
        type_combo = ttk.Combobox(type_mode_frame, textvariable=self._cmap_line_mode,
                                   values=["Freehand", "Horizontal", "Vertical", "Coordinates"],
                                   state='readonly', width=11)
        type_combo.pack(side='left', padx=3)
        type_combo.bind('<<ComboboxSelected>>', lambda e: self._on_line_mode_change())
        ttk.Label(type_mode_frame, text="X:").pack(side='left', padx=(6, 0))
        ttk.Combobox(type_mode_frame, textvariable=self._cmap_profile_xmode,
                      values=["distance", "position"], state='readonly', width=8).pack(side='left', padx=3)
        ttk.Label(type_mode_frame, text="Source:").pack(side='left', padx=(6, 0))
        src_combo = ttk.Combobox(type_mode_frame, textvariable=self._cmap_profile_source,
                                  values=["Raw - nearest point", "Raw - row/column",
                                          "Grid - nearest node", "Grid - bilinear"],
                                  state='readonly', width=16)
        src_combo.pack(side='left', padx=3)

        def _on_profile_source_change(_e=None):
            """Re-extract all completed line profiles with the new source."""
            for ld in self._cmap_completed_lines:
                ld['profile_data'] = self._extract_line_profile(ld['points'])
            self.draw_line_status.set(
                f"Profiles re-extracted (source: {self._cmap_profile_source.get()}).")
        src_combo.bind('<<ComboboxSelected>>', _on_profile_source_change)

        # --- Parameter panel (swaps based on selected line type) ---
        self._cmap_config_frame = ttk.LabelFrame(top, text="Line Parameters", padding=5)
        self._cmap_config_frame.pack(fill='x', pady=4)
        # Populate it now based on the current mode
        self._on_line_mode_change()

        # --- Show Profiles + Line Settings ---
        cmap_btn_frame2 = ttk.Frame(top)
        cmap_btn_frame2.pack(fill='x', pady=4)
        self.btn_show_profiles = ttk.Button(cmap_btn_frame2, text="📊 Show Profiles",
                                            command=self._show_all_profiles)
        self.btn_show_profiles.pack(side='left', expand=True, fill='x', padx=2)
        self.btn_line_colors = ttk.Button(cmap_btn_frame2, text="🎨 Line Settings",
                                          command=self._open_line_config_dialog)
        self.btn_line_colors.pack(side='left', expand=True, fill='x', padx=2)

        # --- Delete selected line ---
        del_frame = ttk.Frame(top)
        del_frame.pack(fill='x', pady=4)
        ttk.Label(del_frame, text="Delete:").pack(side='left')
        self._cmap_line_select = ttk.Combobox(del_frame, state='readonly', width=18)
        self._cmap_line_select.pack(side='left', padx=4)
        ttk.Button(del_frame, text="🗑 Delete", command=self._delete_selected_line).pack(side='left', padx=2)

        # Refresh the delete combobox with any pre-existing lines
        self._refresh_line_select_combo()

        # Close handler: stop drawing mode if active and clear the reference
        def _on_close():
            if self._cmap_draw_mode:
                self.toggle_draw_line_mode(force_disconnect=True)
            self._line_tools_window = None
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", _on_close)

    def toggle_draw_line_mode(self, force_disconnect=False):
        """Toggle line drawing (click) mode on the color map.

        Only used by click-based modes (Freehand, Coordinates). Horizontal/Vertical
        lines are added via the parameter panel buttons.
        """
        if force_disconnect:
            # Force disable drawing mode and disconnect events
            self._cmap_draw_mode = False
            self.btn_draw_line.config(text="✏ Draw Line on Color Map")
            self.draw_line_status.set("")
            if self._cmap_mouse_press_cid is not None:
                self.canvas.mpl_disconnect(self._cmap_mouse_press_cid)
                self._cmap_mouse_press_cid = None
            if self._cmap_mouse_move_cid is not None:
                self.canvas.mpl_disconnect(self._cmap_mouse_move_cid)
                self._cmap_mouse_move_cid = None
            # Remove preview line if exists
            if self._cmap_preview_line is not None:
                try:
                    self._cmap_preview_line.remove()
                except:
                    pass
                self._cmap_preview_line = None
            # Clean up temporary artists
            for a in self._cmap_line_artists:
                try: a.remove()
                except: pass
            self._cmap_line_artists = []
            for a in self._cmap_point_artists:
                try: a.remove()
                except: pass
            self._cmap_point_artists = []
            self._cmap_line_points = []
            return

        ptype = self.plot_type.get()
        if ptype != "Color Map":
            messagebox.showinfo("Info", "Line drawing is only available for Color Map plots.")
            return
        if self._cmap_extent is None:
            messagebox.showinfo("Info", "Please create a Color Map first (load data & plot).")
            return

        mode = self._cmap_line_mode.get()
        # Horizontal/Vertical don't use click interaction
        if mode in ("Horizontal", "Vertical"):
            messagebox.showinfo("Info",
                f"{mode} lines are added from the 'Line Parameters' panel below.\n"
                f"Set the values and press the ➕ Add button.")
            return

        self._cmap_draw_mode = not self._cmap_draw_mode

        if self._cmap_draw_mode:
            self.btn_draw_line.config(text="🔴 Drawing... (click to stop)")
            self.draw_line_status.set("Click on plot to add points. Double-click to finish.")
            self._cmap_line_points = []
            # Connect mouse events
            self._cmap_mouse_press_cid = self.canvas.mpl_connect('button_press_event', self._on_cmap_mouse_press)
            self._cmap_mouse_move_cid = self.canvas.mpl_connect('motion_notify_event', self._on_cmap_mouse_move)
        else:
            self.btn_draw_line.config(text="✏ Draw Line on Color Map")
            self.draw_line_status.set("")
            # Disconnect mouse events
            if self._cmap_mouse_press_cid is not None:
                self.canvas.mpl_disconnect(self._cmap_mouse_press_cid)
                self._cmap_mouse_press_cid = None
            if self._cmap_mouse_move_cid is not None:
                self.canvas.mpl_disconnect(self._cmap_mouse_move_cid)
                self._cmap_mouse_move_cid = None
            # Remove preview line if exists
            if self._cmap_preview_line is not None:
                try:
                    self._cmap_preview_line.remove()
                except:
                    pass
                self._cmap_preview_line = None
                self.canvas.draw_idle()
    
    def _on_cmap_mouse_press(self, event):
        """Handle mouse clicks during line drawing mode."""
        if not self._cmap_draw_mode or event.inaxes != self.ax:
            return
        
        if event.button == 1 and event.dblclick:  # Double-click: finish line
            if len(self._cmap_line_points) >= 2:
                self._finish_cmap_line()
            else:
                # Not enough points, just cancel
                self._cmap_line_points = []
                # Remove temporary artists
                for a in self._cmap_point_artists:
                    try: a.remove()
                    except: pass
                self._cmap_point_artists = []
                if self._cmap_preview_line:
                    try: self._cmap_preview_line.remove()
                    except: pass
                    self._cmap_preview_line = None
                self.canvas.draw_idle()
                self.draw_line_status.set("Need at least 2 points. Click to add points.")
            return
        
        if event.button != 1 or event.dblclick:  # Only single left-click adds points
            return
        
        # Add point
        x, y = event.xdata, event.ydata
        self._cmap_line_points.append((x, y))
        
        # Draw point marker
        pt, = self.ax.plot(x, y, 'ro', markersize=6, zorder=20)
        self._cmap_point_artists.append(pt)
        
        # If we have 2+ points, draw the line segments
        if len(self._cmap_line_points) >= 2:
            xs = [p[0] for p in self._cmap_line_points]
            ys = [p[1] for p in self._cmap_line_points]
            # Remove old line artists for this drawing session (but keep points)
            for a in self._cmap_line_artists:
                try: a.remove()
                except: pass
            self._cmap_line_artists = []
            ln, = self.ax.plot(xs, ys, 'r-', linewidth=2, zorder=19)
            self._cmap_line_artists.append(ln)
        
        n = len(self._cmap_line_points)
        self.draw_line_status.set(f"{n} point(s). Left-click to add more, double-click to finish.")
        self.canvas.draw_idle()
    
    def _on_cmap_mouse_move(self, event):
        """Handle mouse movement for preview line while drawing."""
        if not self._cmap_draw_mode or event.inaxes != self.ax or len(self._cmap_line_points) == 0:
            return
        
        # Remove old preview line
        if self._cmap_preview_line is not None:
            try:
                self._cmap_preview_line.remove()
            except:
                pass
            self._cmap_preview_line = None
        
        # Draw preview line from last point to current mouse position
        last_x, last_y = self._cmap_line_points[-1]
        self._cmap_preview_line, = self.ax.plot(
            [last_x, event.xdata], [last_y, event.ydata],
            'r--', linewidth=1.5, alpha=0.6, zorder=18
        )
        self.canvas.draw_idle()
    
    def _finish_cmap_line(self):
        """Finish the current line, extract data, and show popup."""
        # Finalize the line: make it solid and persistent
        points = list(self._cmap_line_points)
        
        # Clean up temporary drawing artists
        for a in self._cmap_point_artists:
            try: a.remove()
            except: pass
        self._cmap_point_artists = []
        for a in self._cmap_line_artists:
            try: a.remove()
            except: pass
        self._cmap_line_artists = []
        if self._cmap_preview_line:
            try: self._cmap_preview_line.remove()
            except: pass
            self._cmap_preview_line = None

        if len(points) < 2:
            self._cmap_line_points = []
            self.draw_line_status.set("Need at least 2 points.")
            return

        # Determine line type from current mode
        mode = self._cmap_line_mode.get()
        line_type = 'coord' if mode == "Coordinates" else 'free'
        try:
            line_width = float(self._cmap_hv_width.get())
            if line_width <= 0:
                line_width = 2.5
        except ValueError:
            line_width = 2.5

        # Add via generic helper (handles color, name, profile extraction, combo refresh)
        self._add_cmap_line(points, line_type=line_type, width=line_width)
        self._cmap_line_points = []

        # Show combined popup with all lines
        self._show_all_profiles()

        line_name = self._cmap_completed_lines[-1].get('name', 'Line') if self._cmap_completed_lines else 'Line'
        self.draw_line_status.set(f"{line_name} completed! Click to draw another, or stop drawing.")
    
    def _profile_sample_positions(self, points, dense=False):
        """Dense sample positions along a polyline. Returns (X, Y, D) arrays
        where D is cumulative arc length along the drawn line.

        dense=False (raw sampling): pace the sampling by the data pitch
        ACROSS the line — a vertical line in a dense-x / sparse-y sweep map
        gets one sample per row instead of hundreds of duplicates.
        dense=True (grid sampling): keep the legacy density floor so the
        interpolated grid is smoothly sampled.
        """
        xmin, xmax, ymin, ymax = self._cmap_extent
        span = max(xmax - xmin, ymax - ymin) or 1.0
        base_step = span / 500.0  # legacy density (lower bound)
        px_pitch, py_pitch = getattr(self, '_cmap_pitch', None) or (None, None)

        def _seg_step(seg_len, dx, dy):
            # Pitch-paced candidates (one sample per data row/column crossed)
            cands = []
            try:
                ax = abs(dx) / seg_len  # |cos| of segment direction
                ay = abs(dy) / seg_len
                if px_pitch is not None and np.isfinite(px_pitch) and px_pitch > 0 and ax > 1e-12:
                    cands.append(px_pitch / ax)
                if py_pitch is not None and np.isfinite(py_pitch) and py_pitch > 0 and ay > 1e-12:
                    cands.append(py_pitch / ay)
            except Exception:
                pass
            if dense:
                # Grid sampling: never coarser than the legacy density floor.
                cands.append(base_step)
            if cands:
                return min(cands)
            # No pitch info for this direction — fall back to true NN spacing,
            # then coordinate diffs (which collapse on jittered scans).
            nn = getattr(self, '_cmap_raw_step', None)
            if nn is not None and np.isfinite(nn) and nn > 0:
                return nn
            raw_step = 2.0 * min(self._cmap_raw_tol_x, self._cmap_raw_tol_y)
            if np.isfinite(raw_step) and raw_step > 0:
                return raw_step
            return base_step

        # ponytail: hard sample cap (per segment) bounds memory/CPU on huge
        # scans; raise it if profiles of >100k-pt segments ever needed.
        def _n_for(seg_len, dx=0.0, dy=1.0):
            return min(max(int(np.ceil(seg_len / _seg_step(seg_len, dx, dy))), 10), 100000)

        segs = []
        cumulative_distance = 0.0
        for i in range(len(points) - 1):
            x0, y0 = points[i]
            x1, y1 = points[i + 1]
            seg_len = float(np.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2))
            n_samples = _n_for(seg_len, x1 - x0, y1 - y0)
            t = np.arange(n_samples) / n_samples
            sx = x0 + t * (x1 - x0)
            sy = y0 + t * (y1 - y0)
            d = cumulative_distance + np.sqrt((sx - x0) ** 2 + (sy - y0) ** 2)
            segs.append((sx, sy, d))
            cumulative_distance += seg_len
        lx, ly = points[-1]
        segs.append((np.array([lx]), np.array([ly]),
                     np.array([cumulative_distance])))
        return (np.concatenate([s[0] for s in segs]),
                np.concatenate([s[1] for s in segs]),
                np.concatenate([s[2] for s in segs]))

    def _extract_profile_nearest(self, points):
        """Raw mode: sample the KD-tree-nearest measured data point at each
        position along the drawn line. No interpolation, no averaging.
        Per-file KD-trees with PER-FILE tolerances — maps with different
        resolutions each accept samples by their own point spacing, and the
        closest accepted point wins. Returns None when no raw data exists."""
        trees = getattr(self, '_cmap_raw_kdtrees', None)
        if trees:
            X, Y, D = self._profile_sample_positions(points)
            z = np.full(X.shape, np.nan)
            best = np.full(X.shape, np.inf)
            for tree, tol_f, tx, ty, px, py, Xf, Yf, Zf in trees:
                if tree is None:
                    continue
                dist, idx = tree.query(np.column_stack((X, Y)), k=1)
                acc = (dist <= tol_f) & (dist < best)
                if np.any(acc):
                    z[acc] = Zf[idx[acc]]
                    best[acc] = dist[acc]
            return {'x': X, 'y': Y, 'z': z, 'distance': D}
        # Legacy fallback: single pooled tree (old sessions)
        raw = self._cmap_raw_xyz
        tree = self._cmap_kdtree
        if raw is None or tree is None:
            return None
        X, Y, D = self._profile_sample_positions(points)
        dist, idx = tree.query(np.column_stack((X, Y)), k=1)
        RX, RY, RZ = raw
        z = np.where(dist <= self._cmap_raw_tol, RZ[idx], np.nan)
        return {'x': X, 'y': Y, 'z': z, 'distance': D}

    @staticmethod
    def _rowcol_match(Xf, Yf, Zf, tol_x, tol_y, points):
        """Match a horizontal/vertical line against ONE file's measured points.
        Returns (coord, z, is_horizontal) sorted by coordinate, or None."""
        x0, y0 = points[0]
        x1, y1 = points[-1]
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        horizontal = dy <= 1e-9 * max(dx, 1.0)
        vertical = dx <= 1e-9 * max(dy, 1.0)
        if horizontal:
            m = np.abs(Yf - y0) <= tol_y
        elif vertical:
            m = np.abs(Xf - x0) <= tol_x
        else:
            return None
        if not np.any(m):
            return None
        xs, ys, zs = Xf[m], Yf[m], Zf[m]
        if horizontal:
            order = np.argsort(xs)
            return xs[order], zs[order], True
        order = np.argsort(ys)
        return ys[order], zs[order], False

    def _extract_profile_rowcol(self, points):
        """Raw mode for Horizontal/Vertical lines: take the actual measured
        sweep row/column nearest the line — bit-for-bit the single-line data.
        Per-file matching with per-file tolerances (mixed-resolution maps each
        match by their own spacing), results merged and sorted.
        Returns None for non-H/V lines or when no points lie near the line."""
        trees = getattr(self, '_cmap_raw_kdtrees', None)
        if trees:
            coord_parts, z_parts, horiz = [], [], None
            for tree, tol_f, tx, ty, px, py, Xf, Yf, Zf in trees:
                # Match tolerance: grid-based half spacing, widened to half the
                # robust pitch when coordinates jitter (grid diff collapses).
                mtx = tx if px is None or not np.isfinite(px) else max(tx, 0.5 * px)
                mty = ty if py is None or not np.isfinite(py) else max(ty, 0.5 * py)
                res = self._rowcol_match(Xf, Yf, Zf, mtx, mty, points)
                if res is None:
                    continue
                c, z, h = res
                horiz = h
                coord_parts.append(c)
                z_parts.append(z)
            if not coord_parts:
                return None
            coord = np.concatenate(coord_parts)
            zs = np.concatenate(z_parts)
            order = np.argsort(coord)
            coord, zs = coord[order], zs[order]
            x0, y0 = points[0]
            x1, y1 = points[-1]
            if horiz:
                xs, ys = coord, np.full(coord.shape, y0)
            else:
                xs, ys = np.full(coord.shape, x0), coord
            dist = np.concatenate(([0.0], np.cumsum(np.abs(np.diff(coord)))))
            return {'x': xs, 'y': ys, 'z': zs, 'distance': dist}
        # Legacy fallback: single pooled dataset (old sessions)
        raw = self._cmap_raw_xyz
        if raw is None:
            return None
        RX, RY, RZ = raw
        res = self._rowcol_match(RX, RY, RZ, self._cmap_raw_tol_x, self._cmap_raw_tol_y, points)
        if res is None:
            return None
        coord, zs, horiz = res
        x0, y0 = points[0]
        x1, y1 = points[-1]
        if horiz:
            xs, ys = coord, np.full(coord.shape, y0)
        else:
            xs, ys = np.full(coord.shape, x0), coord
        dist = np.concatenate(([0.0], np.cumsum(np.abs(np.diff(coord)))))
        return {'x': xs, 'y': ys, 'z': zs, 'distance': dist}

    def _extract_line_profile(self, points):
        """Extract Z values along a polyline path on the color map.

        Dispatches on self._cmap_profile_source:
        - "Raw - nearest point": exact measured values via KD-tree (default)
        - "Raw - row/column": measured sweep row/column for H/V lines
        - "Grid - nearest node": zi node snap, no bilinear averaging
        - "Grid - bilinear": interpolated grid, bilinear (original behavior)
        Raw modes fall back to grid sampling when raw data is unavailable.

        Returns a dict of numpy arrays with keys: x, y, z, distance.
        """
        empty = {'x': np.array([]), 'y': np.array([]),
                 'z': np.array([]), 'distance': np.array([])}
        if self._cmap_extent is None:
            return empty
        if len(points) < 2:
            return empty

        source = self._cmap_profile_source.get()
        if source == "Raw - row/column":
            res = self._extract_profile_rowcol(points)
            if res is not None:
                return res
            source = "Raw - nearest point"   # not a clean H/V line
        if source == "Raw - nearest point":
            res = self._extract_profile_nearest(points)
            if res is not None:
                return res
            source = "Grid - bilinear"       # raw data unavailable

        if self._cmap_zi_data is None:
            # Multi-file map: no single interpolated grid — grid-based
            # sampling unavailable; raw nearest-point works on the
            # concatenated measured data.
            res = self._extract_profile_nearest(points)
            return res if res is not None else empty

        X, Y, D = self._profile_sample_positions(points, dense=True)
        zi = self._cmap_zi_data
        xmin, xmax, ymin, ymax = self._cmap_extent
        ny, nx = zi.shape

        mesh = getattr(self, '_cmap_zi_mesh', None)
        if mesh is not None and len(mesh[0]) == nx and len(mesh[1]) == ny:
            # Unevenly spaced grid: map positions through the real node
            # coordinates (a linear min..max mapping puts samples on the
            # wrong nodes wherever the step width changes).
            px = np.interp(X, mesh[0], np.arange(nx), left=-1.0, right=float(nx))
            py = np.interp(Y, mesh[1], np.arange(ny), left=-1.0, right=float(ny))
        else:
            px = (X - xmin) / (xmax - xmin) * (nx - 1)
            py = (Y - ymin) / (ymax - ymin) * (ny - 1)

        if source == "Grid - nearest node":
            pxn = np.rint(px).astype(int)
            pyn = np.rint(py).astype(int)
            valid = (pxn >= 0) & (pxn < nx) & (pyn >= 0) & (pyn < ny)
            z = np.full(X.shape, np.nan)
            if np.any(valid):
                z[valid] = zi[pyn[valid], pxn[valid]]
            return {'x': X, 'y': Y, 'z': z, 'distance': D}

        # Grid - bilinear (vectorized)
        # A sample exactly on the last node uses the last cell with weight 1
        # (it used to fall outside the grid and come back empty).
        px0 = np.clip(np.floor(px), 0, max(nx - 2, 0)).astype(int)
        py0 = np.clip(np.floor(py), 0, max(ny - 2, 0)).astype(int)
        px1 = np.minimum(px0 + 1, nx - 1)
        py1 = np.minimum(py0 + 1, ny - 1)
        fx = px - px0
        fy = py - py0
        eps = 1e-9
        valid = (px >= -eps) & (px <= nx - 1 + eps) & (py >= -eps) & (py <= ny - 1 + eps)
        z = np.full(X.shape, np.nan)
        if np.any(valid):
            i0, i1 = py0[valid], py1[valid]
            j0, j1 = px0[valid], px1[valid]
            zf, yf_ = fx[valid], fy[valid]
            z[valid] = (zi[i0, j0] * (1 - zf) * (1 - yf_) +
                        zi[i0, j1] * zf * (1 - yf_) +
                        zi[i1, j0] * (1 - zf) * yf_ +
                        zi[i1, j1] * zf * yf_)

        return {'x': X, 'y': Y, 'z': z, 'distance': D}
    
    def _show_line_profile_popup(self, profile_data):
        """Show a popup window with the line profile plot and export option."""
        if not profile_data:
            messagebox.showinfo("Info", "No data extracted along the line.")
            return
        
        # Create popup window
        popup = tk.Toplevel(self.root)
        popup.title("Line Profile — Extracted Data")
        popup.geometry("750x550")
        popup.transient(self.root)
        
        # Create matplotlib figure for the profile plot
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg as CanvasTkAgg
        fig_profile = Figure(figsize=(7, 4), dpi=100)
        ax_profile = fig_profile.add_subplot(111)
        
        distances = profile_data['distance']
        z_vals = profile_data['z']
        
        ax_profile.plot(distances, z_vals, 'b-', linewidth=1.5)
        ax_profile.set_xlabel("Distance along line", fontsize=11)
        ax_profile.set_ylabel(self.v_zlabel.get() or self.z_combo.get() or "Z Value", fontsize=11)
        ax_profile.set_title("Line Profile (Z vs Distance)", fontsize=13, fontweight='bold')
        ax_profile.grid(True, alpha=0.3)
        fig_profile.tight_layout()
        
        # Embed in popup
        canvas_profile = CanvasTkAgg(fig_profile, master=popup)
        canvas_profile.draw()
        canvas_profile.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Info label
        n_pts = len(z_vals)
        info_frame = ttk.Frame(popup)
        info_frame.pack(fill='x', padx=10, pady=2)
        ttk.Label(info_frame, text=f"Sampled {n_pts} points along the line", 
                  font=('Arial', 9), foreground='gray').pack(side='left')
        
        # Button frame
        btn_frame = ttk.Frame(popup)
        btn_frame.pack(fill='x', padx=10, pady=5)
        
        def export_csv():
            filepath = filedialog.asksaveasfilename(
                parent=popup,
                defaultextension=".csv",
                filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")],
                title="Export Line Profile Data"
            )
            if not filepath:
                return
            try:
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write("Distance,X,Y,Z\n")
                    for dd, xx, yy, zz in zip(profile_data['distance'], profile_data['x'],
                                              profile_data['y'], profile_data['z']):
                        f.write(f"{dd:.6g},{xx:.6g},{yy:.6g},{zz:.6g}\n")
                messagebox.showinfo("Exported", f"Data exported to:\n{filepath}", parent=popup)
            except Exception as e:
                messagebox.showerror("Export Error", str(e), parent=popup)
        
        def export_plot():
            filepath = filedialog.asksaveasfilename(
                parent=popup,
                defaultextension=".svg",
                filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")],
                title="Export Profile Plot"
            )
            if filepath:
                try:
                    fig_profile.savefig(filepath, dpi=300, bbox_inches='tight')
                    messagebox.showinfo("Exported", f"Plot saved to:\n{filepath}", parent=popup)
                except Exception as e:
                    messagebox.showerror("Error", str(e), parent=popup)
        
        ttk.Button(btn_frame, text="📊 Export Data to CSV", command=export_csv).pack(side='left', expand=True, fill='x', padx=3)
        ttk.Button(btn_frame, text="🖼 Export Profile Plot", command=export_plot).pack(side='left', expand=True, fill='x', padx=3)
        ttk.Button(btn_frame, text="Close", command=popup.destroy).pack(side='left', expand=True, fill='x', padx=3)
    
    def _redraw_cmap_lines(self, reextract=True):
        """Redraw persistent line artists on the color map after update_plot.

        Also re-extracts the Z profile for each line, because the interpolated
        color-map data (`_cmap_zi_data`/`_cmap_extent`) is regenerated whenever
        the user presses Update Plot, so previously cached profiles would be stale.
        Pass ``reextract=False`` when the interpolated grid was served from the
        cache (cosmetic-only update) — the stored profiles are still valid.
        """
        if not hasattr(self, '_cmap_completed_lines'):
            return
        for line_data in self._cmap_completed_lines:
            points = line_data['points']
            if not points or len(points) < 2:
                continue
            # Re-extract the profile using the freshly interpolated color-map data
            if reextract:
                line_data['profile_data'] = self._extract_line_profile(points)
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            color = line_data.get('color', 'white')
            ls = line_data.get('linestyle', '-')
            lw = line_data.get('width', 2.5)
            persistent_line, = self.ax.plot(xs, ys, color=color, linestyle=ls, linewidth=lw, zorder=19)
            persistent_outline, = self.ax.plot(xs, ys, 'k-', linewidth=lw + 1, zorder=18)
            persistent_dots, = self.ax.plot(xs, ys, 'o', color=color, markersize=5, zorder=20, markeredgecolor='k')
            line_data['artists'] = [persistent_outline, persistent_line, persistent_dots]
    
    def _profile_xvalues(self, line_data):
        """Return the x-axis values for a line's profile based on Profile X mode.

        - 'distance' (default): arc length along the line.
        - 'position': for horizontal lines use X, for vertical lines use Y,
          and for free/coord lines fall back to X.
        """
        profile = line_data.get('profile_data') or {}
        mode = self._cmap_profile_xmode.get()
        ltype = line_data.get('type', 'free')
        if mode == 'position':
            if ltype == 'vertical':
                return profile.get('y', [])
            # horizontal, free, coord → use X
            return profile.get('x', [])
        return profile.get('distance', [])

    def _show_all_profiles(self):
        """Show a popup with all line profiles overlaid, with interactive legend.

        The profile plot is fully editable via the "🎨 Format Profile" button
        (labels, ranges, ticks, fonts, grid, legend) using local Tk variables
        scoped to this popup — they do NOT affect the main window's settings.
        """
        if not self._cmap_completed_lines:
            messagebox.showinfo("Info", "No lines drawn yet. Draw a line on the color map first.")
            return

        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg as CanvasTkAgg

        use_position = self._cmap_profile_xmode.get() == "position"

        popup = tk.Toplevel(self.root)
        popup.title("Line Profiles — All Lines")
        popup.geometry("900x650")
        popup.transient(self.root)

        # --- Profile format state: LOCAL Tk variables (do not touch self.*) ---
        # Full parity with the main plot's axis options: log scales, notation,
        # decimals, tick direction/length/visibility, colors, backgrounds,
        # axis breaks, custom label positions and rotations.
        pfs = {
            'title': tk.StringVar(value="Line Profiles (Z vs Distance)" if not use_position
                                  else "Line Profiles (Z vs Position)"),
            'xlabel': tk.StringVar(value="Distance along line" if not use_position
                                  else "Position along line (X / Y)"),
            'ylabel': tk.StringVar(value=self.v_zlabel.get() or self.z_combo.get() or "Z Value"),
            'show_legend': tk.BooleanVar(value=True),
            'x_min': tk.StringVar(), 'x_max': tk.StringVar(),
            'y_min': tk.StringVar(), 'y_max': tk.StringVar(),
            'x_maj': tk.StringVar(), 'y_maj': tk.StringVar(),
            'x_min_div': tk.StringVar(), 'y_min_div': tk.StringVar(),
            'x_dec': tk.StringVar(), 'y_dec': tk.StringVar(),
            'x_not': tk.StringVar(value="Scientific"),
            'y_not': tk.StringVar(value="Scientific"),
            'x_log': tk.BooleanVar(value=False),
            'y_log': tk.BooleanVar(value=False),
            'x_tick_pad': tk.StringVar(value="3.5"),
            'y_tick_pad': tk.StringVar(value="3.5"),
            'tick_dir_x': tk.StringVar(value="out"),
            'tick_dir_y': tk.StringVar(value="out"),
            'minor_tick_dir_x': tk.StringVar(value="out"),
            'minor_tick_dir_y': tk.StringVar(value="out"),
            'major_tick_length': tk.StringVar(value="4.0"),
            'minor_tick_length': tk.StringVar(value="2.0"),
            'x_tick_bottom': tk.BooleanVar(value=True),
            'x_tick_top': tk.BooleanVar(value=False),
            'y_tick_left': tk.BooleanVar(value=True),
            'y_tick_right': tk.BooleanVar(value=False),
            'x_break_start': tk.StringVar(), 'x_break_end': tk.StringVar(),
            'y_break_start': tk.StringVar(), 'y_break_end': tk.StringVar(),
            'use_custom_pos': tk.BooleanVar(value=False),
            'title_x': tk.StringVar(value="0.5"), 'title_y': tk.StringVar(value="0.98"),
            'xlabel_x': tk.StringVar(value="0.5"), 'xlabel_y': tk.StringVar(value="0.04"),
            'ylabel_x': tk.StringVar(value="0.04"), 'ylabel_y': tk.StringVar(value="0.5"),
            'use_rotation': tk.BooleanVar(value=False),
            'title_rot': tk.StringVar(value="0"),
            'xlabel_rot': tk.StringVar(value="0"),
            'ylabel_rot': tk.StringVar(value="90"),
            'font_fam': tk.StringVar(value="Arial"),
            't_size': tk.StringVar(value="13"),
            'l_size': tk.StringVar(value="11"),
            'tick_size': tk.StringVar(value="10"),
            'leg_size': tk.StringVar(value="10"),
            'title_color': 'black',
            'xlabel_color': 'black',
            'ylabel_color': 'black',
            'xtick_color': 'black',
            'ytick_color': 'black',
            'plot_bg_color': 'white',
            'fig_bg_color': 'white',
            'plot_bg_alpha': tk.StringVar(value="1.0"),
            'fig_bg_alpha': tk.StringVar(value="1.0"),
            'legend_fill_color': 'white',
            'legend_frame_color': 'black',
            'legend_fill_alpha': tk.StringVar(value="1.0"),
            'legend_draggable': tk.BooleanVar(value=False),
            'show_major_grid': tk.BooleanVar(value=True),
            'show_minor_grid': tk.BooleanVar(value=False),
            'grid_alpha': tk.StringVar(value="0.3"),
            'grid_ls': tk.StringVar(value="-"),
            'grid_lw': tk.StringVar(value="0.5"),
            'legend_cols': tk.StringVar(value="1"),
            'legend_pos': tk.StringVar(value="Best"),
        }

        fig_profile = Figure(figsize=(8, 4.5), dpi=100)
        ax_profile = fig_profile.add_subplot(111)
        canvas_profile = CanvasTkAgg(fig_profile, master=popup)

        plotted_lines = []
        plotted_labels = []

        def _fval(var, default=None):
            try:
                v = var.get().strip()
                return float(v) if v else default
            except Exception:
                return default

        def redraw_profile():
            """Re-render the profile axes from the local pfs settings + line data."""
            ax_profile.clear()
            plotted_lines.clear()
            plotted_labels.clear()
            # Remove any figure-level texts from a previous custom-position draw
            for t in list(fig_profile.texts):
                try:
                    t.remove()
                except Exception:
                    pass

            # --- Axis breaks (same machinery as the main plot) ---
            x_breaks = self._parse_breaks([(pfs['x_break_start'], pfs['x_break_end'])])
            y_breaks = self._parse_breaks([(pfs['y_break_start'], pfs['y_break_end'])])
            has_xb = bool(x_breaks)
            has_yb = bool(y_breaks)

            for line_data in self._cmap_completed_lines:
                profile = line_data.get('profile_data')
                if profile is None or len(profile.get('z', ())) == 0:
                    continue
                x_vals = np.asarray(self._profile_xvalues(line_data), dtype=float)
                z_vals = np.asarray(profile['z'], dtype=float)
                if has_xb:
                    x_vals = self._transform_data(x_vals, x_breaks)
                if has_yb:
                    z_vals = self._transform_data(z_vals, y_breaks)
                color = line_data.get('color', 'blue')
                name = line_data.get('name', 'Line')
                ls = line_data.get('linestyle', '-')
                lw = line_data.get('width', 1.5)
                ln, = ax_profile.plot(x_vals, z_vals, color=color, linestyle=ls,
                                      linewidth=lw, label=name)
                plotted_lines.append(ln)
                plotted_labels.append(name)

            font = pfs['font_fam'].get()
            t_sz = _fval(pfs['t_size'], 13)
            l_sz = _fval(pfs['l_size'], 11)
            tick_sz = _fval(pfs['tick_size'], 10)
            leg_sz = _fval(pfs['leg_size'], 10)

            # Log scales (set before locators / ranges)
            if pfs['x_log'].get():
                ax_profile.set_xscale('log')
            if pfs['y_log'].get():
                ax_profile.set_yscale('log')

            # Label rotations (like the main plot's custom rotation)
            use_rot = pfs['use_rotation'].get()
            title_rot = _fval(pfs['title_rot'], 0.0) if use_rot else 0
            xlabel_rot = _fval(pfs['xlabel_rot'], 0.0) if use_rot else 0
            ylabel_rot = _fval(pfs['ylabel_rot'], 90.0) if use_rot else 90

            title_text = ax_profile.set_title(pfs['title'].get(), fontsize=t_sz, fontweight='bold',
                                              fontname=font, color=pfs['title_color'], rotation=title_rot)
            xlabel_text = ax_profile.set_xlabel(pfs['xlabel'].get(), fontsize=l_sz, fontname=font,
                                                color=pfs['xlabel_color'], rotation=xlabel_rot)
            ylabel_text = ax_profile.set_ylabel(pfs['ylabel'].get(), fontsize=l_sz, fontname=font,
                                                color=pfs['ylabel_color'], rotation=ylabel_rot)

            # --- Tick appearance: direction, length, pad, colors, sides ---
            maj_len = _fval(pfs['major_tick_length'], 4.0)
            min_len = _fval(pfs['minor_tick_length'], 2.0)
            for axis_char, dir_var, mdir_var, pad_var, col_key, side_a, side_b in (
                    ('x', pfs['tick_dir_x'], pfs['minor_tick_dir_x'], pfs['x_tick_pad'],
                     'xtick_color', pfs['x_tick_bottom'], pfs['x_tick_top']),
                    ('y', pfs['tick_dir_y'], pfs['minor_tick_dir_y'], pfs['y_tick_pad'],
                     'ytick_color', pfs['y_tick_left'], pfs['y_tick_right'])):
                d_ = dir_var.get()
                tick_col = pfs[col_key]
                kw = dict(direction=d_ if d_ != "none" else "out",
                          length=0 if d_ == "none" else maj_len,
                          labelsize=tick_sz, pad=_fval(pad_var, 3.5),
                          labelcolor=tick_col, color=tick_col)
                if axis_char == 'x':
                    kw.update(bottom=side_a.get(), top=side_b.get())
                else:
                    kw.update(left=side_a.get(), right=side_b.get())
                ax_profile.tick_params(axis=axis_char, **kw)
                m_ = mdir_var.get()
                ax_profile.tick_params(axis=axis_char, which='minor',
                                       direction=m_ if m_ != "none" else "out",
                                       length=0 if m_ == "none" else min_len,
                                       labelcolor=tick_col, color=tick_col)

            # --- Notation + decimals (skipped on log scale / axis breaks) ---
            def apply_notation(char, mode, dec_var, has_brk):
                log_on = pfs['x_log'].get() if char == 'x' else pfs['y_log'].get()
                if log_on or has_brk:
                    return
                try:
                    s = dec_var.get().strip()
                    dec = int(s) if s else None
                except (ValueError, TypeError):
                    dec = None
                if dec is not None:
                    (ax_profile.xaxis if char == 'x' else ax_profile.yaxis).set_major_formatter(
                        ticker.FormatStrFormatter(f'%.{dec}f'))
                elif mode == "Scientific":
                    ax_profile.ticklabel_format(axis=char, style='sci', scilimits=(-2, 2), useMathText=True)
                elif mode == "Plain":
                    ax_profile.ticklabel_format(axis=char, style='plain', useOffset=False)
                elif mode == "Engineering":
                    (ax_profile.xaxis if char == 'x' else ax_profile.yaxis).set_major_formatter(ticker.EngFormatter())
            apply_notation('x', pfs['x_not'].get(), pfs['x_dec'], has_xb)
            apply_notation('y', pfs['y_not'].get(), pfs['y_dec'], has_yb)

            # Ranges (limits transformed through breaks, like the main plot)
            xmin = _fval(pfs['x_min'])
            xmax = _fval(pfs['x_max'])
            ymin = _fval(pfs['y_min'])
            ymax = _fval(pfs['y_max'])
            if xmin is not None:
                ax_profile.set_xlim(left=self._transform_data(np.array([xmin]), x_breaks)[0] if has_xb else xmin)
            if xmax is not None:
                ax_profile.set_xlim(right=self._transform_data(np.array([xmax]), x_breaks)[0] if has_xb else xmax)
            if ymin is not None:
                ax_profile.set_ylim(bottom=self._transform_data(np.array([ymin]), y_breaks)[0] if has_yb else ymin)
            if ymax is not None:
                ax_profile.set_ylim(top=self._transform_data(np.array([ymax]), y_breaks)[0] if has_yb else ymax)

            # Major tick step
            x_maj = _fval(pfs['x_maj'])
            y_maj = _fval(pfs['y_maj'])
            if x_maj and x_maj > 0:
                ax_profile.xaxis.set_major_locator(ticker.MultipleLocator(x_maj))
            if y_maj and y_maj > 0:
                ax_profile.yaxis.set_major_locator(ticker.MultipleLocator(y_maj))

            # Minor divisions
            try:
                x_md = int(float(pfs['x_min_div'].get()))
            except Exception:
                x_md = 0
            try:
                y_md = int(float(pfs['y_min_div'].get()))
            except Exception:
                y_md = 0
            if x_md > 1:
                ax_profile.xaxis.set_minor_locator(ticker.AutoMinorLocator(x_md))
            if y_md > 1:
                ax_profile.yaxis.set_minor_locator(ticker.AutoMinorLocator(y_md))

            # --- Axis break formatters + indicators (after other formatters) ---
            if has_xb:
                ax_profile.xaxis.set_major_formatter(ticker.FuncFormatter(
                    self._make_break_formatter(x_breaks)))
                self._draw_break_indicators(ax_profile, [(s, s) for s, e in x_breaks], axis='x')
            if has_yb:
                ax_profile.yaxis.set_major_formatter(ticker.FuncFormatter(
                    self._make_break_formatter(y_breaks)))
                self._draw_break_indicators(ax_profile, [(s, s) for s, e in y_breaks], axis='y')

            # --- Backgrounds + alpha ---
            ax_profile.set_facecolor(pfs['plot_bg_color'])
            try:
                pa = _fval(pfs['plot_bg_alpha'], 1.0)
                ax_profile.patch.set_alpha(max(0.0, min(1.0, pa)))
            except Exception:
                pass
            fig_profile.patch.set_facecolor(pfs['fig_bg_color'])
            try:
                fa = _fval(pfs['fig_bg_alpha'], 1.0)
                fig_profile.patch.set_alpha(max(0.0, min(1.0, fa)))
            except Exception:
                pass

            # Grid
            ga = _fval(pfs['grid_alpha'], 0.3)
            gls = pfs['grid_ls'].get() or '-'
            glw = _fval(pfs['grid_lw'], 0.5)
            if pfs['show_major_grid'].get():
                ax_profile.grid(True, which='major', alpha=ga, linestyle=gls, linewidth=glw)
            else:
                ax_profile.grid(False, which='major')
            if pfs['show_minor_grid'].get():
                ax_profile.grid(True, which='minor', alpha=ga * 0.7, linestyle=gls, linewidth=glw * 0.7)
            else:
                ax_profile.grid(False, which='minor')

            # Legend
            if pfs['show_legend'].get() and plotted_lines:
                loc_map = {
                    "Best": "best", "Upper Right": "upper right", "Upper Left": "upper left",
                    "Lower Right": "lower right", "Lower Left": "lower left",
                    "Center": "center", "Outside Right": "center left",
                }
                loc = loc_map.get(pfs['legend_pos'].get(), "best")
                try:
                    ncol = int(pfs['legend_cols'].get() or 1)
                except Exception:
                    ncol = 1
                bbox = (1.02, 0.5) if pfs['legend_pos'].get() == "Outside Right" else None
                leg = ax_profile.legend(plotted_lines, plotted_labels, loc=loc, ncol=ncol,
                                        bbox_to_anchor=bbox,
                                        prop={'size': leg_sz, 'family': font})
                leg.set_picker(10)
                leg.get_frame().set_facecolor(pfs['legend_fill_color'])
                leg.get_frame().set_edgecolor(pfs['legend_frame_color'])
                try:
                    la = _fval(pfs['legend_fill_alpha'], 1.0)
                    leg.get_frame().set_alpha(max(0.0, min(1.0, la)))
                except Exception:
                    pass
                if pfs['legend_draggable'].get():
                    leg.set_draggable(True)

            fig_profile.tight_layout()

            # --- Custom label positions (after tight_layout, like the main plot) ---
            if pfs['use_custom_pos'].get():
                if title_text is not None:
                    title_text.set_visible(False)
                    fig_profile.text(_fval(pfs['title_x'], 0.5), _fval(pfs['title_y'], 0.98),
                                     pfs['title'].get(), fontsize=t_sz, fontweight='bold',
                                     fontname=font, color=pfs['title_color'],
                                     ha='center', va='top', rotation=title_rot)
                if xlabel_text is not None:
                    xlabel_text.set_visible(False)
                    fig_profile.text(_fval(pfs['xlabel_x'], 0.5), _fval(pfs['xlabel_y'], 0.04),
                                     pfs['xlabel'].get(), fontsize=l_sz, fontname=font,
                                     color=pfs['xlabel_color'], ha='center', va='bottom',
                                     rotation=xlabel_rot)
                if ylabel_text is not None:
                    ylabel_text.set_visible(False)
                    fig_profile.text(_fval(pfs['ylabel_x'], 0.04), _fval(pfs['ylabel_y'], 0.5),
                                     pfs['ylabel'].get(), fontsize=l_sz, fontname=font,
                                     color=pfs['ylabel_color'], ha='left', va='center',
                                     rotation=ylabel_rot)

            canvas_profile.draw_idle()

        canvas_profile.draw()
        canvas_profile.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Initial draw (applies pfs defaults)
        redraw_profile()

        # Matplotlib navigation toolbar (zoom/pan/save/home) — same library as the main plot
        from matplotlib.backends.backend_tkagg import NavigationToolbar2Tk as ProfileToolbar
        profile_toolbar = ProfileToolbar(canvas_profile, popup)
        profile_toolbar.update()
        profile_toolbar.pack(side=tk.BOTTOM, fill=tk.X)

        # Legend toggle via pick event on the popup's legend
        def on_legend_pick(event):
            leg = event.artist
            if not hasattr(leg, 'get_texts'):
                return
            mouseevent = event.mouseevent
            if mouseevent is None:
                return
            for i, text in enumerate(leg.get_texts()):
                bbox = text.get_window_extent()
                if bbox.contains(mouseevent.x, mouseevent.y):
                    if i < len(plotted_lines):
                        ln = plotted_lines[i]
                        vis = ln.get_visible()
                        ln.set_visible(not vis)
                        # Gray out legend text
                        text.set_alpha(1.0 if not vis else 0.3)
                        canvas_profile.draw_idle()
                    break

        canvas_profile.mpl_connect('pick_event', on_legend_pick)

        # Info label
        total_pts = sum(len((ld.get('profile_data') or {}).get('z', ()))
                        for ld in self._cmap_completed_lines)
        info_frame = ttk.Frame(popup)
        info_frame.pack(fill='x', padx=10, pady=2)
        ttk.Label(info_frame, text=f"{len(self._cmap_completed_lines)} line(s), {total_pts} total sampled points. Click legend to toggle.",
                  font=('Arial', 9), foreground='gray').pack(side='left')

        # Button frame
        btn_frame = ttk.Frame(popup)
        btn_frame.pack(fill='x', padx=10, pady=5)

        def export_per_line_csv():
            """Export one CSV file per line into a user-chosen folder."""
            folder = filedialog.askdirectory(
                parent=popup, title="Select Folder for Per-Line CSV Export")
            if not folder:
                return
            count = 0
            used_names = set()
            try:
                for ld in self._cmap_completed_lines:
                    name = ld.get('name', 'Line')
                    # Sanitize for filesystem
                    safe = re.sub(r'[<>:"/\\|?*]', '_', name).strip() or 'Line'
                    # Avoid collisions
                    fname = safe
                    n = 1
                    while fname.lower() in used_names:
                        fname = f"{safe}_{n}"
                        n += 1
                    used_names.add(fname.lower())
                    fpath = os.path.join(folder, f"{fname}.csv")
                    with open(fpath, 'w', encoding='utf-8') as f:
                        f.write("Distance,X,Y,Z\n")
                        pd_ = ld.get('profile_data') or {}
                        for dd, xx, yy, zz in zip(pd_.get('distance', ()), pd_.get('x', ()),
                                                  pd_.get('y', ()), pd_.get('z', ())):
                            f.write(f"{dd:.6g},{xx:.6g},{yy:.6g},{zz:.6g}\n")
                    count += 1
                messagebox.showinfo("Exported", f"Exported {count} file(s) to:\n{folder}", parent=popup)
            except Exception as e:
                messagebox.showerror("Export Error", str(e), parent=popup)

        def export_plot():
            filepath = filedialog.asksaveasfilename(
                parent=popup, defaultextension=".svg",
                filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")],
                title="Export Profile Plot")
            if filepath:
                try:
                    fig_profile.savefig(filepath, dpi=300, bbox_inches='tight')
                    messagebox.showinfo("Exported", f"Plot saved to:\n{filepath}", parent=popup)
                except Exception as e:
                    messagebox.showerror("Error", str(e), parent=popup)

        ttk.Button(btn_frame, text="🎨 Format Profile",
                   command=lambda: self._open_profile_format_dialog(popup, pfs, redraw_profile)
                   ).pack(side='left', expand=True, fill='x', padx=3)
        ttk.Button(btn_frame, text="📊 Export CSV (per line)", command=export_per_line_csv).pack(side='left', expand=True, fill='x', padx=3)
        ttk.Button(btn_frame, text="🖼 Export Plot", command=export_plot).pack(side='left', expand=True, fill='x', padx=3)
        ttk.Button(btn_frame, text="Close", command=popup.destroy).pack(side='left', expand=True, fill='x', padx=3)

    def _open_profile_format_dialog(self, popup, pfs, redraw_profile):
        """Open a tabbed dialog to edit the profile plot's appearance.

        Args:
            popup: the profile Toplevel window.
            pfs: dict of local Tk variables controlling the profile plot.
            redraw_profile: closure that re-renders ax_profile from pfs.
        """
        d, notebook, main_container, btn_container = self._create_scrollable_tabbed_dialog(
            popup, "Format Profile",
            width_pct=0.40, height_pct=0.80, max_width=550, max_height=650,
            min_width=450, min_height=500
        )

        def add_entry(parent, txt, var, width=15):
            f = ttk.Frame(parent)
            f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=width).pack(side='left')
            ttk.Entry(f, textvariable=var).pack(side='right', expand=True, fill='x')

        def add_col(parent, txt, key):
            """Color picker bound to a plain-string entry in pfs."""
            f = ttk.Frame(parent)
            f.pack(fill='x', pady=2)
            ttk.Label(f, text=txt, width=18).pack(side='left')
            b = tk.Button(f, text=" ", bg=pfs[key], width=8)

            def choose():
                c = colorchooser.askcolor(parent=d, initialcolor=pfs[key])[1]
                if c:
                    pfs[key] = c
                    b.config(bg=c)
                    d.lift()
            b.config(command=choose)
            b.pack(side='right')

        dir_options = ["out", "in", "inout", "none"]

        # ============================================
        # TAB 1: Labels & Title
        # ============================================
        tab_text = ttk.Frame(notebook, padding=10)
        notebook.add(tab_text, text="Labels & Title")

        ttk.Label(tab_text, text="Profile Text", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_text, "Title:", pfs['title'])
        add_entry(tab_text, "X Label:", pfs['xlabel'])
        add_entry(tab_text, "Y Label:", pfs['ylabel'])

        ttk.Separator(tab_text, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_text, text="Text Colors", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_col(tab_text, "Title Color:", 'title_color')
        add_col(tab_text, "X Label Color:", 'xlabel_color')
        add_col(tab_text, "Y Label Color:", 'ylabel_color')

        ttk.Separator(tab_text, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_text, text="Legend", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        ttk.Checkbutton(tab_text, text="Show Legend", variable=pfs['show_legend']).pack(anchor='w', pady=2)
        ttk.Checkbutton(tab_text, text="Draggable Legend", variable=pfs['legend_draggable']).pack(anchor='w', pady=2)

        lc_frame = ttk.Frame(tab_text)
        lc_frame.pack(fill='x', pady=2)
        ttk.Label(lc_frame, text="Columns:", width=12).pack(side='left')
        ttk.Combobox(lc_frame, textvariable=pfs['legend_cols'],
                     values=["1", "2", "3", "4"], width=6, state='readonly').pack(side='left', padx=4)
        ttk.Label(lc_frame, text="Position:").pack(side='left', padx=(8, 0))
        ttk.Combobox(lc_frame, textvariable=pfs['legend_pos'],
                     values=["Best", "Upper Right", "Upper Left", "Lower Right", "Lower Left",
                             "Center", "Outside Right"],
                     width=14, state='readonly').pack(side='left', padx=4)

        add_col(tab_text, "Legend Fill:", 'legend_fill_color')
        add_col(tab_text, "Legend Frame:", 'legend_frame_color')
        add_entry(tab_text, "Legend Fill Alpha:", pfs['legend_fill_alpha'])

        # ============================================
        # TAB 2: Ranges & Ticks
        # ============================================
        tab_rt = ttk.Frame(notebook, padding=10)
        notebook.add(tab_rt, text="Ranges & Ticks")

        ttk.Label(tab_rt, text="Axis Ranges (blank = auto)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_rt, "X Min:", pfs['x_min'])
        add_entry(tab_rt, "X Max:", pfs['x_max'])
        add_entry(tab_rt, "Y Min:", pfs['y_min'])
        add_entry(tab_rt, "Y Max:", pfs['y_max'])

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Log Scales", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        lg_frame = ttk.Frame(tab_rt)
        lg_frame.pack(fill='x', pady=2)
        ttk.Checkbutton(lg_frame, text="X Log Scale", variable=pfs['x_log']).pack(side='left', padx=5)
        ttk.Checkbutton(lg_frame, text="Y Log Scale", variable=pfs['y_log']).pack(side='left', padx=5)

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Axis Breaks (leave blank to disable)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        bf_x = ttk.Frame(tab_rt)
        bf_x.pack(fill='x', pady=2)
        ttk.Label(bf_x, text="X Break:", width=12).pack(side='left')
        ttk.Label(bf_x, text="Start:").pack(side='left', padx=(5, 2))
        ttk.Entry(bf_x, textvariable=pfs['x_break_start'], width=10).pack(side='left', padx=2)
        ttk.Label(bf_x, text="End:").pack(side='left', padx=(10, 2))
        ttk.Entry(bf_x, textvariable=pfs['x_break_end'], width=10).pack(side='left', padx=2)
        bf_y = ttk.Frame(tab_rt)
        bf_y.pack(fill='x', pady=2)
        ttk.Label(bf_y, text="Y Break:", width=12).pack(side='left')
        ttk.Label(bf_y, text="Start:").pack(side='left', padx=(5, 2))
        ttk.Entry(bf_y, textvariable=pfs['y_break_start'], width=10).pack(side='left', padx=2)
        ttk.Label(bf_y, text="End:").pack(side='left', padx=(10, 2))
        ttk.Entry(bf_y, textvariable=pfs['y_break_end'], width=10).pack(side='left', padx=2)

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Major Tick Step (blank = auto)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_rt, "X Major:", pfs['x_maj'])
        add_entry(tab_rt, "Y Major:", pfs['y_maj'])

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Minor Divisions (0/blank = auto)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_rt, "X Minor Divs:", pfs['x_min_div'])
        add_entry(tab_rt, "Y Minor Divs:", pfs['y_min_div'])

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Tick Pads", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_rt, "X Tick Pad:", pfs['x_tick_pad'])
        add_entry(tab_rt, "Y Tick Pad:", pfs['y_tick_pad'])

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Decimals (blank = auto)", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_entry(tab_rt, "X Decimals:", pfs['x_dec'])
        add_entry(tab_rt, "Y Decimals:", pfs['y_dec'])

        ttk.Separator(tab_rt, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_rt, text="Notation", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        not_frame = ttk.Frame(tab_rt)
        not_frame.pack(fill='x', pady=2)
        ttk.Label(not_frame, text="X:", width=8).pack(side='left')
        ttk.Combobox(not_frame, textvariable=pfs['x_not'],
                     values=["Scientific", "Plain", "Engineering"], width=13,
                     state='readonly').pack(side='left', padx=4)
        ttk.Label(not_frame, text="Y:", width=8).pack(side='left')
        ttk.Combobox(not_frame, textvariable=pfs['y_not'],
                     values=["Scientific", "Plain", "Engineering"], width=13,
                     state='readonly').pack(side='left', padx=4)

        # ============================================
        # TAB 3: Fonts & Grid
        # ============================================
        tab_fg = ttk.Frame(notebook, padding=10)
        notebook.add(tab_fg, text="Fonts & Grid")

        ttk.Label(tab_fg, text="Fonts", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        ff_frame = ttk.Frame(tab_fg)
        ff_frame.pack(fill='x', pady=2)
        ttk.Label(ff_frame, text="Font Family:", width=15).pack(side='left')
        from matplotlib.font_manager import fontManager
        available_fonts = sorted(set([f.name for f in fontManager.ttflist]))
        ttk.Combobox(ff_frame, textvariable=pfs['font_fam'], values=available_fonts, width=22).pack(side='left', padx=4)

        add_entry(tab_fg, "Title Size:", pfs['t_size'])
        add_entry(tab_fg, "Label Size:", pfs['l_size'])
        add_entry(tab_fg, "Tick Size:", pfs['tick_size'])
        add_entry(tab_fg, "Legend Size:", pfs['leg_size'])

        ttk.Separator(tab_fg, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_fg, text="Grid", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        g_frame = ttk.Frame(tab_fg)
        g_frame.pack(fill='x', pady=2)
        ttk.Checkbutton(g_frame, text="Major Grid", variable=pfs['show_major_grid']).pack(side='left', padx=5)
        ttk.Checkbutton(g_frame, text="Minor Grid", variable=pfs['show_minor_grid']).pack(side='left', padx=5)

        add_entry(tab_fg, "Grid Alpha:", pfs['grid_alpha'])
        add_entry(tab_fg, "Grid Width:", pfs['grid_lw'])
        gls_frame = ttk.Frame(tab_fg)
        gls_frame.pack(fill='x', pady=2)
        ttk.Label(gls_frame, text="Grid Style:", width=15).pack(side='left')
        ttk.Combobox(gls_frame, textvariable=pfs['grid_ls'],
                     values=['-', '--', ':', '-.'], width=8, state='readonly').pack(side='left', padx=2)

        # ============================================
        # TAB 4: Tick Appearance
        # ============================================
        tab_ta = ttk.Frame(notebook, padding=10)
        notebook.add(tab_ta, text="Tick Appearance")

        ttk.Label(tab_ta, text="Major Tick Direction:", font=('Arial', 9, 'bold')).pack(anchor='w', pady=(5, 2))
        mdir_frame = ttk.Frame(tab_ta)
        mdir_frame.pack(fill='x', pady=2)
        ttk.Label(mdir_frame, text="X:", width=8).grid(row=0, column=0)
        ttk.Combobox(mdir_frame, textvariable=pfs['tick_dir_x'], values=dir_options, width=8, state='readonly').grid(row=0, column=1, padx=2)
        ttk.Label(mdir_frame, text="Y:", width=8).grid(row=0, column=2)
        ttk.Combobox(mdir_frame, textvariable=pfs['tick_dir_y'], values=dir_options, width=8, state='readonly').grid(row=0, column=3, padx=2)

        ttk.Label(tab_ta, text="Minor Tick Direction:", font=('Arial', 9, 'bold')).pack(anchor='w', pady=(10, 2))
        mindir_frame = ttk.Frame(tab_ta)
        mindir_frame.pack(fill='x', pady=2)
        ttk.Label(mindir_frame, text="X:", width=8).grid(row=0, column=0)
        ttk.Combobox(mindir_frame, textvariable=pfs['minor_tick_dir_x'], values=dir_options, width=8, state='readonly').grid(row=0, column=1, padx=2)
        ttk.Label(mindir_frame, text="Y:", width=8).grid(row=0, column=2)
        ttk.Combobox(mindir_frame, textvariable=pfs['minor_tick_dir_y'], values=dir_options, width=8, state='readonly').grid(row=0, column=3, padx=2)

        ttk.Label(tab_ta, text="Tick Length (points):", font=('Arial', 9, 'bold')).pack(anchor='w', pady=(10, 2))
        len_frame = ttk.Frame(tab_ta)
        len_frame.pack(fill='x', pady=2)
        ttk.Label(len_frame, text="Major:", width=8).pack(side='left')
        ttk.Entry(len_frame, textvariable=pfs['major_tick_length'], width=8).pack(side='left', padx=2)
        ttk.Label(len_frame, text="Minor:", width=8).pack(side='left', padx=(10, 0))
        ttk.Entry(len_frame, textvariable=pfs['minor_tick_length'], width=8).pack(side='left', padx=2)

        ttk.Separator(tab_ta, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_ta, text="Tick Visibility per Side", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        side_frame = ttk.Frame(tab_ta)
        side_frame.pack(fill='x', pady=2)
        ttk.Label(side_frame, text="X Axis:", width=8, font=('Arial', 9, 'bold')).grid(row=0, column=0, sticky='w')
        ttk.Checkbutton(side_frame, text="Bottom", variable=pfs['x_tick_bottom']).grid(row=0, column=1, padx=5)
        ttk.Checkbutton(side_frame, text="Top", variable=pfs['x_tick_top']).grid(row=0, column=2, padx=5)
        ttk.Label(side_frame, text="Y Axis:", width=8, font=('Arial', 9, 'bold')).grid(row=1, column=0, sticky='w')
        ttk.Checkbutton(side_frame, text="Left", variable=pfs['y_tick_left']).grid(row=1, column=1, padx=5)
        ttk.Checkbutton(side_frame, text="Right", variable=pfs['y_tick_right']).grid(row=1, column=2, padx=5)

        # ============================================
        # TAB 5: Colors
        # ============================================
        tab_col = ttk.Frame(notebook, padding=10)
        notebook.add(tab_col, text="Colors")

        ttk.Label(tab_col, text="Tick Colors", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_col(tab_col, "X Tick Color:", 'xtick_color')
        add_col(tab_col, "Y Tick Color:", 'ytick_color')

        ttk.Separator(tab_col, orient='horizontal').pack(fill='x', pady=10)
        ttk.Label(tab_col, text="Background Colors", font=('Arial', 10, 'bold')).pack(pady=5, anchor='w')
        add_col(tab_col, "Plot Background:", 'plot_bg_color')
        add_entry(tab_col, "Plot Background Alpha:", pfs['plot_bg_alpha'])
        add_col(tab_col, "Figure Background:", 'fig_bg_color')
        add_entry(tab_col, "Figure Background Alpha:", pfs['fig_bg_alpha'])

        # ============================================
        # TAB 6: Positions & Rotation
        # ============================================
        tab_pr = ttk.Frame(notebook, padding=10)
        notebook.add(tab_pr, text="Positions & Rotation")

        ttk.Checkbutton(tab_pr, text="Use Custom Label Positions",
                        variable=pfs['use_custom_pos']).pack(pady=5, anchor='w')
        ttk.Label(tab_pr, text="Figure coordinates: (0,0) = bottom-left, (1,1) = top-right",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(pady=(0, 10), anchor='w')

        def add_pos_entry(parent, label, x_var, y_var):
            f = ttk.Frame(parent)
            f.pack(fill='x', pady=2)
            ttk.Label(f, text=label, width=12).pack(side='left')
            ttk.Label(f, text="X:").pack(side='left', padx=(5, 2))
            ttk.Entry(f, textvariable=x_var, width=8).pack(side='left', padx=2)
            ttk.Label(f, text="Y:").pack(side='left', padx=(10, 2))
            ttk.Entry(f, textvariable=y_var, width=8).pack(side='left', padx=2)

        add_pos_entry(tab_pr, "Title:", pfs['title_x'], pfs['title_y'])
        add_pos_entry(tab_pr, "X Label:", pfs['xlabel_x'], pfs['xlabel_y'])
        add_pos_entry(tab_pr, "Y Label:", pfs['ylabel_x'], pfs['ylabel_y'])

        ttk.Separator(tab_pr, orient='horizontal').pack(fill='x', pady=10)
        ttk.Checkbutton(tab_pr, text="Use Custom Text Rotation",
                        variable=pfs['use_rotation']).pack(pady=5, anchor='w')
        ttk.Label(tab_pr, text="Rotation in degrees (0 = horizontal, 90 = vertical)",
                  font=('Arial', 8, 'italic'), foreground='gray').pack(pady=(0, 5), anchor='w')

        def add_rot_entry(parent, label, var):
            f = ttk.Frame(parent)
            f.pack(fill='x', pady=2)
            ttk.Label(f, text=label, width=15).pack(side='left')
            ttk.Entry(f, textvariable=var, width=8).pack(side='left', padx=2)
            ttk.Label(f, text="°").pack(side='left')

        add_rot_entry(tab_pr, "Title Rotation:", pfs['title_rot'])
        add_rot_entry(tab_pr, "X Label Rotation:", pfs['xlabel_rot'])
        add_rot_entry(tab_pr, "Y Label Rotation:", pfs['ylabel_rot'])

        # ============================================
        # Button frame (pinned)
        # ============================================
        btn_width = 12
        ttk.Button(btn_container, text="Apply", command=redraw_profile, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="OK",
                   command=lambda: [redraw_profile(), d.destroy()], width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)
        ttk.Button(btn_container, text="Cancel", command=d.destroy, width=btn_width).pack(
            side='left', expand=True, fill='x', padx=2)

    def _open_line_config_dialog(self):
        """Open dialog to change line colors, names, types, and widths."""
        if not self._cmap_completed_lines:
            messagebox.showinfo("Info", "No lines drawn yet.")
            return
        
        d = tk.Toplevel(self.root)
        d.title("Line Settings")
        d.geometry("650x450")
        d.transient(self.root)
        
        ttk.Label(d, text="Customize line color, name, type, and width.\nChanges apply immediately.", 
                  font=('Arial', 10, 'italic'), foreground='gray').pack(pady=(10, 5), padx=10)
        
        # Scrollable frame for line entries
        container = ttk.Frame(d)
        container.pack(fill='both', expand=True, padx=10, pady=5)
        
        scroll_canvas = tk.Canvas(container, highlightthickness=0)
        sb = ttk.Scrollbar(container, orient='vertical', command=scroll_canvas.yview)
        inner = ttk.Frame(scroll_canvas)
        inner.bind('<Configure>', lambda e: scroll_canvas.configure(scrollregion=scroll_canvas.bbox('all')))
        scroll_canvas.create_window((0, 0), window=inner, anchor='nw')
        scroll_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        scroll_canvas.pack(side='left', fill='both', expand=True)
        
        def on_mousewheel(event):
            scroll_canvas.yview_scroll(int(-1 * (event.delta / 120)), 'units')
        scroll_canvas.bind('<MouseWheel>', on_mousewheel)
        
        # Line style options
        line_style_options = ['-', '--', '-.', ':']
        line_style_labels = {'-': 'Solid (—)', '--': 'Dashed (---)', '-.': 'Dash-dot (-.-)', ':': 'Dotted (···)'}
        
        for i, line_data in enumerate(self._cmap_completed_lines):
            row_frame = ttk.Frame(inner)
            row_frame.pack(fill='x', pady=3, padx=5)
            
            # Color button
            color = line_data.get('color', 'white')
            color_btn = tk.Button(row_frame, text="  ", bg=color, width=3)
            color_btn.pack(side='left', padx=(0, 5))
            
            # Name entry
            name_var = tk.StringVar(value=line_data.get('name', f'Line {i+1}'))
            name_entry = ttk.Entry(row_frame, textvariable=name_var, width=12)
            name_entry.pack(side='left', padx=5)
            
            # Line type combobox
            current_ls = line_data.get('linestyle', '-')
            ls_var = tk.StringVar(value=line_style_labels.get(current_ls, 'Solid (—)'))
            ls_combo = ttk.Combobox(row_frame, textvariable=ls_var, 
                                     values=list(line_style_labels.values()), 
                                     state='readonly', width=14)
            ls_combo.pack(side='left', padx=5)
            
            # Width entry
            current_w = line_data.get('width', 2.5)
            w_var = tk.StringVar(value=str(current_w))
            ttk.Label(row_frame, text="W:", font=('Arial', 9)).pack(side='left', padx=(5, 0))
            w_entry = ttk.Entry(row_frame, textvariable=w_var, width=5)
            w_entry.pack(side='left', padx=(2, 5))
            
            # Color picker callback
            def make_color_cb(btn, idx):
                def cb():
                    c = colorchooser.askcolor(parent=d, initialcolor=btn.cget('bg'))[1]
                    if c:
                        btn.config(bg=c)
                        self._cmap_completed_lines[idx]['color'] = c
                        self._redraw_after_color_change()
                        d.lift()
                return cb
            color_btn.config(command=make_color_cb(color_btn, i))
            
            # Name change callback
            def make_name_cb(var, idx):
                def cb(*args):
                    self._cmap_completed_lines[idx]['name'] = var.get()
                return cb
            name_var.trace('w', make_name_cb(name_var, i))
            
            # Line style change callback
            def make_ls_cb(var, idx):
                def cb(*args):
                    label_to_style = {v: k for k, v in line_style_labels.items()}
                    chosen = var.get()
                    if chosen in label_to_style:
                        self._cmap_completed_lines[idx]['linestyle'] = label_to_style[chosen]
                        self._redraw_after_color_change()
                return cb
            ls_var.trace('w', make_ls_cb(ls_var, i))
            
            # Width change callback
            def make_width_cb(var, idx):
                def cb(*args):
                    try:
                        w = float(var.get())
                        if w > 0:
                            self._cmap_completed_lines[idx]['width'] = w
                            self._redraw_after_color_change()
                    except ValueError:
                        pass
                return cb
            w_var.trace('w', make_width_cb(w_var, i))
        
        # Buttons
        btn_frame = ttk.Frame(d)
        btn_frame.pack(fill='x', padx=10, pady=10)
        ttk.Button(btn_frame, text="Done", command=d.destroy).pack(side='left', expand=True, fill='x', padx=3)
    
    def _redraw_after_color_change(self):
        """Redraw lines on the color map after color changes (without full plot update)."""
        for line_data in self._cmap_completed_lines:
            for a in line_data.get('artists', []):
                try: a.remove()
                except: pass
        self._redraw_cmap_lines()
        self.canvas.draw_idle()
    
    def _clear_cmap_lines(self):
        """Clear all drawn lines from the color map."""
        for a in self._cmap_line_artists:
            try: a.remove()
            except: pass
        self._cmap_line_artists = []
        for a in self._cmap_point_artists:
            try: a.remove()
            except: pass
        self._cmap_point_artists = []
        if self._cmap_preview_line:
            try: self._cmap_preview_line.remove()
            except: pass
            self._cmap_preview_line = None
        # Clear all completed (persistent) lines
        if hasattr(self, '_cmap_completed_lines'):
            for line_data in self._cmap_completed_lines:
                for a in line_data.get('artists', []):
                    try: a.remove()
                    except: pass
            self._cmap_completed_lines = []
        self._cmap_color_index = 0  # Reset color cycle
        self._cmap_line_points = []
        self.canvas.draw_idle()
        self._refresh_line_select_combo()
        self.draw_line_status.set("Lines cleared.")

    def _delete_selected_line(self):
        """Delete the currently selected line from the color map (without clearing all)."""
        if not self._cmap_completed_lines:
            return
        # Parse selection: combobox values are formatted "N: Name"
        sel = self._cmap_line_select.get()
        idx = None
        if sel:
            try:
                idx = int(sel.split(':')[0]) - 1
            except (ValueError, IndexError):
                idx = None
        if idx is None:
            # Fall back to currently-selected index var
            idx = self._cmap_selected_idx
        if idx is None or not (0 <= idx < len(self._cmap_completed_lines)):
            messagebox.showinfo("Info", "Select a line to delete from the 'Delete' dropdown.")
            return
        line_data = self._cmap_completed_lines[idx]
        for a in line_data.get('artists', []):
            try: a.remove()
            except Exception: pass
        del self._cmap_completed_lines[idx]
        self.canvas.draw_idle()
        self._refresh_line_select_combo()
        # Update remaining line names/numbers in the combo
        self.draw_line_status.set(f"Deleted line {idx+1}.")

    def load_session(self, filepath=None):
        """Load a session from a JSON cache file (asks for one if no path given,
        drag & drop passes the dropped file's path)."""
        if filepath is None:
            # Determine where to look
            initial_dir = self.cache_folder if self.cache_folder else "."

            filepath = filedialog.askopenfilename(
                initialdir=initial_dir,
                filetypes=[("JSON Cache", "*.json"), ("All files", "*.*")],
                title="Load Session Cache"
            )
        
        if not filepath:
            return
        
        # Update cache folder to the directory of the loaded file
        self.cache_folder = os.path.dirname(filepath)

        # remember which session is loaded (shown in title + on the plot)
        self.session_name = os.path.basename(filepath)
        self.root.title(f"Interactive Plotter — {self.session_name}")
        
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                session_data = json.load(f)
            
            # Clear current data
            self.datasets = {}
            self.styles = {}
            
            # === RESTORE DATASETS ===
            for filename, df_data in session_data.get("datasets", {}).items():
                columns = df_data["columns"]
                data = df_data["data"]
                df = pl.DataFrame(data, schema=columns, orient="row")
                self.datasets[filename] = df
            # Restore source paths (folder-name auto-assign in Groups dialog)
            self.dataset_paths = dict(session_data.get("dataset_paths", {}))
            
            # === RESTORE STYLES ===
            for str_key, style_val in session_data.get("styles", {}).items():
                parts = str_key.split("|||")
                if len(parts) == 2:
                    tuple_key = (parts[0], parts[1])
                    self.styles[tuple_key] = style_val

            # === RESTORE SERIES GROUPS (Group color mode) ===
            self.series_groups = {}
            for str_key, gname in session_data.get("series_groups", {}).items():
                parts = str_key.split("|||")
                if len(parts) == 2 and gname and gname.strip():
                    self.series_groups[(parts[0], parts[1])] = gname.strip()
            _gs = session_data.get("group_settings", {})
            self.group_order = list(_gs.get("group_order", []))
            if _gs.get("member_style") in ("Shade + Line Style", "Shade", "Line Style"):
                self.v_group_style.set(_gs["member_style"])
            _gleg = _gs.get("legend_mode", "Group — Member")
            if _gleg in ("Group — Member", "Group — Column", "Group — File",
                         "Group — File: Column", "Group only"):
                self.v_group_legend_mode.set(_gleg)
            # Restore typed member names (same "file|||column" key scheme)
            self.series_members = {}
            for str_key, mname in session_data.get("series_members", {}).items():
                parts = str_key.split("|||")
                if len(parts) == 2 and mname and mname.strip():
                    self.series_members[(parts[0], parts[1])] = mname.strip()
            
            # === RESTORE PER-Z-COLUMN SETTINGS (Color Map label/range memory) ===
            self.z_prefs = session_data.get("z_column_prefs", {}) or {}
            # === RESTORE PER-X / PER-Y-COLUMN SETTINGS (label/range memory) ===
            self.x_prefs = session_data.get("x_column_prefs", {}) or {}
            self.y_prefs = session_data.get("y_column_prefs", {}) or {}

            # === RESTORE LEGEND ORDER ===
            self.legend_order = []
            for str_key in session_data.get("legend_order", []):
                parts = str_key.split("|||")
                if len(parts) == 2:
                    self.legend_order.append((parts[0], parts[1]))
            
            # === RESTORE LEGEND SETTINGS ===
            legend_settings = session_data.get("legend_settings", {})
            if legend_settings:
                self.legend_columns.set(legend_settings.get("columns", "1"))
                self.legend_position.set(legend_settings.get("position", "Best"))
                self.legend_draggable.set(legend_settings.get("draggable", True))
                self.show_legend.set(legend_settings.get("show_legend", False))
                self.v_leg_size.set(legend_settings.get("legend_size", "10"))
                self.v_legend.set(legend_settings.get("legend_csv", ""))
            
            # === RESTORE TITLES & LABELS ===
            titles_labels = session_data.get("titles_labels", {})
            if titles_labels:
                self.v_title.set(titles_labels.get("title", "My Plot"))
                self.v_xlabel.set(titles_labels.get("xlabel", ""))
                self.v_ylabel.set(titles_labels.get("ylabel", ""))
                self.v_y2label.set(titles_labels.get("y2label", ""))
                self.v_zlabel.set(titles_labels.get("zlabel", ""))
                self.v_x2label.set(titles_labels.get("x2label", ""))
                self.title_color = titles_labels.get("title_color", "black")
                self.xlabel_color = titles_labels.get("xlabel_color", "black")
                self.ylabel_color = titles_labels.get("ylabel_color", "black")
                self.y2label_color = titles_labels.get("y2label_color", "black")
                self.zlabel_color = titles_labels.get("zlabel_color", "black")
                self.x2label_color = titles_labels.get("x2label_color", "black")
                self.xtick_color = titles_labels.get("xtick_color", "black")
                self.ytick_color = titles_labels.get("ytick_color", "black")
                self.y2tick_color = titles_labels.get("y2tick_color", "black")
                self.x2tick_color = titles_labels.get("x2tick_color", "black")
                self.z_tick_color = titles_labels.get("z_tick_color", "black")

            # === RESTORE LABEL POSITIONS ===
            label_positions = session_data.get("label_positions", {})
            if label_positions:
                self.use_custom_label_positions.set(label_positions.get("use_custom_positions", False))
                self.title_x.set(label_positions.get("title_x", "0.5"))
                self.title_y.set(label_positions.get("title_y", "0.98"))
                self.xlabel_x.set(label_positions.get("xlabel_x", "0.5"))
                self.xlabel_y.set(label_positions.get("xlabel_y", "0.04"))
                self.ylabel_x.set(label_positions.get("ylabel_x", "0.04"))
                self.ylabel_y.set(label_positions.get("ylabel_y", "0.5"))
                self.y2label_x.set(label_positions.get("y2label_x", "0.96"))
                self.y2label_y.set(label_positions.get("y2label_y", "0.5"))
                self.x2label_x.set(label_positions.get("x2label_x", "0.5"))
                self.x2label_y.set(label_positions.get("x2label_y", "0.98"))
                self.zlabel_x.set(label_positions.get("zlabel_x", "0.96"))
                self.zlabel_y.set(label_positions.get("zlabel_y", "0.5"))

            # === RESTORE LABEL ROTATIONS ===
            label_rotations = session_data.get("label_rotations", {})
            if label_rotations:
                self.use_custom_rotation.set(label_rotations.get("use_custom_rotation", False))
                self.title_rotation.set(label_rotations.get("title", "0"))
                self.xlabel_rotation.set(label_rotations.get("xlabel", "0"))
                self.ylabel_rotation.set(label_rotations.get("ylabel", "90"))
                self.y2label_rotation.set(label_rotations.get("y2label", "90"))
                self.x2label_rotation.set(label_rotations.get("x2label", "0"))
                self.zlabel_rotation.set(label_rotations.get("zlabel", "90"))
            
            # === RESTORE DATA TRANSFORMATION ===
            data_transformation = session_data.get("data_transformation", {})
            if data_transformation:
                self.v_x_div.set(data_transformation.get("x_div", "1"))
                self.v_y_div.set(data_transformation.get("y_div", "1"))
                self.v_y2_div.set(data_transformation.get("y2_div", "1"))
                self.v_z_div.set(data_transformation.get("z_div", "1"))
                self.v_x2_div.set(data_transformation.get("x2_div", "1"))
            
            # === RESTORE PER-SERIES DIVIDE ===
            self.file_divs = {}
            for k, divs in session_data.get("per_file_divs", {}).items():
                entry = {"x": divs.get("x", ""), "y": divs.get("y", "")}
                if "|||" in k:
                    f_, c_ = k.split("|||", 1)
                    self.file_divs[(f_, c_)] = entry
                else:
                    self.file_divs[k] = entry  # legacy file-level entry
            
            # === RESTORE AXIS RANGES ===
            axis_ranges = session_data.get("axis_ranges", {})
            if axis_ranges:
                self.v_x_min.set(axis_ranges.get("x_min", ""))
                self.v_x_max.set(axis_ranges.get("x_max", ""))
                self.v_y_min.set(axis_ranges.get("y_min", ""))
                self.v_y_max.set(axis_ranges.get("y_max", ""))
                self.v_y2_min.set(axis_ranges.get("y2_min", ""))
                self.v_y2_max.set(axis_ranges.get("y2_max", ""))
                self.v_z_min.set(axis_ranges.get("z_min", ""))
                self.v_z_max.set(axis_ranges.get("z_max", ""))
                self.v_break_start.set(axis_ranges.get("break_start", ""))
                self.v_break_end.set(axis_ranges.get("break_end", ""))
            
            # === RESTORE AXIS BREAKS ===
            axis_breaks = session_data.get("axis_breaks", {})
            if axis_breaks:
                y_breaks = axis_breaks.get("y_breaks", [])
                for i, (s_var, e_var) in enumerate(self.v_y_breaks):
                    if i < len(y_breaks):
                        s_var.set(y_breaks[i][0] if y_breaks[i][0] else "")
                        e_var.set(y_breaks[i][1] if y_breaks[i][1] else "")
                x_breaks = axis_breaks.get("x_breaks", [])
                for i, (s_var, e_var) in enumerate(self.v_x_breaks):
                    if i < len(x_breaks):
                        s_var.set(x_breaks[i][0] if x_breaks[i][0] else "")
                        e_var.set(x_breaks[i][1] if x_breaks[i][1] else "")
            
            # === RESTORE PADDING ===
            padding = session_data.get("padding", {})
            if padding:
                self.v_x_pad.set(padding.get("x_pad", "4.0"))
                self.v_y_pad.set(padding.get("y_pad", "4.0"))
                self.v_y_broken_offset.set(padding.get("y_broken_offset", "-0.15"))
                self.v_z_pad.set(padding.get("z_pad", "10.0"))
            
            # === RESTORE TICK SETTINGS ===
            tick_settings = session_data.get("tick_settings", {})
            if tick_settings:
                self.v_x_maj.set(tick_settings.get("x_maj", ""))
                self.v_x_min_div.set(tick_settings.get("x_min_div", ""))
                self.v_x_tick_pad.set(tick_settings.get("x_tick_pad", "3.5"))
                self.v_y_maj.set(tick_settings.get("y_maj", ""))
                self.v_y_min_div.set(tick_settings.get("y_min_div", ""))
                self.v_y_tick_pad.set(tick_settings.get("y_tick_pad", "3.5"))
                self.v_y1_maj.set(tick_settings.get("y1_maj", ""))
                self.v_y1_min_div.set(tick_settings.get("y1_min_div", ""))
                self.v_y1_pad.set(tick_settings.get("y1_pad", "3.5"))
                self.v_y2_maj.set(tick_settings.get("y2_maj", ""))
                self.v_y2_min_div.set(tick_settings.get("y2_min_div", ""))
                self.v_y2_pad.set(tick_settings.get("y2_pad", "3.5"))
                self.v_z_maj.set(tick_settings.get("z_maj", ""))
                self.v_z_min_div.set(tick_settings.get("z_min_div", ""))
                self.v_z_tick_pad.set(tick_settings.get("z_tick_pad", "3.5"))
            
            # === RESTORE FONT SETTINGS ===
            font_settings = session_data.get("font_settings", {})
            if font_settings:
                self.v_font_fam.set(font_settings.get("font_family", "Arial"))
                self.v_t_size.set(font_settings.get("title_size", "14"))
                self.v_l_size.set(font_settings.get("label_size", "12"))
                self.v_xtick_size.set(font_settings.get("xtick_size", "10"))
                self.v_ytick_size.set(font_settings.get("ytick_size", "10"))
                self.v_xlabel_size.set(font_settings.get("xlabel_size", ""))
                self.v_ylabel_size.set(font_settings.get("ylabel_size", ""))
                self.v_y2label_size.set(font_settings.get("y2label_size", ""))
                self.v_x2label_size.set(font_settings.get("x2label_size", ""))
                self.v_zlabel_size.set(font_settings.get("zlabel_size", ""))
                self.v_y2tick_size.set(font_settings.get("y2tick_size", ""))
                self.v_ztick_size.set(font_settings.get("ztick_size", ""))
                self.v_x_not.set(font_settings.get("x_notation", "Scientific"))
                self.v_y_not.set(font_settings.get("y_notation", "Scientific"))
                self.v_z_not.set(font_settings.get("z_notation", "Scientific"))
            
            # === RESTORE TICK APPEARANCE ===
            tick_appearance = session_data.get("tick_appearance", {})
            if tick_appearance:
                self.v_tick_dir_x.set(tick_appearance.get("tick_dir_x", "out"))
                self.v_tick_dir_y.set(tick_appearance.get("tick_dir_y", "out"))
                self.v_tick_dir_y2.set(tick_appearance.get("tick_dir_y2", "out"))
                self.v_tick_dir_z.set(tick_appearance.get("tick_dir_z", "out"))
                self.v_minor_tick_dir_x.set(tick_appearance.get("minor_tick_dir_x", "out"))
                self.v_minor_tick_dir_y.set(tick_appearance.get("minor_tick_dir_y", "out"))
                self.v_minor_tick_dir_y2.set(tick_appearance.get("minor_tick_dir_y2", "out"))
                self.v_minor_tick_dir_z.set(tick_appearance.get("minor_tick_dir_z", "out"))
                self.v_major_tick_length.set(tick_appearance.get("major_tick_length", "4.0"))
                self.v_minor_tick_length.set(tick_appearance.get("minor_tick_length", "2.0"))

            # === RESTORE TICK SIDE VISIBILITY ===
            tick_sides = session_data.get("tick_sides", {})
            if tick_sides:
                self.v_x_tick_bottom.set(tick_sides.get("x_tick_bottom", True))
                self.v_x_tick_top.set(tick_sides.get("x_tick_top", False))
                self.v_y_tick_left.set(tick_sides.get("y_tick_left", True))
                self.v_y_tick_right.set(tick_sides.get("y_tick_right", False))

            # === RESTORE GRID SETTINGS ===
            grid_settings = session_data.get("grid_settings", {})
            if grid_settings:
                self.show_major_grid.set(grid_settings.get("show_major_grid", True))
                self.show_minor_grid.set(grid_settings.get("show_minor_grid", False))
                self.v_grid_alpha.set(grid_settings.get("grid_alpha", "0.3"))
                self.v_grid_linestyle.set(grid_settings.get("grid_linestyle", "-"))
                self.v_grid_linewidth.set(grid_settings.get("grid_linewidth", "0.5"))

            # === RESTORE SECONDARY X-AXIS ===
            sec_x_settings = session_data.get("secondary_x_axis", {})
            if sec_x_settings:
                self.enable_secondary_x.set(sec_x_settings.get("enabled", False))
                self.v_sec_x_forward.set(sec_x_settings.get("forward", "x"))
                self.v_sec_x_inverse.set(sec_x_settings.get("inverse", "x"))
                self.v_sec_x_label.set(sec_x_settings.get("label", ""))
                self.v_sec_x_tick_size.set(sec_x_settings.get("tick_size", "10"))
                self.v_sec_x_maj.set(sec_x_settings.get("major_step", ""))
                self.v_sec_x_min_div.set(sec_x_settings.get("minor_divisions", ""))
                self.sec_x_label_color = sec_x_settings.get("label_color", "black")
                # The formula axis now uses the shared X2 settings (one set per
                # axis). Copy values from sessions saved before that, unless the
                # X2 field already has its own value.
                for _old, _new in ((self.v_sec_x_label, self.v_x2label),
                                   (self.v_sec_x_maj, self.v_x2_maj),
                                   (self.v_sec_x_min_div, self.v_x2_min_div)):
                    if _old.get().strip() and not _new.get().strip():
                        _new.set(_old.get())
                if self.sec_x_label_color not in ("black", "", None) and self.x2label_color in ("black", "", None):
                    self.x2label_color = self.sec_x_label_color

            # === RESTORE SECONDARY Y-AXIS ===
            sec_y_settings = session_data.get("secondary_y_axis", {})
            if sec_y_settings:
                self.enable_secondary_y.set(sec_y_settings.get("enabled", False))
                self.v_sec_y_forward.set(sec_y_settings.get("forward", "y"))
                self.v_sec_y_inverse.set(sec_y_settings.get("inverse", "y"))
                self.v_sec_y_label.set(sec_y_settings.get("label", ""))
                self.v_sec_y_tick_size.set(sec_y_settings.get("tick_size", "10"))
                self.v_sec_y_maj.set(sec_y_settings.get("major_step", ""))
                self.v_sec_y_min_div.set(sec_y_settings.get("minor_divisions", ""))
                self.sec_y_label_color = sec_y_settings.get("label_color", "black")
                # Same migration for the right axis (see the X2 note above)
                for _old, _new in ((self.v_sec_y_label, self.v_y2label),
                                   (self.v_sec_y_maj, self.v_y2_maj),
                                   (self.v_sec_y_min_div, self.v_y2_min_div)):
                    if _old.get().strip() and not _new.get().strip():
                        _new.set(_old.get())
                if self.sec_y_label_color not in ("black", "", None) and self.y2label_color in ("black", "", None):
                    self.y2label_color = self.sec_y_label_color
                _old_sz = self.v_sec_y_tick_size.get().strip()
                if _old_sz and _old_sz != "10" and not self.v_y2tick_size.get().strip():
                    self.v_y2tick_size.set(_old_sz)

            # === RESTORE COLORBAR PLACEMENT ===
            cbar_settings = session_data.get("colorbar", {})
            if cbar_settings:
                self.v_cbar_location.set(cbar_settings.get("location", "Right"))
                self.v_cbar_fraction.set(cbar_settings.get("fraction", ""))
                self.v_cbar_pad.set(cbar_settings.get("pad", ""))
                self.v_cbar_shrink.set(cbar_settings.get("shrink", ""))
                self.v_cbar_aspect.set(cbar_settings.get("aspect", ""))

            # === RESTORE PLOT SETTINGS ===
            plot_settings = session_data.get("plot_settings", {})
            if plot_settings:
                plot_type = plot_settings.get("plot_type", "Line")
                if plot_type in ["Line", "Scatter", "Color Map", "Dual Y-Axis", "XXY (Dual X)", "XYXY (Dual X+Y)", "3D Line"]:
                    self.plot_type.set(plot_type)
                self.v_color_mode.set(plot_settings.get("color_mode", "Cycle"))
                self.v_cmap_name.set(plot_settings.get("colormap", "viridis"))
                self.show_major_grid.set(plot_settings.get("show_grid", True))
                self.x_log.set(plot_settings.get("x_log", False))
                self.y_log.set(plot_settings.get("y_log", False))
                self.z_log.set(plot_settings.get("z_log", False))
                _sd = plot_settings.get("sweep_dir_3d", "Along X (per Y step)")
                if _sd in ("Along X (per Y step)", "Along Y (per X step)", "Both directions"):
                    self.v_3d_sweep_dir.set(_sd)
                self.v_3d_elev.set(plot_settings.get("elev_3d", "22"))
                self.v_3d_azim.set(plot_settings.get("azim_3d", "-60"))
            
            # === RESTORE AXIS SELECTIONS ===
            axis_selections = session_data.get("axis_selections", {})
            if axis_selections:
                self.merge_cols_var.set(axis_selections.get("merge_cols", False))
                self.use_ref_x_var.set(axis_selections.get("use_ref_x", False))
                # Note: axis_ref_file, x_column, z_column, y1_column, y2_column 
                # will be restored after refresh_dataset_list populates the combos
            
            # Refresh UI to populate combos
            # Data changed — any cached color-map interpolation is stale
            self._cmap_cache_key = None
            self._cmap_cache_zi = None
            self._cmap_multi_cache = {}
            self._cmap_raw_key = None
            self.refresh_dataset_list(new_load=True)
            
            # === RESTORE AXIS SELECTIONS (after combos populated) ===
            if axis_selections:
                ref_file = axis_selections.get("axis_ref_file", "")
                if ref_file and ref_file in self.datasets:
                    self.axis_ref_combo.set(ref_file)
                    self.populate_column_selectors(None)
                
                x_col = axis_selections.get("x_column", "")
                if x_col and x_col in self.x_combo['values']:
                    self.x_combo.set(x_col)
                # track the restored X column for the label/range memory
                self._x_col_current = self.x_combo.get()
                
                z_col = axis_selections.get("z_column", "")
                if z_col and z_col in self.z_combo['values']:
                    self.z_combo.set(z_col)
                # track the restored Z column for the label/range memory
                self._z_col_current = self.z_combo.get()
                
                # Restore Y listbox selections
                y_columns = axis_selections.get("y_column", [])
                if y_columns:
                    self.y_listbox.selection_clear(0, tk.END)
                    for i in range(self.y_listbox.size()):
                        if self.y_listbox.get(i) in y_columns:
                            self.y_listbox.selection_set(i)
                    # track the restored Y column for the label/range memory
                    _ys2 = self.y_listbox.curselection()
                    self._y_col_current = self.y_listbox.get(_ys2[0]) if _ys2 else None
                
                y1_col = axis_selections.get("y1_column", "")
                if y1_col and y1_col in self.y1_combo['values']:
                    self.y1_combo.set(y1_col)
                
                y2_col = axis_selections.get("y2_column", "")
                if y2_col and y2_col in self.y2_combo['values']:
                    self.y2_combo.set(y2_col)
            
            # === RESTORE UI STATE ===
            ui_state = session_data.get("ui_state", {})
            if ui_state:
                selected_indices = ui_state.get("selected_datasets", [])
                self.dataset_listbox.selection_clear(0, tk.END)
                for idx in selected_indices:
                    if idx < self.dataset_listbox.size():
                        self.dataset_listbox.selection_set(idx)

            # === RESTORE EXTRA SETTINGS (missing in older session files) ===
            extra = session_data.get("extra_settings", {})
            for n, v in extra.get("vars", {}).items():
                var = getattr(self, n, None)
                if n in self._SESSION_EXTRA_VARS and isinstance(var, tk.Variable):
                    try:
                        var.set(v)
                    except Exception:
                        pass
            for n, v in extra.get("colors", {}).items():
                if n in self._SESSION_EXTRA_COLORS and v:
                    setattr(self, n, v)
            for n, v in extra.get("dual_x_columns", {}).items():
                combo = getattr(self, n, None)
                if n in self._SESSION_DUAL_X_COMBOS and combo is not None and v in combo['values']:
                    combo.set(v)
            keys = list(self.datasets.keys())
            for n, files in extra.get("dual_x_files", {}).items():
                lb = getattr(self, n, None)
                if n in self._SESSION_DUAL_X_FILES and lb is not None:
                    lb.selection_clear(0, tk.END)
                    for f in files:
                        if f in keys:
                            lb.selection_set(keys.index(f))
            
            # Show info
            timestamp = session_data.get("timestamp", "Unknown")
            version = session_data.get("version", "1.0")
            
            restored_items = []
            if session_data.get("datasets"): restored_items.append("Datasets")
            if session_data.get("styles"): restored_items.append("Styles")
            if session_data.get("legend_order"): restored_items.append("Legend Order")
            if session_data.get("legend_settings"): restored_items.append("Legend Settings")
            if session_data.get("titles_labels"): restored_items.append("Titles & Labels")
            if session_data.get("data_transformation"): restored_items.append("Data Transformation")
            if session_data.get("axis_ranges"): restored_items.append("Axis Ranges")
            if session_data.get("tick_settings"): restored_items.append("Tick Settings")
            if session_data.get("font_settings"): restored_items.append("Font Settings")
            if session_data.get("plot_settings"): restored_items.append("Plot Settings")
            if session_data.get("axis_selections"): restored_items.append("Axis Selections")
            
            messagebox.showinfo("Session Loaded", 
                f"Session loaded successfully!\n\n"
                f"Version: {version}\n"
                f"Saved on: {timestamp}\n"
                f"Datasets: {len(self.datasets)}\n"
                f"Styles: {len(self.styles)}\n\n"
                f"Restored: {', '.join(restored_items)}")
            
            # Restore the axis-selector panel for the (programmatically set)
            # plot type — plot_type.set() fires no combobox event
            self._apply_plot_type_layout()

            # Update plot with restored settings
            self.update_plot()
            
        except Exception as e:
            messagebox.showerror("Load Error", f"Failed to load session:\n{str(e)}")


if __name__ == "__main__":
    root = make_root()
    app = InteractivePlotter(root)
    root.mainloop()