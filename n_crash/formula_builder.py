"""Offline ordinary and protected expression evaluation for registered user formulas."""

from dataclasses import asdict, dataclass
import json
import math
import operator
import re

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.optimize import minimize_scalar
import sympy as sp
from sympy.polys.polyerrors import CoercionFailed

from .formula_expression import BINARY, UNARY, complexity, equivalence_key, evaluate, parse, structural_hash
from .model_provenance import state_digest


NAMES = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,15}\Z")
NUMERIC = {**UNARY, **BINARY, "tan": np.tan, "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh,
           "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan, "log1p": np.log1p}
SYMBOLIC = {"add": operator.add, "sub": operator.sub, "mul": operator.mul, "div": operator.truediv,
            "pow": lambda a, b: sp.Pow(a, b, evaluate=False), "abs": sp.Abs, "sqrt": sp.sqrt,
            "log": sp.log, "exp": sp.exp, "sin": sp.sin, "cos": sp.cos, "min": sp.Min, "max": sp.Max,
            "tan": sp.tan, "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
            "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "log1p": lambda a: sp.log(1 + a),
            "where_lt": lambda a, b, c, d: sp.Piecewise((c, sp.Lt(a, b)), (d, True))}


@dataclass(frozen=True)
class Parameter:
    name: str
    minimum: float
    maximum: float
    value: float


@dataclass(frozen=True)
class Formula:
    name: str
    expression: str
    variable: str = "x"
    parameters: tuple[Parameter, ...] = ()
    mode: str = "ordinary"

    def tree(self):
        if not self.name.strip() or len(self.name) > 120:
            raise ValueError("A formula needs a name of 1–120 characters.")
        if self.mode not in ("ordinary", "protected"):
            raise ValueError("Choose ordinary or protected semantics.")
        names = self.columns
        if len(names) > 9 or len(set(names)) != len(names) or any(not NAMES.fullmatch(name) for name in names):
            raise ValueError("Use a variable and up to eight unique ASCII parameter names.")
        for parameter in self.parameters:
            bounds = (parameter.minimum, parameter.value, parameter.maximum)
            if any(not math.isfinite(value) or abs(value) > 1e6 for value in bounds) or not (
                    bounds[0] <= bounds[1] <= bounds[2] and bounds[0] < bounds[2]):
                raise ValueError(f"Invalid parameter range for {parameter.name}.")
        return parse(self.expression, names, ordinary=self.mode == "ordinary")

    @property
    def columns(self):
        return (self.variable, *(parameter.name for parameter in self.parameters))

    def payload(self):
        tree = self.tree()
        return dict(asdict(self), structural_sha256=structural_hash(tree), complexity=complexity(tree))

    @classmethod
    def from_payload(cls, payload):
        return cls(payload["name"], payload["expression"], payload["variable"],
                   tuple(Parameter(**item) for item in payload["parameters"]), payload["mode"])


def decode_authored_formula(identifier, version, created, data, digest):
    payload = json.loads(data)
    if state_digest([identifier, version, created, payload]) != digest:
        raise ValueError("An archived formula does not match its checksum.")
    formula = Formula.from_payload(payload)
    if state_digest(formula.payload()) != state_digest(payload):
        raise ValueError("An archived formula grammar version could not be reconstructed.")
    return formula


def _ordinary(tree, columns):
    op, *terms = tree
    if op == "var":
        return columns[terms[0]]
    if op == "const":
        return terms[0]
    values = [_ordinary(child, columns) for child in terms]
    if op == "where_lt":
        a, b, left, right = values
        return np.where(np.isfinite(a) & np.isfinite(b), np.where(a < b, left, right), np.nan)
    return NUMERIC[op](*values)


def _degree(tree):
    op, *terms = tree
    if op == "const":
        return 0
    if op == "var":
        return 1
    if op in ("add", "sub", "mul"):
        degrees = [_degree(term) for term in terms]
        if None not in degrees:
            return sum(degrees) if op == "mul" else max(degrees)
    if op == "pow" and (exponent := equivalence_key(terms[1]))[0] == "const":
        power = exponent[1]
        base = _degree(terms[0])
        if base is not None and int(power) == power and 0 <= power <= 12:
            return base * int(power)
    return None


def _symbolic(tree, symbols):
    op, *terms = tree
    if op == "const":
        return sp.Rational(str(terms[0]))
    if op == "var":
        return symbols[terms[0]]
    if op == "pow":
        exponent = equivalence_key(terms[1])
        if exponent[0] != "const" or abs(exponent[1]) > 12:
            raise ValueError("Symbolic powers require a bounded constant exponent between −12 and 12.")
        return SYMBOLIC[op](_symbolic(terms[0], symbols), _symbolic(exponent, symbols))
    if op == "div":
        return sp.Mul(_symbolic(terms[0], symbols),
                      sp.Pow(_symbolic(terms[1], symbols), -1, evaluate=False), evaluate=False)
    return SYMBOLIC[op](*(_symbolic(term, symbols) for term in terms))


def _symbolic_cost(tree):
    op, *terms = tree
    if op in ("var", "const"):
        return 1
    if op == "pow" and (exponent := equivalence_key(terms[1]))[0] == "const":
        return (1 + abs(exponent[1])) * _symbolic_cost(terms[0])
    return 1 + sum(map(_symbolic_cost, terms))


def _denominators(tree):
    op, *terms = tree
    if op in ("var", "const"):
        return
    if op == "div":
        yield terms[1]
    if op == "pow" and (exponent := equivalence_key(terms[1]))[0] == "const" and exponent[1] < 0:
        yield terms[0]
    for term in terms:
        yield from _denominators(term)


def _constraint(relation, variable):
    if relation is sp.S.true:
        return sp.S.Reals
    if relation is sp.S.false:
        return sp.S.EmptySet
    try:
        polynomial = sp.Poly(relation.lhs - relation.rhs, variable, domain=sp.QQ)
    except (sp.PolynomialError, CoercionFailed) as error:
        raise ValueError("An exact interval needs a supported polynomial boundary.") from error
    if polynomial.degree() > 12:
        raise ValueError("An exact boundary exceeds the supported polynomial degree of 12.")
    return sp.solve_univariate_inequality(relation.func(polynomial.as_expr(), 0), variable, relational=False)


def _real_domain(tree, symbols, variable):
    op, *terms = tree
    if op in ("var", "const"):
        return sp.S.Reals
    if op == "where_lt":
        condition = _constraint(sp.Lt(*(_symbolic(term, symbols) for term in terms[:2])), variable)
        left = (sp.S.EmptySet if condition is sp.S.EmptySet else
                sp.Intersection(condition, _real_domain(terms[2], symbols, variable)))
        right = (sp.S.EmptySet if condition is sp.S.Reals else sp.Intersection(
            sp.Complement(sp.S.Reals, condition), _real_domain(terms[3], symbols, variable)))
        restrictions = [_real_domain(term, symbols, variable) for term in terms[:2]]
        return sp.Intersection(*restrictions, sp.Union(left, right))

    inherited = sp.Intersection(*(_real_domain(term, symbols, variable) for term in terms))
    if inherited is sp.S.EmptySet:
        return inherited
    if op == "div":
        relation = sp.Ne(_symbolic(terms[1], symbols), 0)
    elif op == "pow":
        exponent = equivalence_key(terms[1])[1]
        base = _symbolic(terms[0], symbols)
        if int(exponent) == exponent:
            relation = sp.Ne(base, 0) if exponent < 0 else sp.S.true
        else:
            relation = sp.Gt(base, 0) if exponent < 0 else sp.Ge(base, 0)
    elif op in ("sqrt", "log", "log1p", "asin", "acos", "tan"):
        argument = _symbolic(terms[0], symbols)
        if op in ("asin", "acos"):
            return sp.Intersection(inherited, _constraint(sp.Ge(argument, -1), variable),
                                   _constraint(sp.Le(argument, 1), variable))
        if op == "tan":
            try:
                line = sp.Poly(argument, variable, domain=sp.QQ)
            except (sp.PolynomialError, CoercionFailed) as error:
                raise ValueError("Exact tangent exclusions require an affine argument.") from error
            if line.degree() > 1:
                raise ValueError("Exact tangent exclusions require an affine argument.")
            slope = line.nth(1)
            if slope:
                k = sp.Dummy("k", integer=True)
                poles = sp.ImageSet(sp.Lambda(k, ((k + sp.S.Half) * sp.pi - line.nth(0)) / slope), sp.S.Integers)
                return sp.Complement(inherited, poles, evaluate=False)
            return inherited
        relation = {"sqrt": sp.Ge, "log": sp.Gt, "log1p": sp.Gt}[op](argument, -1 if op == "log1p" else 0)
    else:
        return inherited
    return sp.Intersection(inherited, _constraint(relation, variable))


def _domain_description(region):
    if isinstance(region, sp.Interval):
        left = "(" if region.left_open else "["
        right = ")" if region.right_open else "]"
        return f"{left}{region.start}, {region.end}{right}"
    if isinstance(region, sp.Union):
        return " ∪ ".join(map(_domain_description, region.args))
    if region is sp.S.EmptySet:
        return "∅"
    return sp.sstr(region).replace("_k", "k")


def _rational_parts(tree, symbols, variable):
    numerator, denominator = tree[1:] if tree[0] == "div" else (tree, ("const", 1.))
    degrees = [_degree(part) for part in (numerator, denominator)]
    if None in degrees or max(degrees) > 12:
        raise ValueError("The exact comparison covers bounded ordinary polynomials and ratios of polynomials.")
    return tuple(sp.Poly(_symbolic(part, symbols), variable, domain=sp.QQ) for part in (numerator, denominator))


def _piecewise_segments(tree, symbols, variable, region):
    if region is sp.S.EmptySet:
        return
    if tree[0] == "where_lt":
        _, lhs, rhs, left, right = tree
        if any((degree := _degree(node)) is None or degree > 12 for node in (lhs, rhs)):
            raise ValueError("Exact piecewise comparison requires polynomial conditions.")
        condition = _constraint(sp.Lt(_symbolic(lhs, symbols), _symbolic(rhs, symbols)), variable)
        yield from _piecewise_segments(left, symbols, variable, sp.Intersection(region, condition))
        yield from _piecewise_segments(right, symbols, variable, sp.Complement(region, condition))
        return
    numerator, denominator = _rational_parts(tree, symbols, variable)
    if denominator.is_zero:
        return
    domain = sp.Complement(region, sp.FiniteSet(*denominator.real_roots()))
    if domain is not sp.S.EmptySet:
        yield domain, numerator, denominator


def _piecewise_equivalence(trees, symbols, variable):
    branches = [list(_piecewise_segments(tree, symbols, variable, sp.S.Reals)) for tree in trees]
    if sp.Union(*(row[0] for row in branches[0])) != sp.Union(*(row[0] for row in branches[1])):
        return {"established": False, "basis": "Exact piecewise domains differ."}
    for left, a, b in branches[0]:
        for right, c, d in branches[1]:
            overlap = sp.Intersection(left, right)
            difference = a*d-c*b
            if overlap is sp.S.EmptySet or difference.is_zero:
                continue
            if sp.Complement(overlap, sp.FiniteSet(*difference.real_roots())) is not sp.S.EmptySet:
                return {"established": False, "basis": "Exact piecewise values differ on an overlapping region."}
    return {"established": True, "basis": "Exact piecewise values, interval endpoints and real-domain exclusions agree."}


def safe_equivalence(left, right):
    trees = left.tree(), right.tree()
    if left.mode != right.mode or left.columns != right.columns:
        return {"established": False, "basis": "Use matching arithmetic semantics and variable names."}
    if left.parameters != right.parameters:
        return {"established": False, "basis": "The declared parameter values or bounds differ."}
    if left.mode == "ordinary":
        try:
            trees = tuple(parse(formula.expression, formula.columns, ordinary=True, exact_constants=True)
                          for formula in (left, right))
        except ValueError as error:
            return {"established": False, "basis": str(error)}
    if trees[0] == trees[1]:
        return {"established": True, "basis": "Identical parsed expressions and parameters."}
    if left.mode != "ordinary" or max(map(_symbolic_cost, trees)) > 192:
        return {"established": False, "basis": "The exact comparison covers bounded ordinary polynomials and ratios of polynomials."}
    variable = sp.Symbol(left.variable, real=True)
    symbols = {left.variable: variable, **{p.name: sp.Rational(str(p.value)) for p in left.parameters}}
    try:
        if any(tree[0] == "where_lt" for tree in trees):
            return _piecewise_equivalence(trees, symbols, variable)
        (a, b), (c, d) = (_rational_parts(tree, symbols, variable) for tree in trees)
    except ValueError as error:
        return {"established": False, "basis": str(error)}
    if b.is_zero or d.is_zero:
        return {"established": False, "basis": "A denominator is identically zero at the declared parameter settings."}
    if a * d != c * b:
        return {"established": False, "basis": "Exact cross-multiplied coefficients differ."}
    exclusions = [sp.FiniteSet(*poly.real_roots()) for poly in (b, d)]
    if exclusions[0] != exclusions[1]:
        return {"established": False, "basis": "The real-domain exclusions differ, including cancelled denominator roots."}
    return {"established": True, "basis": "Exact cross-multiplied coefficients and real-domain exclusions agree."}


def inspect(formula, x, *, parameters=None):
    tree = formula.tree()
    x = np.asarray(x, dtype=float)
    if x.ndim != 1 or not 2 <= len(x) <= 50_000 or not np.isfinite(x).all() or np.any(np.abs(x) > 1e8):
        raise ValueError("Choose 2–50,000 finite coordinates in [−10⁸, 10⁸].")
    supplied = {} if parameters is None else parameters
    if supplied.keys() - {item.name for item in formula.parameters}:
        raise ValueError("An unknown parameter was supplied.")
    chosen = {item.name: float(supplied.get(item.name, item.value)) for item in formula.parameters}
    if any(not item.minimum <= chosen[item.name] <= item.maximum for item in formula.parameters):
        raise ValueError("Parameter values must stay inside their declared ranges.")
    h = np.cbrt(np.finfo(float).eps) * np.maximum(1, np.abs(x))

    def values_at(coordinates):
        if formula.mode == "protected":
            matrix = np.column_stack([coordinates] + [np.full(len(x), val) for val in chosen.values()])
            return evaluate(tree, matrix, formula.columns)
        with np.errstate(all="ignore"):
            output = _ordinary(tree, {formula.variable: coordinates, **chosen})
            result = np.broadcast_to(output, x.shape)
        return result, ~np.isfinite(result)

    values, guarded = values_at(x)
    before, before_guard = values_at(x - h)
    after, after_guard = values_at(x + h)
    with np.errstate(all="ignore"):
        slopes = (after - before) / (2 * h)
        second_before, _ = values_at(x - h / 2)
        second_after, _ = values_at(x + h / 2)
        disagreement = np.abs(slopes - (second_after - second_before) / h)
        directional = np.abs((after - values) / h - (values - before) / h)
    slopes = np.where(guarded | before_guard | after_guard, np.nan, slopes)
    result = dict(formula.payload(), parameter_values=chosen, x=x.tolist(),
                  values=[float(value) if math.isfinite(value) else None for value in values],
                  derivative=[float(value) if math.isfinite(value) else None for value in slopes],
                  guarded=guarded.tolist(), unstable=(~np.isfinite(slopes) |
                                                      (disagreement > 1e-4 * (1 + np.abs(slopes))) |
                                                      (directional > .01 * (1 + np.abs(slopes)))).tolist())
    if formula.mode == "protected":
        result["domain"] = "Protected engine with guard flags and bounded output."
        result["real_domain"] = {"status": "protected", "detail": "The chart reports the engine's guard flags."}
        return result
    result["domain"] = "Finite real values on the sampled coordinates."
    result["real_domain"] = {"status": "unavailable"}
    try:
        if _symbolic_cost(tree) > 192:
            raise ValueError("Symbolic evaluation exceeds the formula budget.")
        variable = sp.Symbol(formula.variable, real=True)
        symbols = {formula.variable: variable, **{name: sp.Rational(str(value)) for name, value in chosen.items()}}
        expression = _symbolic(tree, symbols)
        result.update(latex=sp.latex(expression), symbolic_derivative=sp.latex(sp.diff(expression, variable)))
        degree = _degree(tree)
        if degree is not None and degree <= 12:
            expanded = sp.expand(expression)
            poly = sp.Poly(expanded, variable)
            result.update(expanded=sp.latex(expanded), simplified=sp.latex(poly.as_expr()),
                          factored=sp.latex(sp.factor(expanded)),
                          integral=sp.latex(poly.integrate().as_expr()))
        singularities = set()
        for denominator in _denominators(tree):
            degree = _degree(denominator)
            if degree is not None and 0 < degree <= 4:
                base = sp.Poly(_symbolic(denominator, symbols), variable)
                if 0 < base.degree():
                    singularities.update(str(root) for root in base.real_roots())
        result["candidate_singularities"] = sorted(singularities)
    except (ValueError, ArithmeticError) as error:
        result["symbolic_message"] = str(error)
        result["real_domain"]["detail"] = str(error)
        return result
    try:
        window = sp.Interval(sp.Rational(str(x.min())), sp.Rational(str(x.max())))
        domain = _real_domain(tree, symbols, variable)
        simplify_window = not domain.has(sp.ImageSet)
        feasible = sp.Intersection(window, domain, evaluate=simplify_window)
        excluded = sp.Complement(window, domain, evaluate=simplify_window)
        result["real_domain"] = {"status": "exact", "window": _domain_description(window),
                                 "feasible": _domain_description(feasible),
                                 "excluded": _domain_description(excluded)}
    except (ValueError, NotImplementedError, ArithmeticError) as error:
        result["real_domain"]["detail"] = str(error) or "The symbolic solver left this boundary unresolved."
    return result


def minimize(formula, low, high):
    """Refine the best sampled unguarded interval with a bounded local minimizer."""
    tree = formula.tree()
    if not math.isfinite(low) or not math.isfinite(high) or not -1e8 <= low < high <= 1e8:
        raise ValueError("Choose finite ordered bounds.")
    chosen = {item.name: item.value for item in formula.parameters}

    def objective(points):
        points = np.asarray(points, dtype=float)
        with np.errstate(all="ignore"):
            if formula.mode == "protected":
                grid = np.column_stack([points] + [np.full(len(points), value) for value in chosen.values()])
                values, guarded = evaluate(tree, grid, formula.columns)
                return np.where(guarded, np.inf, values)
            result = np.broadcast_to(_ordinary(tree, {formula.variable: points, **chosen}), points.shape)
            return np.where(np.isfinite(result), result, np.inf)

    grid = np.linspace(low, high, 257)
    samples = objective(grid)
    location = int(np.argmin(samples))
    if not np.isfinite(samples[location]):
        raise ValueError("The range has no sampled unguarded real values.")
    bracket = grid[max(0, location - 1)], grid[min(len(grid) - 1, location + 1)]
    fit = minimize_scalar(lambda value: float(objective([value])[0]), bounds=bracket, method="bounded",
                          options={"maxiter": 200, "xatol": 1e-10})
    point, value = ((float(fit.x), float(fit.fun)) if fit.success and fit.fun < samples[location]
                    else (float(grid[location]), float(samples[location])))
    return {"x": point, "value": value, "limits": [low, high], "bracket": list(map(float, bracket)),
            "converged_local_search": bool(fit.success), "evaluations": int(fit.nfev) + len(grid),
            "assumption": "The optimum is local to the sampled bracket. Invalid and guarded points were excluded."}


def spline_preview(formula, low, high):
    if not low < high:
        raise ValueError("Choose finite ordered bounds.")
    knots = np.linspace(low, high, 17)
    sample = inspect(formula, knots)
    if any(sample["guarded"]):
        raise ValueError("The spline requires finite, unguarded values at every knot.")
    spline = CubicSpline(knots, sample["values"], extrapolate=False)
    grid = np.linspace(low, high, 401)
    exact = inspect(formula, grid)
    if any(exact["guarded"]):
        raise ValueError("The sampled interval contains an undefined or guarded value.")
    values = spline(grid)
    return {"x": grid.tolist(), "values": values.tolist(), "derivative": spline(grid, 1).tolist(),
            "equation": formula.expression, "knots": knots.tolist(), "coefficients": spline.c.tolist(),
            "maximum_sampled_error": float(np.max(np.abs(values - exact["values"]))),
            "guarded": [False] * len(grid), "unstable": exact["unstable"], "variable": formula.variable,
            "assumption": "Not-a-knot cubic interpolator. Evaluation is restricted to the knot interval."}
