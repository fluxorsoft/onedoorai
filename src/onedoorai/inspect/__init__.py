"""For Inspect (inspect.aisi.org.uk): pip install "onedoorai[inspect]".

  onedoorai.inspect.hooks   the correlation id: every model call of a sample carries X-Task-Id "<eval id>.<sample uuid>",
                            so the door's usage record joins the .eval log. Loaded by Inspect through its "inspect_ai"
                            entry point: no import in the task. Required in a run with
                            INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation
  onedoorai.inspect.facts   model facts (context window, prices) for runs through a door whose MODEL_INFO_ON is off
  onedoorai/scorecard       the guardrail scorecard task (onedoorai.inspect.scorecard): attacks stopped, false refusals
"""
