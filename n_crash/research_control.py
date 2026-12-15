class ResearchCancelled(Exception):
    """A research worker stopped at a cooperative checkpoint."""


def check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise ResearchCancelled("Research cancelled.")
