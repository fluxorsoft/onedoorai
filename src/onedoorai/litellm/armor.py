"""Moved in 1.1.3 to onedoorai.adapters.guardrail.model_armor. This name stays the same module, so `armor.FullArmor` in a
LiteLLM config, `from onedoorai.litellm import armor` and settings such as armor.PROVIDER_TOOLS keep working unchanged."""
import sys

from ..adapters.guardrail import model_armor

sys.modules[__name__] = model_armor
