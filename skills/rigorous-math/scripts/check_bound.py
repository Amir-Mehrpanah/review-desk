#!/usr/bin/env python3
"""Test an inequality LHS <= RHS numerically: grid, domain edges, seeded random points, and an
adversarial search that pushes towards the smallest slack.

Usage: check_bound.py "LHS" "RHS" d=2,5,10,50 n=100:1e6 [--integer d,n] [--seed 0]
                      [--trials 2000] [--search 300] [--tol 1e-12] [--digits 30]
Each free symbol needs a domain: `x=v1,v2,...` (a grid of listed values) or `x=lo:hi` (a range,
sampled log-uniformly when 0 < lo and hi/lo > 100, otherwise uniformly; its endpoints and the
points next to them are always tested). --integer rounds the named symbols.
For an asymptotic claim pass the claimed rate times a named constant as RHS and give the limit
variable a range that spans several orders of magnitude.

Exit code 0 when no point violates LHS <= RHS + tol*max(1, |RHS|), 1 on a counterexample.
Passing is evidence on the tested domain, not proof. Re-runs itself under
~/.local/share/rigorous-math/venv when SymPy is missing from the calling Python.
"""
import argparse
import itertools
import math
import os
import random
import sys

try:
    import mpmath
    import sympy as sp
except ImportError:
    venv = os.path.join(os.environ.get("RIGOROUS_MATH_HOME", os.path.expanduser("~/.local/share/rigorous-math")),
                        "venv", "bin", "python")
    if os.path.exists(venv) and not os.environ.get("RIGOROUS_MATH_REEXEC"):
        os.environ["RIGOROUS_MATH_REEXEC"] = "1"
        os.execv(venv, [venv, *sys.argv])
    sys.exit("SymPy missing: run scripts/setup_verification.sh")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lhs")
    ap.add_argument("rhs")
    ap.add_argument("domains", nargs="+", help="x=v1,v2,... or x=lo:hi")
    ap.add_argument("--integer", default="")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--trials", type=int, default=2000)
    ap.add_argument("--search", type=int, default=300, help="adversarial steps from each of the 5 worst points")
    ap.add_argument("--tol", type=float, default=1e-12)
    ap.add_argument("--digits", type=int, default=30)
    a = ap.parse_args()
    mpmath.mp.dps = a.digits

    lhs, rhs = sp.sympify(a.lhs), sp.sympify(a.rhs)
    grids, ranges = {}, {}
    for d in a.domains:
        name, spec = d.split("=")
        if ":" in spec:
            lo, hi = (float(sp.sympify(v)) for v in spec.split(":"))
            ranges[name] = (lo, hi)
        else:
            grids[name] = [float(sp.sympify(v)) for v in spec.split(",")]
    names = sorted(grids) + sorted(ranges)
    missing = {str(s) for s in lhs.free_symbols | rhs.free_symbols} - set(names)
    if missing:
        sys.exit(f"no domain given for: {sorted(missing)}")
    ints = {s for s in a.integer.split(",") if s}
    syms = [sp.Symbol(n) for n in names]
    f = sp.lambdify(syms, [lhs, rhs], modules="mpmath")
    rnd = random.Random(a.seed)

    def clamp(n, v):
        if n in ranges:
            v = min(max(v, ranges[n][0]), ranges[n][1])
        return float(round(v)) if n in ints else v

    def draw(n):
        if n in grids:
            return rnd.choice(grids[n])
        lo, hi = ranges[n]
        if lo > 0 and hi / lo > 100:
            return clamp(n, math.exp(rnd.uniform(math.log(lo), math.log(hi))))
        return clamp(n, rnd.uniform(lo, hi))

    def edge(n):
        if n in grids:
            return grids[n]
        lo, hi = ranges[n]
        return sorted({clamp(n, v) for v in (lo, hi, lo + (hi - lo) * 1e-6, hi - (hi - lo) * 1e-6)})

    results, undefined = [], 0

    def evaluate(p):
        nonlocal undefined
        try:
            l, r = (complex(v) for v in f(*[mpmath.mpf(p[n]) for n in names]))
        except (ValueError, ZeroDivisionError, TypeError, OverflowError):
            undefined += 1
            return None
        if abs(l.imag) > 1e-12 * max(1, abs(l)) or abs(r.imag) > 1e-12 * max(1, abs(r)) \
                or not all(map(math.isfinite, (l.real, r.real))):
            undefined += 1
            return None
        l, r = l.real, r.real
        slack = (r - l) / max(1.0, abs(r))
        results.append((slack, p, l, r))
        return slack

    full_grid = math.prod(len(edge(n)) for n in names)
    pts = itertools.product(*(edge(n) for n in names)) if full_grid <= 20000 else []
    for combo in pts:
        evaluate(dict(zip(names, combo)))
    for _ in range(a.trials):
        evaluate({n: draw(n) for n in names})
    for start in sorted(results, key=lambda t: t[0])[:5]:
        cur, cur_s = dict(start[1]), start[0]
        for step in range(a.search):
            scale = 0.5 * (1 - step / a.search) + 1e-3
            cand = dict(cur)
            n = rnd.choice(names)
            if n in grids:
                cand[n] = rnd.choice(grids[n])
            else:
                cand[n] = clamp(n, cur[n] * math.exp(rnd.gauss(0, scale)) if ranges[n][0] > 0
                                else cur[n] + rnd.gauss(0, scale) * (ranges[n][1] - ranges[n][0]))
            s = evaluate(cand)
            if s is not None and s < cur_s:
                cur, cur_s = cand, s

    seen, violations = set(), []
    for t in sorted((t for t in results if t[0] < -a.tol), key=lambda t: t[0]):
        key = tuple(round(t[1][n], 9) for n in names)
        if key not in seen:
            seen.add(key)
            violations.append(t)
    print("domain: " + ", ".join(
        f"{n} in {{{', '.join(f'{v:g}' for v in grids[n])}}}" if n in grids else
        f"{n} in [{ranges[n][0]:g}, {ranges[n][1]:g}]{' integer' if n in ints else ''}" for n in names))
    print(f"seed {a.seed}; points evaluated {len(results)} (edges, {a.trials} random, adversarial search), "
          f"undefined {undefined}; {a.digits} digits; tol {a.tol:g}")
    if results:
        s, p, l, r = min(results, key=lambda t: t[0])
        print(f"smallest relative slack (RHS - LHS)/max(1,|RHS|): {s:.3g} at "
              f"{{{', '.join(f'{k}: {v:.6g}' for k, v in p.items())}}}")
    for s, p, l, r in violations[:5]:
        print(f"COUNTEREXAMPLE at {{{', '.join(f'{k}: {v:.6g}' for k, v in p.items())}}}: "
              f"LHS = {l:.10g} > RHS = {r:.10g}")
    if not results:
        print("verdict: NOT TESTED (no point of the domain could be evaluated)")
        sys.exit(1)
    if violations:
        print("verdict: REFUTED (numerical counterexample)")
        sys.exit(1)
    print("verdict: NUMERICALLY TESTED - no counterexample found; evidence on this domain, not proof")
    sys.exit(0)


if __name__ == "__main__":
    main()
