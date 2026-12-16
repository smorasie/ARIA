"""How often luck alone would give a difference as big as the one seen.

Results are shuffled many times, only within each account, so an account that is better
overall can't make a strategy or hour look better. Several checks share one answer: the
chance that luck makes any of them look that strong. That stops one fluke among twenty
checks being called a pattern. The shuffles are seeded, so the same journals always
give the same answer.
"""

import math
import random
from collections import defaultdict
from dataclasses import dataclass

MOST_SHUFFLES = 4000
FEWEST_SHUFFLES = 200
_WORK = 800_000  # results times shuffles, so thousands of trades still answer quickly
_SEED = 20261216


@dataclass(frozen=True)
class Check:
    """One group against the rest, as (group, everyone compared) for each account."""

    parts: tuple[tuple[tuple[int, ...], tuple[int, ...]], ...]


@dataclass(frozen=True)
class Answer:
    chance: float | None  # None when every result is the same, so there is nothing to test
    higher: bool  # whether the group did better than the rest


def shuffles_for(count: int) -> int:
    return min(MOST_SHUFFLES, max(FEWEST_SHUFFLES, _WORK // max(count, 1)))


def test(values: list[float], strata: list[str], checks: list[Check]) -> list[Answer]:
    """Answer every check together. ``strata`` says which account each result is from."""
    if not checks:
        return []
    within = defaultdict(list)
    for index, stratum in enumerate(strata):
        within[stratum].append(index)
    centred = list(values)
    spread = {}
    for stratum, indexes in within.items():
        mean = math.fsum(values[index] for index in indexes) / len(indexes)
        for index in indexes:
            centred[index] = values[index] - mean
        squares = math.fsum(centred[index] ** 2 for index in indexes)
        spread[stratum] = squares / (len(indexes) - 1) if len(indexes) > 1 else 0.0

    prepared = []
    for check in checks:
        parts, variance = [], 0.0
        for members, everyone in check.parts:
            share = len(members) / len(everyone)
            variance += spread[strata[everyone[0]]] * len(members) * (1 - share)
            parts.append((members, everyone, share))
        prepared.append((parts, math.sqrt(variance) if variance > 1e-18 else None))

    def scores(current: list[float]) -> list[float]:
        pick, found = current.__getitem__, []
        for parts, deviation in prepared:
            total = 0.0
            if deviation:
                for members, everyone, share in parts:
                    total += sum(map(pick, members)) - share * sum(map(pick, everyone))
                total /= deviation
            found.append(total)
        return found

    seen = scores(centred)
    chooser, rounds = random.Random(_SEED), shuffles_for(len(values))
    reached = [0] * len(checks)
    current = list(centred)
    for _ in range(rounds):
        for indexes in within.values():
            mixed = [centred[index] for index in indexes]
            chooser.shuffle(mixed)
            for index, value in zip(indexes, mixed):
                current[index] = value
        strongest = max(map(abs, scores(current)))
        for position, score in enumerate(seen):
            if strongest >= abs(score) - 1e-9:
                reached[position] += 1
    return [
        Answer((count + 1) / (rounds + 1) if deviation else None, score > 0)
        for count, score, (_, deviation) in zip(reached, seen, prepared)
    ]
