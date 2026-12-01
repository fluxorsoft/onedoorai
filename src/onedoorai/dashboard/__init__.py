"""The OneDoorAI dashboard (onedoorai[dashboard]): a read-only view of the catalogue, the eval runs and their evidence,
approvals, the guardrail scorecard, quality per pound, the retirement watch, one sample's calls, and the adapters.

It writes nothing: approvals are pull requests, and the settings, the evidence store and the cost sink are only read,
through the adapter interfaces. Sign-in is the front door's (auth.py). See docs/DASHBOARD.md.
"""
