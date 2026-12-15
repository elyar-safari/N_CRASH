"""Bounded, serializable expressions for the offline formula laboratory."""

import ast
from fractions import Fraction
from hashlib import sha256
import json
import math

import numpy as np

UNARY = {
    "sqrt": np.sqrt, "abs": np.abs, "log": np.log, "exp": np.exp,
    "sin": np.sin, "cos": np.cos,
}
BINARY = {
    "add": np.add, "sub": np.subtract, "mul": np.multiply, "div": np.divide,
    "pow": np.power, "min": np.minimum, "max": np.maximum,
}
ADAPTER_ARITY = {"gp_sqrt": 1, "gp_log": 1, "gp_div": 2}
SYMBOLIC_VERSION = "symbolic-1"
SYMBOLIC_ARITY = {**dict.fromkeys(UNARY, 1), **dict.fromkeys(BINARY, 2), **ADAPTER_ARITY, "var": 1, "const": 1}
ORDINARY_ARITY = {"tan": 1, "sinh": 1, "cosh": 1, "tanh": 1, "asin": 1, "acos": 1, "atan": 1,
                  "log1p": 1, "where_lt": 4}
EPSILON = 1e-8
BOUND = 1e12
MAX_COMPLEXITY = 48
WEIGHTED_OPERATIONS = {"pow", "log", "exp", "sin", "cos"}


def complexity(tree):
    op, *args = tree
    if op in ("var", "const"):
        return 1
    return (2 if op in WEIGHTED_OPERATIONS else 1) + sum(map(complexity, args))


def archived_symbolic_tree(tree, columns):
    """Decode a bounded symbolic-1 program without interpreting its display expression."""
    remaining = MAX_COMPLEXITY

    def decode(node):
        nonlocal remaining
        if not isinstance(node, (tuple, list)) or not node or type(node[0]) is not str:
            raise ValueError("The archived symbolic program has an invalid node.")
        op, *children = node
        if SYMBOLIC_ARITY.get(op) != len(children):
            raise ValueError("The archived symbolic program uses an unsupported operator or arity.")
        remaining -= 2 if op in WEIGHTED_OPERATIONS else 1
        if remaining < 0:
            raise ValueError("The archived symbolic program exceeds the complexity budget.")
        if op == "var":
            if type(children[0]) is not str or children[0] not in columns:
                raise ValueError("The archived symbolic program uses an unrecorded feature.")
            return op, children[0]
        if op == "const":
            value = children[0]
            if type(value) not in (int, float) or not -BOUND <= value <= BOUND:
                raise ValueError("The archived symbolic program has an invalid constant.")
            return op, value
        return (op, *(decode(child) for child in children))

    return decode(tree)


def equivalence_key(tree):
    """Canonicalize safe commutative rewrites without discarding protected operations."""
    op, *children = tree
    if op in ("var", "const"):
        return tree
    children = tuple(map(equivalence_key, children))
    if op in ("add", "sub", "mul", "min", "max") and all(child[0] == "const" for child in children):
        left, right = (child[1] for child in children)
        value = BINARY[op](left, right)
        result = value if isinstance(value, Fraction) else float(value)
        if math.isfinite(result) and abs(result) <= BOUND:
            return "const", result
    if op in ("add", "mul", "min", "max"):
        children = tuple(sorted(children, key=repr))
    return (op, *children)


def structural_hash(tree):
    return sha256(json.dumps(equivalence_key(tree), separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def compare_expressions(left, right, matrix, columns):
    """Classify bounded numerical agreement separately from algebraic equality."""
    import sympy as sp

    if complexity(left) > 48 or complexity(right) > 48:
        raise ValueError("Expression exceeds the comparison budget.")
    differences = {}
    symbols = {name: sp.Symbol(name, real=True) for name in columns}

    def polynomial(node):
        op, *args = node
        if op == "const":
            return sp.Rational(*float(args[0]).as_integer_ratio())
        if op == "var":
            return symbols[args[0]]
        if op not in ("add", "sub", "mul"):
            raise ValueError("Only polynomial operations have an unrestricted algebraic comparison.")
        first, second = map(polynomial, args)
        return {"add": sp.Add, "mul": sp.Mul}.get(op, lambda a, b: a - b)(first, second)

    try:
        differences["algebraic_polynomial_equality"] = sp.expand(polynomial(left) - polynomial(right)) == 0
    except ValueError:
        differences["algebraic_polynomial_equality"] = None
    a, guarded_a = evaluate(left, matrix, columns)
    b, guarded_b = evaluate(right, matrix, columns)
    admissible = ~(guarded_a | guarded_b)
    differences.update(structural_match=structural_hash(left) == structural_hash(right),
                       admissible_rows=int(admissible.sum()), guarded_rows=int((~admissible).sum()),
                       finite_domain_agreement=bool(admissible.any() and np.allclose(
                           a[admissible], b[admissible], atol=1e-10, rtol=1e-10)))
    return differences


def notation(tree):
    op, *args = tree
    if op == "const":
        return format(args[0], ".12g")
    if op == "var":
        return args[0]
    signs = {"add": "+", "sub": "−", "mul": "×", "div": "÷", "pow": "^"}
    terms = list(map(notation, args))
    return f"({terms[0]} {signs[op]} {terms[1]})" if op in signs else f"{op}({', '.join(terms)})"


def parse(source, columns, *, gplearn=False, ordinary=False, exact_constants=False):
    """Accept only a bounded operator grammar, including optional adapters' expressions."""
    if len(source) > 2000:
        raise ValueError("Expression text is too long.")
    try:
        source = source.strip().replace("^", "**")
        root = ast.parse(source, mode="eval").body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Invalid formula syntax.") from exc
    binary = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div", ast.Pow: "pow"}

    def convert(node, depth=0):
        if depth > 8:
            raise ValueError("Expression nesting exceeds the formula budget.")
        if isinstance(node, ast.Name) and node.id in columns:
            return ("var", node.id)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if -BOUND <= node.value <= BOUND and math.isfinite(node.value):
                if not exact_constants:
                    return "const", float(node.value)
                literal = ast.get_source_segment(source, node).replace("_", "")
                exponent = literal.lower().partition("e")[2] if isinstance(node.value, float) else ""
                if len(literal) > 128 or (exponent and abs(int(exponent)) > 128):
                    raise ValueError("The decimal coefficient exceeds the exact arithmetic budget.")
                return "const", Fraction(node.value) if type(node.value) is int else Fraction(literal)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return ("mul", ("const", Fraction(-1) if exact_constants else -1.), convert(node.operand, depth + 1))
        if isinstance(node, ast.BinOp) and type(node.op) in binary:
            return (binary[type(node.op)], convert(node.left, depth + 1), convert(node.right, depth + 1))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            op = node.func.id.lower()
            if gplearn and op in ("sqrt", "log", "div"):
                op = "gp_" + op
            if (op in UNARY and len(node.args) == 1) or (op in BINARY and len(node.args) == 2):
                return (op, *(convert(child, depth + 1) for child in node.args))
            if gplearn and ADAPTER_ARITY.get(op) == len(node.args):
                return (op, *(convert(child, depth + 1) for child in node.args))
            if ordinary and ORDINARY_ARITY.get(op) == len(node.args):
                return (op, *(convert(child, depth + 1) for child in node.args))
        raise ValueError("Expression uses an unregistered feature or operator.")

    result = convert(root)
    if complexity(result) > MAX_COMPLEXITY:
        raise ValueError("Expression exceeds the complexity budget.")
    return result


def evaluate(tree, matrix, columns):
    protected = np.zeros(len(matrix), dtype=bool)
    indexes = {name: index for index, name in enumerate(columns)}

    def apply(node):
        op, *args = node
        if op == "var":
            return matrix[:, indexes[args[0]]]
        if op == "const":
            return np.full(len(matrix), args[0])
        left = apply(args[0])
        if op == "gp_sqrt":
            return np.sqrt(np.abs(left))
        if op == "gp_log":
            return np.log(np.abs(left), out=np.zeros(len(matrix)), where=np.abs(left) > .001)
        if op == "gp_div":
            right = apply(args[1])
            result = np.divide(left, right, out=np.ones(len(matrix)), where=np.abs(right) > .001)
            protected[:] |= np.abs(result) > BOUND
            return np.clip(result, -BOUND, BOUND)
        if op in UNARY:
            if op == "sqrt":
                protected[:] |= left < 0
                left = np.abs(left)
            elif op == "log":
                protected[:] |= left < EPSILON
                left = np.maximum(np.abs(left), EPSILON)
            elif op == "exp":
                protected[:] |= np.abs(left) > 27
                left = np.clip(left, -27, 27)
            result = UNARY[op](left)
        else:
            right = apply(args[1])
            if op == "div":
                small = np.abs(right) < EPSILON
                protected[:] |= small
                result = np.divide(left, right, out=np.ones(len(matrix)), where=~small)
            elif op == "pow":
                protected[:] |= (left < EPSILON) | (np.abs(right) > 8)
                result = np.power(np.maximum(np.abs(left), EPSILON), np.clip(right, -8, 8))
            else:
                result = BINARY[op](left, right)
        protected[:] |= np.abs(result) > BOUND
        return np.clip(result, -BOUND, BOUND)

    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        result = apply(tree)
    if not np.isfinite(result).all():
        raise ValueError("Expression returned a non-finite number.")
    return result, protected
