# Loaded by Inspect at start-up through the "inspect_ai" entry point (pyproject.toml): registers the correlation hook for
# every run, CLI or Python API, with no import in the task file, and the task onedoorai/scorecard.
from onedoorai.inspect.hooks import Correlation  # noqa: F401
from onedoorai.inspect.scorecard import scorecard  # noqa: F401
