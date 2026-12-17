"""Misiunea 11: rescrierile pentru viteză dau EXACT aceleași valori ca implementările vechi (copiate aici ca referință).

Poarta reală e hash-ul ieșirilor (``tools/bench.py``); testele de aici fixează echivalența pe intrări aleatoare și pe
cazuri-limită (egalitate exactă cu bariera, u = 0, varianță zero, varianță pe pas, niveluri absente).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import instrument
from simulation import EXP_CUT, U_FLOOR, bridge_touch, u_below_exp


def test_exp_cut_is_below_the_uniform_floor_with_a_wide_margin() -> None:
    assert math.exp(EXP_CUT) < 0.95 * U_FLOOR


def test_u_below_exp_is_exactly_u_below_exp_of_x_on_edge_values() -> None:
    cut, floor = EXP_CUT, U_FLOOR
    xs = np.array([-np.inf, -1e308, -1000.0, -745.2, -745.0, -700.0, -40.0, np.nextafter(cut, -np.inf), cut,
                   np.nextafter(cut, np.inf), -6.9, math.log(floor), -1.0, -1e-300, -0.0, 0.0, 1e-300, 1.0, 709.0,
                   710.0, np.inf, np.nan])
    us = np.array([0.0, 5e-324, 1e-300, 2.0**-53, 1e-16, 1e-5, np.nextafter(floor, 0.0), floor, np.nextafter(floor, 1.0),
                   math.exp(cut), 0.5, np.nextafter(1.0, 0.0)])
    x, u = np.meshgrid(xs, us)
    with np.errstate(over="ignore", invalid="ignore"):
        expected = u < np.exp(x)
        got = u_below_exp(u, x.copy())
    assert np.array_equal(got, expected)


def test_u_below_exp_on_random_values_around_the_cut() -> None:
    rng = np.random.default_rng(5)
    x = rng.uniform(-30.0, 2.0, (300, 200))
    x[::3] = EXP_CUT + rng.uniform(-1e-9, 1e-9, x[::3].shape)  # chiar la tăietură
    u = rng.random(x.shape)
    u[::4] *= 2 * U_FLOOR  # multe uniforme sub prag
    u[::11, ::7] = 0.0
    with np.errstate(over="ignore"):
        assert np.array_equal(u_below_exp(u, x.copy()), u < np.exp(x))


def old_bridge_touch(prev_log, log, barrier_log, var, u, below):  # type: ignore[no-untyped-def]
    a = prev_log - barrier_log
    c = log - barrier_log
    if not below:
        a, c = -a, -c
    crossed = c <= 0
    inside = (a > 0) & (c > 0)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        p = np.where(inside, np.exp(-2.0 * a * c / var), 0.0)
    return crossed | (u < p)


def _paths(seed: int = 3, n: int = 400, T: int = 60, sigma: float = 0.02) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.exp(np.cumsum(sigma * rng.standard_normal((n, T)) - 0.5 * sigma**2, axis=1))


@pytest.mark.parametrize("below", [True, False])
@pytest.mark.parametrize("var_kind", ["scalar", "matrix", "zero"])
def test_bridge_touch_is_bitwise_the_old_formula(below: bool, var_kind: str) -> None:
    ratio = _paths()
    log = np.log(ratio)
    prev = np.hstack([np.zeros((ratio.shape[0], 1)), log[:, :-1]])
    rng = np.random.default_rng(11)
    u = rng.random(ratio.shape)
    u[::7, ::5] = 0.0  # u = 0 exact: atins dacă P > 0
    u[1::4] *= 3 * U_FLOOR  # uniforme mici: exponențiala trebuie calculată și departe de nivel
    log[5, 7] = prev[5, 8] = np.nan  # NaN într-un capăt
    log[6, 9] = prev[6, 10] = np.inf
    var = {"scalar": 0.0004, "matrix": rng.uniform(1e-6, 2e-3, ratio.shape), "zero": 0.0}[var_kind]
    for level in (0.97, 0.9, 0.75, 1.0, 1.05, 1.3, float(ratio[3, 10])):  # inclusiv egalitatea exactă cu o închidere
        b = math.log(level)
        assert np.array_equal(bridge_touch(prev, log, b, var, u, below), old_bridge_touch(prev, log, b, var, u, below))


def old_margin_hit(touch, ratio, notional, fixed, leverage, level):  # type: ignore[no-untyped-def]
    n, T = ratio.shape
    u, var = touch["closeout_u"], touch["var"]
    var = var[:, :T] if not np.isscalar(var) else var
    log_r = np.log(ratio)
    prev_r = np.hstack([np.zeros((n, 1)), log_r[:, :-1]])
    x = (notional - fixed) / (notional * (1.0 - level / leverage)) * np.ones_like(ratio)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        b = np.log(np.maximum(x, 1e-300))
        a_d, c_d = prev_r - b, log_r - b
        p = np.where((a_d > 0) & (c_d > 0) & (x > 0), np.exp(-2.0 * a_d * c_d / var), 0.0)
    return u[:, :T] < p, x


@pytest.mark.parametrize("var_kind", ["scalar", "matrix"])
@pytest.mark.parametrize("fixed_kind", ["matrix", "scalar"])
def test_margin_barrier_hit_is_bitwise_the_old_one(var_kind: str, fixed_kind: str) -> None:
    ratio = _paths(13, sigma=0.04)
    rng = np.random.default_rng(2)
    var = 0.0016 if var_kind == "scalar" else rng.uniform(1e-4, 4e-3, ratio.shape)
    touch = {"closeout_u": rng.random(ratio.shape), "var": var}
    touch["closeout_u"][::9, ::4] = 0.0
    touch["closeout_u"][2::5] *= 3 * U_FLOOR
    notional, leverage = 50_000.0, 5.0
    fixed = (10_000.0 - 30.0 - 0.5 * np.cumsum(ratio, axis=1) if fixed_kind == "matrix" else 9_970.0)
    hit = instrument._margin_barrier_touch(touch, ratio, notional, fixed, leverage)
    for level in (0.5, 0.55, 1.0):
        new, x_new = hit(level)
        old, x_old = old_margin_hit(touch, ratio, notional, fixed, leverage, level)
        assert np.array_equal(new, old) and np.array_equal(x_new, x_old) and x_new.shape == ratio.shape
