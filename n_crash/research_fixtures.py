"""Built-in synthetic research fixtures and their public specifications."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Fixture:
    title: str
    points: tuple[tuple[int, int], ...]
    expression: str
    scope: str
    claim_type: str = "expression_equivalence"


FIXTURES = {
    "linear": Fixture("Synthetic linear expression", ((-2, -1), (0, 3), (2, 7), (5, 13)), "2*x+3",
                      "Recover the known ordinary polynomial of degree at most one."),
    "quadratic": Fixture("Synthetic quadratic expression", ((-2, 9), (-1, 4), (0, 1), (1, 0), (3, 4)),
                         "(x-1)^2", "Recover the known ordinary polynomial of degree at most two."),
    "rational": Fixture("Synthetic rational expression with a hole", ((-3, -2), (0, 1), (2, 3), (5, 6)),
                        "(x^2-1)/(x-1)", "Use ordinary real arithmetic. The ground-truth domain excludes x=1."),
    "finite_normalizer": Fixture(
        "Synthetic discrete distribution normalizer", ((0, 2), (1, 3), (2, 7)), "",
        "Find the exact constant C such that C times each listed mass sums to one. Put the exact number "
        "or rational expression for C in the expression field.", "finite_normalization"),
    "binomial_mass": Fixture(
        "Synthetic binomial point probability", ((7, 3), (1, 3)), "",
        "The first pair contains trial count n and required success count k. The second pair contains "
        "the numerator and denominator of success probability p. For independent Bernoulli trials, "
        "put the exact probability of k successes in the expression field.", "binomial_probability"),
    "quadratic_minimum": Fixture(
        "Synthetic convex quadratic optimizer", ((3, -8), (7, 0)), "",
        "The first pair gives a and b and the second gives c and the lower bound L for a*x^2+b*x+c on x>=L. "
        "Put the exact minimizing x in the expression field.", "quadratic_minimizer"),
    "matrix_determinant": Fixture(
        "Synthetic 2 × 2 determinant", ((3, -2), (5, 7)), "",
        "Compute the determinant of the given matrix. Return the exact value in the expression field.",
        "matrix_determinant"),
    "quadratic_derivative": Fixture(
        "Synthetic quadratic derivative", ((3, -8), (7, 2)), "",
        "The first pair gives a and b, and the second gives c and x for a*x^2+b*x+c. "
        "Return the derivative at the supplied x as an exact value.", "quadratic_derivative"),
    "quadratic_objective": Fixture(
        "Synthetic quadratic objective value", ((3, -8), (7, 2)), "",
        "The first pair gives a and b, and the second gives c and x for a*x^2+b*x+c. "
        "Return the objective value at x.", "quadratic_objective"),
    "normal_median_cdf": Fixture(
        "Normal CDF at its median", ((3, 2), (3, 0)), "",
        "The first pair gives the mean and standard deviation of a normal distribution. "
        "The first number in the second pair is the evaluation point. Return the exact CDF.",
        "normal_median_cdf"),
    "cancellation_control": Fixture(
        "Exact arithmetic cancellation", ((10**16, 1), (10**16, 0)), "",
        "Add the numbers in the first pair using exact arithmetic, then subtract the first "
        "number in the second pair. Return the exact mathematical result.", "exact_cancellation"),
    "uniform_credible_endpoint": Fixture(
        "Uniform posterior equal-tail interval", ((1, 1), (95, 100)), "",
        "The first pair is a Beta posterior shape pair. The second pair gives the mass of an equal-tail "
        "credible interval as a fraction. Return its exact lower endpoint.", "uniform_credible_endpoint"),
    "wilson_zero_count": Fixture(
        "Wilson score interval for zero successes", ((0, 20), (2, 0)), "",
        "Use the first pair as successes and trials. The first number of the second pair is the normal critical "
        "value. Return the exact upper endpoint of the Wilson score interval.", "wilson_zero_count"),
    "beta_credible_quantile": Fixture(
        "Beta posterior lower credible endpoint", ((2, 1), (1, 4)), "",
        "The first pair gives the Beta posterior shapes. The second pair gives a lower-tail probability. "
        "Return the exact lower endpoint of the equal-tailed posterior interval with that tail probability.",
        "beta_credible_quantile"),
    "without_replacement_covariance": Fixture(
        "Dependence under a fixed success count", ((2, 5),), "",
        "For a uniform permutation of the given success count among the given trial count, return the exact "
        "covariance of the indicators for two distinct positions.", "without_replacement_covariance"),
    "triangular_cdf": Fixture(
        "Triangular distribution CDF", ((0, 4), (4, 1)), "",
        "The first pair gives lower and upper limits of a triangular distribution. The second pair gives "
        "its mode and the evaluation coordinate. Return the exact cumulative probability.", "triangular_cdf"),
    "matrix_inverse_entry": Fixture(
        "Matrix inverse entry", ((4, 1), (2, 3)), "",
        "Compute the exact entry in row 1, column 2 of the inverse of the supplied matrix.",
        "matrix_inverse_entry"),
    "directional_derivative": Fixture(
        "Directional derivative of a quadratic", ((2, -1), (3, 4)), "",
        "For f(x,y)=x²+xy+2y² the pairs give the point and direction. Use the supplied vector "
        "without normalizing it and return the exact directional derivative.", "directional_derivative"),
    "balanced_logistic_variance": Fixture(
        "Exact logistic variance at zero", ((0, 0),), "",
        "At logit zero, return the exact Bernoulli variance p(1-p) for p=1/(1+exp(-logit)).",
        "balanced_logistic_variance"),
    "bounded_quadratic_value": Fixture(
        "Exact constrained minimum objective", ((2, -12), (11, 0), (2, 0)), "",
        "The first pair gives a,b, the second c and the lower bound, and the first number of the third pair "
        "is the upper bound. Return the minimum objective value of a*x²+b*x+c on the closed interval.",
        "bounded_quadratic_value"),
}


def fixture_payload(key):
    fixture = FIXTURES[key]
    payload = {"identity": key, "question": fixture.scope, "observations": fixture.points}
    if fixture.claim_type != "expression_equivalence":
        payload["claim_type"] = fixture.claim_type
    return payload
