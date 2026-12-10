#!/usr/bin/env python3
"""Randomized counterexample search for a claim about matrices, vectors, functions or
distributions, written as a small Python module (NumPy available).

Usage: check_property.py CLAIM.py [--seed 0] [--trials 2000] [--search 300] [--tol 1e-9]

CLAIM.py defines
  DOMAIN = "one line stating the domain sampled, e.g. A, B real symmetric PSD, n in 1..8"
  def sample(rng):        # rng is numpy.random.Generator; returns a dict of inputs in the domain
  def slack(**x):         # float, >= 0 exactly when the claim holds at x (normalize it yourself)
and optionally
  def edges():            # list of input dicts: boundary and degenerate cases (zero, rank one,
                          # identity, n = 1, coinciding eigenvalues, ...)
  def project(x):         # maps a perturbed input back into the domain (e.g. symmetrize, clip);
                          # without it the adversarial search only uses fresh samples

The harness tests the edges, `--trials` seeded samples, then perturbs the 5 worst points for
`--search` steps each, keeping moves that shrink the slack. Exit code 0 when no point has
slack < -tol, 1 on a counterexample. Passing is evidence on the sampled domain, not proof.
Re-runs itself under ~/.local/share/rigorous-math/venv when NumPy is missing.
"""
import argparse
import importlib.util
import math
import os
import sys

try:
    import numpy as np
except ImportError:
    venv = os.path.join(os.environ.get("RIGOROUS_MATH_HOME", os.path.expanduser("~/.local/share/rigorous-math")),
                        "venv", "bin", "python")
    if os.path.exists(venv) and not os.environ.get("RIGOROUS_MATH_REEXEC"):
        os.environ["RIGOROUS_MATH_REEXEC"] = "1"
        os.execv(venv, [venv, *sys.argv])
    sys.exit("NumPy missing: run scripts/setup_verification.sh")


def show(x):
    parts = []
    for k, v in x.items():
        arr = np.asarray(v)
        parts.append(f"{k} = {np.array2string(arr, precision=6, max_line_width=120)}" if arr.size <= 36
                     else f"{k}: array of shape {arr.shape}")
    return "; ".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("claim")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--trials", type=int, default=2000)
    ap.add_argument("--search", type=int, default=300)
    ap.add_argument("--tol", type=float, default=1e-9)
    a = ap.parse_args()

    spec = importlib.util.spec_from_file_location("claim", a.claim)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    rng = np.random.default_rng(a.seed)
    results, failed = [], 0

    def evaluate(x, origin):
        nonlocal failed
        try:
            s = float(m.slack(**x))
        except (ValueError, ArithmeticError, np.linalg.LinAlgError):
            failed += 1
            return None
        if not math.isfinite(s):
            failed += 1
            return None
        results.append((s, x, origin))
        return s

    n_edges = 0
    for x in (m.edges() if hasattr(m, "edges") else []):
        evaluate(x, "edge")
        n_edges += 1
    for _ in range(a.trials):
        evaluate(m.sample(rng), "random")
    for s0, x0, _ in sorted(results, key=lambda t: t[0])[:5]:
        cur, cur_s = x0, s0
        for step in range(a.search):
            if hasattr(m, "project"):
                scale = 0.3 * (1 - step / a.search) + 1e-4
                cand = {}
                for k, v in cur.items():
                    arr = np.asarray(v, dtype=float)
                    cand[k] = v if np.ndim(v) == 0 and isinstance(v, (int, np.integer)) else \
                        arr + scale * rng.standard_normal(arr.shape) * (np.abs(arr).mean() + 1e-12)
                cand = m.project(cand)
            else:
                cand = m.sample(rng)
            s = evaluate(cand, "search")
            if s is not None and s < cur_s:
                cur, cur_s = cand, s

    bad = sorted((t for t in results if t[0] < -a.tol), key=lambda t: t[0])
    print(f"domain: {getattr(m, 'DOMAIN', '(not stated in the claim file)')}")
    print(f"seed {a.seed}; {len(results)} points ({n_edges} edge cases, {a.trials} random, adversarial "
          f"search {'with project()' if hasattr(m, 'project') else 'by resampling'}); "
          f"{failed} failed to evaluate; tol {a.tol:g}")
    if results:
        s, x, origin = min(results, key=lambda t: t[0])
        print(f"smallest slack {s:.3g} ({origin} point)")
    for s, x, origin in bad[:3]:
        print(f"COUNTEREXAMPLE (slack {s:.3g}, {origin}): {show(x)}")
    if not results:
        print("verdict: NOT TESTED (no point could be evaluated)")
        sys.exit(1)
    if bad:
        print("verdict: REFUTED (numerical counterexample)")
        sys.exit(1)
    print("verdict: NUMERICALLY TESTED - no counterexample found; evidence on this domain, not proof")
    sys.exit(0)


if __name__ == "__main__":
    main()
