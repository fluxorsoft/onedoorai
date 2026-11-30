"""The correlation id's form, without Inspect: the gate and the dashboard make the same id from a .eval log."""
import re

KEY = "onedoorai_cid"  # in the sample's Store, and so in the .eval log
HEADER = "X-Task-Id"
MAX = 64  # the door's rule for X-Task-Id: 1 to 64 of A-Za-z0-9._:-
EVAL_ID_MAX = 22  # an Inspect eval id is 22 characters; a longer one is cut, so the sample's uuid is always whole
_UNSAFE = re.compile(r"[^A-Za-z0-9_:-]")


def correlation_id(eval_id, sample_uuid):
    """The id for one sample: "<eval id>.<sample uuid>", within the door's X-Task-Id rule. Characters outside it become
    "-"; the eval id is cut to 22 characters, then the whole to 64."""
    left = _UNSAFE.sub("-", str(eval_id or "noeval"))[:EVAL_ID_MAX]
    right = _UNSAFE.sub("-", str(sample_uuid or ""))
    return f"{left}.{right}"[:MAX]
