"""Patterns the code itself checks (guard rails, not a brain): a stop request takes effect at once,
and a discount is only allowed when the prospect asked about price or a discount."""
from __future__ import annotations

import re

STOP = re.compile(r"\b(stop (emailing|e-?mailing|contacting|writing|messaging)|unsubscribe|leave me alone|remove me|"
                  r"take me off|do not (contact|email|e-?mail|write)|don'?t (contact|email|e-?mail|write)|no more (emails|messages)|opt[- ]?out)\b", re.I)
PRICE_ASK = re.compile(r"(\d+(?:\.\d+)?)\s?%|\b(discount|cheaper|lower (the )?price|better price|deal|price|pricing|cost|"
                       r"how much|quote|budget|afford|expensive)\b", re.I)
