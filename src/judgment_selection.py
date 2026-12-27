"""Pick a portfolio of works for ONE geography and ONE evidence tier.

A task has at most five active indicators. Keep the best selection for each
reachable (size, proven indicators, proposed indicators) state. Processing a
whole owner at a time makes the distinct-owner tie break exact without storing
sets of identities in the state. No topic, task ID or similarity cutoff here.
"""
from dataclasses import dataclass
from itertools import groupby


@dataclass(frozen=True)
class Option:
    key: str
    owner: str
    indicators: frozenset[str]
    proven: frozenset[str] = frozenset()


def passages(ranked, requirements, limit, *, pinned=()):
    """Keep whole evidence sets before filling spare slots by lexical rank.

    One requirement per indicator, possibly several sentences per requirement.
    Only unions of complete sets need to be considered (at most 2**5).
    """
    ranked = tuple(ranked)
    fixed = frozenset(pinned)
    if limit <= 0 or len(fixed) >= limit:
        return [k for k in ranked if k in fixed][:max(0, limit)]
    needs = [frozenset(r) for r in requirements if r]
    feasible = {fixed}
    for required in needs:
        feasible.update({s | required for s in feasible if len(s | required) <= limit})

    def score(chosen):
        return (-sum(r <= chosen for r in needs), len(chosen),
                tuple(i for i, key in enumerate(ranked) if key in chosen))

    keep = min(feasible, key=score)
    return sorted(ranked, key=lambda key: key not in keep)[:limit]


def select(options, limit, *, prior=(), reserve_only=False):
    """Maximise evidenced coverage, then proposed coverage, diversity and original rank.

    Prior works are fixed, outside this budget. For the retrieval pass only
    reserve the smallest set achieving that coverage. The other slots keep
    the retrieval order. The result is always returned in input order.
    """
    options = list(options)
    if limit <= 0 or not options:
        return []
    if not reserve_only and len(options) <= limit:
        return options
    seen = {o.owner for o in prior}
    proven = frozenset().union(*(o.proven for o in prior))
    proposed = frozenset().union(*(o.indicators for o in prior))
    # Values are (-number of additional owners, ordered input positions).
    states = {(0, proven, proposed): (0, ())}
    by_owner = sorted(enumerate(options), key=lambda entry: entry[1].owner)
    for owner, entries in groupby(by_owner, key=lambda entry: entry[1].owner):
        added = {}
        for index, option in entries:
            # A path extended from states opens this owner once. Paths from
            # added can take another complementary work without a second vote.
            for paths, extra in ((tuple(added.items()), 0), (states.items(), int(owner not in seen))):
                for (size, direct, labels), (owners, positions) in paths:
                    if size >= limit:
                        continue
                    key = size + 1, direct | option.proven, labels | option.indicators
                    value = owners - extra, tuple(sorted((*positions, index)))
                    if key not in added or value < added[key]:
                        added[key] = value
        for key, value in added.items():
            if key not in states or value < states[key]:
                states[key] = value

    def score(state):
        (size, direct, labels), (owners, positions) = state
        return -len(direct), -len(labels), size if reserve_only else -size, owners, positions

    _, (_, indices) = min(states.items(), key=score)
    return [options[i] for i in indices]
