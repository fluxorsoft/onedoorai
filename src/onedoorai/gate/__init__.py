"""onedoorai gate: governed evaluation of the catalogue's models through the door (pip install "onedoorai[inspect]").

  onedoorai gate --settings settings --base origin/main --list      what a change must be tested for (no keys, no door)
  onedoorai gate --settings settings --aliases candidates ...        run the suites, store the evidence, write summaries
  onedoorai gate pr --from <summaries> --run-id <id>                 the bot pull request adding the summaries

  plan.py   the subjects, from the settings (and their diff)
  run.py    Inspect through the door, thresholds, evidence (write-once), a summary per outcome; exit 0 passed, 1 failed, 2 other
  keys.py   the eval keys: environment, or Secret Manager with the runner's identity
  pr.py     the bot pull request
"""
