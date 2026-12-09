"""Exercise snapshot regeneration through the real pytest environment fixture."""

import os
import subprocess
import sys
from pathlib import Path


def test_gallery_regeneration_is_opt_in(tmp_path):
    root = Path(__file__).resolve().parents[1]
    destination = tmp_path / "regenerated"
    baseline = root / "tests/snapshots/redesign-p6/login-80x24.svg"
    before = baseline.read_bytes()
    env = os.environ.copy()
    env.pop("TSB_TUI_SNAPSHOT_DIR", None)
    env.pop("NO_COLOR", None)
    env["PYTHONPATH"] = os.pathsep.join(path for path in sys.path if path)
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               "tests/test_redesign_gallery.py::test_every_manifest_entry_is_reachable_by_keys[login-size0]"]

    normal = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)
    assert normal.returncode == 0, normal.stdout + normal.stderr
    assert not destination.exists()
    assert baseline.read_bytes() == before

    env["TSB_TUI_SNAPSHOT_DIR"] = str(destination)
    regenerated = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)
    assert regenerated.returncode == 0, regenerated.stdout + regenerated.stderr
    assert (destination / baseline.name).read_text(encoding="utf-8").lstrip().startswith("<svg")
    assert baseline.read_bytes() == before


def test_alternate_regeneration_variable_survives_pinned_environment(tmp_path, monkeypatch):
    import asyncio
    import importlib

    import snapshot_support

    destination = tmp_path / "alternate"
    monkeypatch.setenv("TSB_TUI_ALTERNATE_SNAPSHOTS", str(destination))
    importlib.reload(snapshot_support)
    monkeypatch.delenv("TSB_TUI_ALTERNATE_SNAPSHOTS")

    class App:
        def export_screenshot(self, **kwargs):
            return "<svg>" + "x" * 500 + "</svg>"

    class Pilot:
        async def pause(self, *args):
            pass

    try:
        asyncio.run(snapshot_support.settle_snapshot(
            App(), Pilot(), tmp_path / "baseline.svg", "test", regen_env="TSB_TUI_ALTERNATE_SNAPSHOTS"
        ))
        assert (destination / "baseline.svg").read_text().startswith("<svg>")
    finally:
        importlib.reload(snapshot_support)


def test_normal_capture_never_writes(tmp_path, monkeypatch):
    import asyncio

    import snapshot_support

    svg = "<svg>" + "x" * 500 + "</svg>"
    baseline = tmp_path / "baseline.svg"
    baseline.write_text(svg)

    class App:
        def export_screenshot(self, **kwargs):
            return svg

    class Pilot:
        async def pause(self, *args):
            pass

    def unexpected_write(*args, **kwargs):
        raise AssertionError("normal capture attempted to write a snapshot")

    monkeypatch.delitem(snapshot_support._REGEN_ENV, "TSB_TUI_SNAPSHOT_DIR", raising=False)
    monkeypatch.setattr(Path, "write_text", unexpected_write)
    asyncio.run(snapshot_support.settle_snapshot(
        App(), Pilot(), baseline, "test", regen_env="TSB_TUI_SNAPSHOT_DIR"
    ))
