"""Small, deterministic repository for a code graph demonstration."""


def apply_event(seen, event_id, units):
    if event_id in seen:
        if seen[event_id] != units:
            raise ValueError("conflicting replay")
        return 0
    seen[event_id] = units
    return units


def total(events):
    seen = {}
    return sum(apply_event(seen, key, value) for key, value in events)


if __name__ == "__main__":
    assert total([("a", 12), ("a", 12), ("b", 3)]) == 15
