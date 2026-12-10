"""The Pi baseline: pinned packages `team init` writes into the project's .pi/settings.json."""
from __future__ import annotations

# (source, tier). Pins are the versions the skill was verified against; bump deliberately.
BASELINE = (
    ("npm:pi-intercom@0.19.0", "must"),
    ("npm:@monotykamary/pi-retry@0.11.4", "must"),
    ("npm:pi-web-access@0.48.0", "recommended"),
    ("npm:pi-btw@0.9.0", "recommended"),
    ("npm:pi-model-sort@0.3.17", "recommended"),
    ("npm:pine-of-glass@0.18.4", "recommended"),
)
# Reserve so Pi's own threshold fires near 400k tokens: reserveTokens = context window - 400k.
COMPACTION_TARGET_TOKENS = 400_000


THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")


def model_base(model: str) -> str:
    """Strip a trailing `:<thinking level>` only. Model ids may contain colons themselves (`vendor/model:free`)."""
    head, sep, tail = model.rpartition(":")
    return head if sep and tail in THINKING_LEVELS else model


def name_of(source: str) -> str:
    """`npm:@scope/pkg@1.2.3` -> `npm:@scope/pkg`."""
    body = source[4:] if source.startswith("npm:") else source
    head, sep, tail = body.rpartition("@")
    name = head if sep and head else body
    return ("npm:" if source.startswith("npm:") else "") + name
