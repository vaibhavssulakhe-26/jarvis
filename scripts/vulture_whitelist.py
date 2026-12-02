"""Names that vulture sees as unused but that a library calls with fixed arguments (signal handlers, audio callbacks). Vulture reads this file and
never runs it; ruff skips it."""
signum  # noqa: F821
frames  # noqa: F821
