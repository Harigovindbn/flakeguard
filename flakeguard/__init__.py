"""FlakeGuard: find flaky tests in CI history and stop them from blocking merges."""
__version__ = "0.1.0"

from .junit import parse_junit, merge_attempts  # noqa: F401
from .analyze import analyze, check  # noqa: F401
