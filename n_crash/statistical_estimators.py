"""Numerical primitives shared by the point and probability research paths."""


def shrunk_rate(events, observations, *, prior=.5, strength=2):
    """Combine observed counts with prior pseudo-observations."""
    return (events + strength * prior) / (observations + strength)
