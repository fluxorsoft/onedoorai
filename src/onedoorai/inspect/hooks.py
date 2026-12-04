"""The sample's correlation id on every model call, with public Inspect APIs only (tested with inspect_ai 0.3.292 to 0.3.294).

1. on_sample_attempt_start runs inside the sample's own task, after Inspect has made the sample's Store current. For this
   hook, sample_id is the uuid the logged EvalSample carries (the same on every retry of the sample). The id
   "<eval id>.<sample uuid>" goes into the Store (which Inspect writes to the .eval log) and into a ContextVar.
2. on_before_model_generate runs before every model call and every HTTP retry of it: the solver's, a grader role's and a
   scorer's own get_model() calls. It adds the header X-Task-Id with the id. The id comes from the Store, else from the
   ContextVar: a @subtask gets a fresh Store but inherits the ContextVar.

Not used: BeforeModelGenerate.sample_id, which is the attempt's own id rather than the logged uuid (Inspect issue 6146),
and any private API. ONEDOORAI_INSPECT_TAG=off turns the hook off.
"""
import os
from contextvars import ContextVar

from inspect_ai.hooks import BeforeModelGenerate, Hooks, SampleAttemptStart, hooks
from inspect_ai.util import store

from .ids import EVAL_ID_MAX, HEADER, KEY, MAX, correlation_id  # noqa: F401

NAME = "onedoorai_correlation"  # INSPECT_REQUIRED_HOOKS=onedoorai/onedoorai_correlation
_cid: ContextVar[str | None] = ContextVar(KEY, default=None)


def on():
    return os.environ.get("ONEDOORAI_INSPECT_TAG", "on").lower() not in ("off", "0", "false", "no")


@hooks(name=NAME, description="OneDoorAI: sends the sample's correlation id (X-Task-Id) on every model call")
class Correlation(Hooks):
    def enabled(self) -> bool:
        return on()

    async def on_sample_attempt_start(self, data: SampleAttemptStart) -> None:
        s = store()
        cid = s.get(KEY) or correlation_id(data.eval_id, data.sample_id)
        s.set(KEY, cid)
        _cid.set(cid)

    async def on_before_model_generate(self, data: BeforeModelGenerate) -> None:
        cid = store().get(KEY) or _cid.get()
        if cid:
            data.config.extra_headers = {**(data.config.extra_headers or {}), HEADER: cid}
