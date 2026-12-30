"""Where did an argument value come from: the user's request, a tool's output, or nowhere?"""

from gate.origin.masking import DEFAULT_MASKED_KEYS, mask
from gate.origin.search import MAX_VALUES, find_origins, leaves, may_come_from_outputs

__all__ = [
    "DEFAULT_MASKED_KEYS",
    "MAX_VALUES",
    "find_origins",
    "leaves",
    "mask",
    "may_come_from_outputs",
]
