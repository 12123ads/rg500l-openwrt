"""Strict JSON reader for signed manifests."""
import json

from kernel.mtk import require


def unique(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "duplicate manifest field")
    return values


def load(path, limit=65536):
    from . import upgrade
    return json.loads(upgrade.read(path, limit), object_pairs_hook=unique)
