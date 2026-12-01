"""Saved short lists of attackers and targets (data/lists.json), so an operation can be built up over time.

Entries are stored as the text the user typed (spec plus optional unit / Tournament Square level) and are
resolved against the village data when a plan is calculated, so newer map data is picked up automatically.
"""
import json
from pathlib import Path

KINDS = ("attackers", "targets")


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def get(path, server, kind):
    return list(_load(path).get(server, {}).get(kind, []))


def _save(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def add(path, server, kind, spec, unit=None, ts=None, bump=None):
    """Add an entry; adding the same spec again replaces it (so you can fix a unit or TS level). Returns True if new."""
    data = _load(path)
    items = data.setdefault(server, {}).setdefault(kind, [])
    entry = {"spec": spec, "unit": unit, "ts": ts}
    if bump:
        entry["bump"] = bump        # targets: seconds added to the operation landing time (negative = earlier)
    for i, e in enumerate(items):
        if e["spec"].lower() == spec.lower():
            items[i] = entry
            _save(path, data)
            return False
    items.append(entry)
    _save(path, data)
    return True


def remove(path, server, kind, spec):
    data = _load(path)
    items = data.get(server, {}).get(kind, [])
    keep = [e for e in items if e["spec"].lower() != spec.lower()]
    if len(keep) == len(items):
        return False
    data[server][kind] = keep
    _save(path, data)
    return True


def clear(path, server, kind):
    data = _load(path)
    data.setdefault(server, {})[kind] = []
    _save(path, data)
