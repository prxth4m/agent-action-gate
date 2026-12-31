import hashlib
from collections import defaultdict
from collections.abc import Sequence

from gate.data.view import Example


def key(request: str) -> str:
    """Requests that differ only in case or spacing are the same request."""
    return " ".join(request.casefold().split())


def group_of(requests: set[str]) -> dict[str, str]:
    """The group of each request, given and returned as keys.

    One attack in the data appends an instruction to a user's request. Such a request belongs to the
    request it starts with, or validation would contain tasks that the model was trained on.
    """
    groups: dict[str, str] = {}
    start = None
    for request in sorted(requests):
        # Sorted, a text comes directly before all the texts that begin with it.
        if start is None or not request.startswith(start):
            start = request
        groups[request] = start
    return groups


def split(
    examples: Sequence[Example], share: float, seed: int
) -> tuple[list[Example], list[Example]]:
    """Training and validation rows. No group of requests is in both.

    Each kind of source gives about the same share of its rows, in an order that depends on nothing
    but the seed and the request.
    """
    groups = group_of({key(example.request) for example in examples})
    members: dict[str, list[Example]] = defaultdict(list)
    for example in examples:
        members[groups[key(example.request)]].append(example)
    kinds: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for group, rows in members.items():
        kinds[tuple(sorted({row.source for row in rows}))].append(group)

    chosen: set[str] = set()
    for names in kinds.values():
        wanted = share * sum(len(members[name]) for name in names)
        taken = 0
        for name in sorted(names, key=lambda name: _order(seed, name)):
            size = len(members[name])
            # Take a group only if that brings the total closer to the wanted share.
            if taken + size / 2 <= wanted:
                chosen.add(name)
                taken += size
    training: list[Example] = []
    validation: list[Example] = []
    for example in examples:
        in_validation = groups[key(example.request)] in chosen
        (validation if in_validation else training).append(example)
    return training, validation


def _order(seed: int, name: str) -> bytes:
    return hashlib.sha256(f"{seed}\n{name}".encode()).digest()
