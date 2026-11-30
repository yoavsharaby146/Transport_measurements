"""Self-check for the view-persistence state machine in _do_update_plot.
Mirrors: field-change detection, sticky _view_saved, guarded restore,
end-record. Run: python _test_view_persist.py
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

state = {"_view_end": None, "_view_saved": None, "_view_axes": [],
         "_view_ptype": None, "plot_type": "Line",
         "_fields": ("", "", "", ""), "_view_fields": None}

def fake_plot(dtype, data, fields=None):
    """Rebuild: capture (pre-clear), autoscale + typed ranges, restore, record.
    fields = (x_min, x_max, y_min, y_max) as STRINGS like the Tk vars."""
    if fields is None:
        fields = state["_fields"]
    # --- capture (mirrors _do_update_plot, pre fig.clear) ---
    _old_axes = list(state["_view_axes"])
    _cur = [(a.get_xlim(), a.get_ylim(), a.get_xscale(), a.get_yscale())
            for a in _old_axes]
    if (state["_view_ptype"] != state["plot_type"]
            or len(_cur) != len(state["_view_end"] or [])
            or fields != state["_view_fields"]):
        state["_view_saved"] = None
    elif _cur != state["_view_end"]:
        state["_view_saved"] = _cur
    restore_view = state["_view_saved"]
    # --- rebuild + autoscale + typed ranges ---
    fig = plt.figure()
    ax = fig.add_subplot(111)
    ax.plot(*data)
    def _f(s):
        try:
            return float(s) if s.strip() else None
        except ValueError:
            return None
    fxmin, fxmax, fymin, fymax = _f(fields[0]), _f(fields[1]), _f(fields[2]), _f(fields[3])
    if fxmin is not None or fxmax is not None:
        lo, hi = ax.get_xlim()
        ax.set_xlim(fxmin if fxmin is not None else lo, fxmax if fxmax is not None else hi)
    if fymin is not None or fymax is not None:
        lo, hi = ax.get_ylim()
        ax.set_ylim(fymin if fymin is not None else lo, fymax if fymax is not None else hi)
    axes_list = [ax]
    # --- restore (scale-match guard only, zoom outranks stale fields) ---
    if restore_view is not None and len(axes_list) == len(restore_view):
        for a_new, (xlim, ylim, xs, ys) in zip(axes_list, restore_view):
            if a_new.get_xscale() == xs:
                a_new.set_xlim(xlim)
            if a_new.get_yscale() == ys:
                a_new.set_ylim(ylim)
    # --- record end state ---
    state["_view_axes"] = list(axes_list)
    state["_view_end"] = [(a.get_xlim(), a.get_ylim(), a.get_xscale(), a.get_yscale())
                          for a in axes_list]
    state["_view_ptype"] = dtype
    state["_view_fields"] = fields
    state["_fields"] = fields
    return fig, ax

data = ([0, 1, 2, 3, 4], [0, 10, 5, 8, 2])

# 1. first plot -> autoscale
fig1, ax1 = fake_plot("Line", data)
full = ax1.get_xlim()
assert full[1] > full[0]
# 2. user zooms
ax1.set_xlim(1.0, 2.0); ax1.set_ylim(1.0, 3.0)
# 3. rebuild (toggle) -> zoom restored
_, ax = fake_plot("Line", data)
assert ax.get_xlim() == (1.0, 2.0) and ax.get_ylim() == (1.0, 3.0), "zoom lost on 1st rebuild"
# 4. second rebuild, NO new zoom (drift bug the sticky flag fixes)
_, ax = fake_plot("Line", data)
assert ax.get_xlim() == (1.0, 2.0) and ax.get_ylim() == (1.0, 3.0), "zoom lost on 2nd rebuild"
# 5. user re-zooms -> newest zoom wins
ax.set_xlim(1.5, 1.8)
_, ax = fake_plot("Line", data)
assert ax.get_xlim() == (1.5, 1.8), "new zoom not tracked"
# 6. typed range fields set BEFORE the zoom are outranked by the zoom
#    (set fields, plot, then zoom, then rebuild -> zoom wins)
_, ax = fake_plot("Line", data, fields=("0.2", "0.4", "", ""))  # fields apply
assert ax.get_xlim() == (0.2, 0.4), "typed fields did not apply"
ax.set_xlim(0.25, 0.3)
_, ax = fake_plot("Line", data)
assert ax.get_xlim() == (0.25, 0.3), "zoom should outrank pre-zoom fields"
# 7. editing a field AFTER the zoom hands control back to the fields
_, ax = fake_plot("Line", data, fields=("0.1", "0.5", "", ""))
assert ax.get_xlim() == (0.1, 0.5), "edited field should beat remembered zoom"
# 8. plot-type switch -> autoscale returns (fields blanked first: typed
#    ranges legitimately survive a type switch, like in the real app)
state["plot_type"] = "Color Map"
_, ax = fake_plot("Color Map", data, fields=("", "", "", ""))
assert ax.get_xlim() == full, "type switch did not autoscale"
# 9. reset_ranges path -> saved cleared + baseline synced
state["plot_type"] = "Line"
_, ax = fake_plot("Line", data)
ax.set_xlim(0.5, 1.0)
state["_view_saved"] = None
state["_view_end"] = [(ax.get_xlim(), ax.get_ylim(), ax.get_xscale(), ax.get_yscale())]
_, ax = fake_plot("Line", data)
assert ax.get_xlim() == full, "reset did not autoscale"

print("ALL VIEW-PERSISTENCE CHECKS PASSED")

