"""Keeping the words, by choice: for the teams in CAPTURE_TEAMS only, one log line per question and per answer.

Lines are {"message": "llm words", "team", "call_id", "direction": "question" | "answer", "text", "truncated"}. The
platform routes them to a BigQuery dataset in the team's own project, deleted after the team's `capture.days`, readable
only by its named readers, and keeps them out of the gateway project's own logs. Without CAPTURE_TEAMS this does nothing.

CAPTURE_FILE (the Azure edition): the lines go to that file instead of the console, as Container Apps sends every console
line to Log Analytics; the words sidecar (onedoorai.words) moves them to the team's own Blob container. The open edition does the same, into the team's
own bucket on SeaweedFS (onedoorai.words_open), with the teams in CAPTURE_TEAMS_FILE.
"""
import json
import os

from litellm.integrations.custom_logger import CustomLogger

from .text import everything, team_of


def _teams(environ=None):
    """CAPTURE_TEAMS, or the file CAPTURE_TEAMS_FILE (the open edition: written from the settings by clouds/vm)."""
    env = os.environ if environ is None else environ
    path = env.get("CAPTURE_TEAMS_FILE")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return set(json.load(f))
    return set(json.loads(env.get("CAPTURE_TEAMS") or "[]"))


TEAMS = _teams()
FILE = os.environ.get("CAPTURE_FILE") or None
LIMIT = 100_000  # characters per line: Cloud Logging takes up to 256 KB an entry


def line(team, call_id, direction, text):
    return {"message": "llm words", "severity": "INFO", "team": team, "call_id": call_id, "direction": direction,
            "text": text[:LIMIT], "truncated": len(text) > LIMIT}


def answer_text(response):
    """The words of a whole answer: chat choices, or the Responses API's output."""
    parts = []
    for choice in getattr(response, "choices", None) or []:
        message = getattr(choice, "message", None)
        parts += [getattr(message, "content", None) or "", getattr(message, "reasoning_content", None) or ""]
        for call in getattr(message, "tool_calls", None) or []:
            parts.append(getattr(getattr(call, "function", None), "arguments", None) or "")
    for item in getattr(response, "output", None) or []:
        for c in getattr(item, "content", None) or []:
            parts.append(getattr(c, "text", None) or "")
    return "\n".join(p for p in parts if p)


class Capture(CustomLogger):
    def __init__(self, path=None):
        super().__init__()
        self.path = path if path is not None else FILE

    def write(self, *args):
        try:
            text = json.dumps(line(*args))
            if self.path:  # opened for each line, so the sidecar may move the file away at any time
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(text + "\n")
            else:
                print(text, flush=True)
        except Exception:  # keeping words must never fail a call
            pass

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        team = team_of(data)
        if team in TEAMS:
            self.write(team, data.get("litellm_call_id"), "question", everything(data))
        return data

    async def async_post_call_success_hook(self, data, user_api_key_dict, response):
        team = team_of(data)
        if team in TEAMS:
            self.write(team, data.get("litellm_call_id"), "answer", answer_text(response))
        return response

    async def async_post_call_streaming_iterator_hook(self, user_api_key_dict, response, request_data):
        team, words = team_of(request_data), []
        async for chunk in response:
            if team in TEAMS:
                for choice in getattr(chunk, "choices", None) or []:
                    words.append(getattr(getattr(choice, "delta", None), "content", None) or "")
            yield chunk
        if team in TEAMS:
            self.write(team, request_data.get("litellm_call_id"), "answer", "".join(words))


capture = Capture()
