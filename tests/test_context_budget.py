import argparse
import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, fname):
    loader = SourceFileLoader(name, str(BIN / fname))
    spec = importlib.util.spec_from_file_location(name, str(BIN / fname), loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


orch = _load("orch_mod", "orch")
hud = _load("orch_hud_mod", "orch-hud")

CFG = {"context_budget_tokens": 300000, "context_window_tokens": 1000000}


def test_over_budget_boundaries():
    assert not orch.context_over_budget(119_999, 120_000)
    assert orch.context_over_budget(120_000, 120_000)
    assert orch.context_over_budget(500_000, 120_000)
    assert not orch.context_over_budget(10**9, 0)  # 0 disables guard


def test_budget_independent_of_window():
    # 24k tokens must not trip the guard on a 200k-window model.
    assert not orch.context_over_budget(24_000, orch.default_context_budget(CFG))


def test_task_budget_explicit_and_legacy():
    assert orch.task_context_budget({"context_budget_tokens": 50_000}, CFG) == 50_000
    legacy = {"max_context_pct": 28.0, "context_window_tokens": 1000000}
    assert orch.task_context_budget(legacy, CFG) == 300_000
    assert orch.task_context_budget(legacy, {}) == orch.DEFAULT_CONTEXT_BUDGET_TOKENS == 300_000


def test_resolve_budget_arg():
    ns = argparse.Namespace(context_budget_tokens=None)
    assert orch.resolve_budget_arg(ns, CFG) == 300_000
    ns = argparse.Namespace(context_budget_tokens=90_000)
    assert orch.resolve_budget_arg(ns, CFG) == 90_000


def test_budget_math():
    used, hp = hud.budget_math(60_000, 120_000)
    assert (used, hp) == (50.0, 50.0)
    assert hud.budget_math(0, 120_000) == (0.0, 100.0)
    assert hud.budget_math(240_000, 120_000)[1] == 0.0
    assert hud.budget_math(5, 0) == (0.0, 100.0)


def test_hp_color_thresholds():
    assert hud._hp_color(79_999, 120_000, 80_000) == hud.C_EMERALD
    assert hud._hp_color(80_000, 120_000, 80_000) == hud.C_GOLD
    assert hud._hp_color(119_999, 120_000, 80_000) == hud.C_GOLD
    assert hud._hp_color(120_000, 120_000, 80_000) == hud.C_ROSE


def test_hp_label_format():
    assert hud._format_tokens_k(60_000) == "60k"
    assert hud._format_tokens_k(120_000) == "120k"


def test_no_stale_pct_constants():
    assert not hasattr(hud, "DEFAULT_WARN_CTX_PCT")
    assert hud.DEFAULT_CONTEXT_BUDGET_TOKENS == 300_000
    assert hud.DEFAULT_CONTEXT_WARN_TOKENS == 200_000
