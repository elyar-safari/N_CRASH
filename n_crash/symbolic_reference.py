"""Independent high-precision reference for ordinary symbolic operations."""

import math

from .formula_expression import BOUND, EPSILON
from .research_control import check_cancelled


PRECISION = {"arithmetic": (2e-12, 2e-12), "division": (4e-12, 4e-12),
             "transcendental": (2e-11, 1e-10)}
TRANSCENDENTAL = {"sqrt", "log", "exp", "sin", "cos", "pow"}


def review(tree, columns, design, estimates, protection, cancel=None):
    import sympy as sp

    unary = {"abs": sp.Abs, "sqrt": sp.sqrt, "log": sp.log, "exp": sp.exp, "sin": sp.sin, "cos": sp.cos}
    binary = {"add": sp.Add, "sub": lambda a, b: a - b, "mul": sp.Mul, "div": lambda a, b: a / b,
              "pow": sp.Pow, "min": sp.Min, "max": sp.Max}

    def reconstruct(node, values):
        op, *args = node
        if op == "var":
            return values[args[0]]
        if op == "const":
            return sp.Float(args[0], 50)
        a = reconstruct(args[0], values)
        if op in unary:
            if ((op == "log" and a < EPSILON) or (op == "sqrt" and a < 0)
                    or (op == "exp" and abs(a) > 27)):
                raise ArithmeticError
            value = unary[op](a)
        else:
            b = reconstruct(args[1], values)
            if ((op == "div" and abs(b) < EPSILON)
                    or (op == "pow" and (a < EPSILON or abs(b) > 8))):
                raise ArithmeticError
            value = binary[op](a, b)
        if value.is_real is not True or value.is_finite is not True or abs(value) > BOUND:
            raise ArithmeticError
        return value

    def operators(node):
        op, *args = node
        if op not in ("const", "var"):
            yield op
            for child in args:
                yield from operators(child)

    operations = set(operators(tree))
    precision = ("transcendental" if operations & TRANSCENDENTAL else
                 "division" if "div" in operations else "arithmetic")
    atol, rtol = PRECISION[precision]
    compared, excluded, difference, valid = 0, 0, 0., True
    for i, (row, estimate, guarded) in enumerate(zip(design, estimates, protection, strict=True)):
        if i % 8 == 0:
            check_cancelled(cancel)
        try:
            if not all(math.isfinite(float(value)) for value in row):
                raise ArithmeticError
            values = {name: sp.Float(float(value), 50) for name, value in zip(columns, row, strict=True)}
            reference = float(reconstruct(tree, values))
        except ArithmeticError:
            excluded += 1
            valid &= bool(guarded)
        else:
            compared += 1
            valid &= not guarded and math.isclose(reference, estimate, abs_tol=atol, rel_tol=rtol)
            difference = max(difference, abs(reference - estimate))
    return {"implementation": "SymPy independent ordinary-domain reconstruction", "version": sp.__version__,
            "decimal_working_precision": 50, "operations": sorted(operations), "precision_policy": precision,
            "absolute_tolerance": atol, "relative_tolerance": rtol,
            "compared": compared, "domain_excluded": excluded, "max_absolute_delta": difference if compared else None,
            "passed": bool(valid and compared)}
