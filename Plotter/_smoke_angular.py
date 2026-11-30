import sys
import importlib.util

spec = importlib.util.spec_from_file_location(
    "angular_polar", r"C:\Users\Yoav\VScode\QLMG research\Plotter\angular polar.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

import tkinter as tk
import polars as pl

root = tk.Tk()
root.withdraw()
app = mod.AngularPolarPlotter(root)

# fake files: one CSV per angle
for ang, base in [(0, 1.0), (90, 2.0), (180, 3.0)]:
    df = pl.DataFrame({"time(s)": [0.0, 1.0, 2.0],
                       "field": [0.0, 5.0, 10.0],
                       "r": [base, base + 0.5, base + 1.0]})
    app.files.append({"path": f"C:\\fake\\{ang}deg.csv", "df": df, "widgets": {}})
app.refresh_file_rows()
app.refresh_x_columns()
app.v_x_val.set("5")
app.v_y_col.set("r")

# exercise the merged features
app.v_theta_min.set("10")
app.v_theta_max.set("200")
app.v_fill.set(True)
app.v_color_mode.set("Gradient")
app.v_cmap_name.set("plasma")
app.v_r_gridlines.set("0, 1, 2, 3")
app.styles["x=5"] = {"color": "#ff0000", "width": 3.0, "linestyle": "--", "legend": "custom"}
app.update_plot()

assert app.ax.get_thetamin() == 10.0 and app.ax.get_thetamax() == 200.0, "theta window"
line = app.ax.lines[0]
assert line.get_linestyle() == "--" and line.get_linewidth() == 3.0, "style width/type"
assert line.get_label() == "custom", "style legend override"
assert app.ax.get_legend() is not None, "legend"
assert len(app.ax.patches) >= 1, "fill under curve"
assert len(app.ax.get_yticks()) > 0, "custom r ticks"

# dialogs build without errors
for opener in (app.open_ranges_dialog, app.open_style_dialog, app.open_labels_dialog, app.open_ticks_dialog):
    opener()
for w in list(root.winfo_children()):
    if isinstance(w, tk.Toplevel):
        w.destroy()

# session settings round-trip
s = app._session_settings()
assert s["theta_min"] == "10" and s["color_mode"] == "Gradient" and s["fill"] is True

print("GUI smoke OK")
root.destroy()
