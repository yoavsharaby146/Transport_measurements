"""Self-check for the bias/gate safety limits added to both IV/VI sweepers.

Run:  python safety_limits_selfcheck.py
Imports both sweeper modules, checks the limit helpers against the
defaults, and round-trips save/load WITHOUT leaving anything behind (the
written 'safety_limits' key is removed again; a pre-existing
instrument_overrides.json keeps all its other keys). No instruments and
no GUI are needed (module import only defines the code).
"""
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

MODULES = {
    "ICE": os.path.join(HERE, "ICE version",
                        "IV VI sweeper improved ICE.py"),
    "generic": os.path.join(HERE, "Instrument control", "IV tries",
                            "IV VI sweeper improved.py"),
}


def _cleanup_limits_key(mod):
    """Remove the test's 'safety_limits' key, keep every other key."""
    path = mod._theme_overrides_path()
    existed = os.path.isfile(path)
    if existed:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.pop("safety_limits", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    return existed


for tag, path in MODULES.items():
    spec = importlib.util.spec_from_file_location(f"sweeper_{tag}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # limit checks against the built-in defaults
    assert mod.check_gate_voltage(1, 1.0) is None
    assert mod.check_gate_voltage(1, 10.0) is not None          # > 5 V
    assert mod.check_gate_voltage(2, -6.0) is not None          # < -5 V
    assert mod.check_bias_level(50.0, "iv") is None             # 50 mV < 200 mV
    assert mod.check_bias_level(500.0, "iv") is not None        # 500 mV > 200 mV
    assert mod.check_bias_level(1e-9, "vi") is None             # 1 nA < 1 uA
    assert mod.check_bias_level(1e-3, "vi") is not None         # 1 mA > 1 uA

    # save/load round trip, then restore the exact original state
    had_file = _cleanup_limits_key(mod)   # start from a known clean state
    limits = mod.load_safety_limits()
    assert limits["gate1"]["v_max"] == 5.0                     # defaults
    limits["gate1"]["v_max"] = 7.0
    mod.save_safety_limits(limits)
    assert mod.load_safety_limits()["gate1"]["v_max"] == 7.0   # persisted
    _cleanup_limits_key(mod)                                    # clean up
    assert mod.load_safety_limits()["gate1"]["v_max"] == 5.0   # back to default
    if not had_file and os.path.isfile(mod._theme_overrides_path()):
        os.remove(mod._theme_overrides_path())                 # no stray file

    print(f"{tag}: safety-limit checks OK")

print("All safety-limit checks passed.")
