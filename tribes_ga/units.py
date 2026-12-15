"""The coarse genome layout: what a tribe's genes switch on and off.

A gene is a UNIT of training-pool rows, not a single row. Per class, the pool is split into rows that are
always kept and units the search may keep or drop:

* the extra copies of a near-duplicate group (rows of one event scraped several times, all with the same
  label): the group's first row is always kept, one gene keeps or drops the rest;
* one side of a near-duplicate group whose rows disagree on the label: one gene per label in the group;
* a one-off live row whose label the out-of-fold surrogate finds very unlikely (a suspected mislabel);
* every other row, a one-off live event with a plausible label, is always kept.

Why units: with one gene per row the search has ~13,600 switches and is scored on the same rows thousands of
times, so it learns which rows suit those rows and prunes towards smaller subsets that do worse on events it
has not seen. Units leave it ~1,900 switches, each a curation decision: deduplicate, settle a label
conflict, drop a suspect label. Rows collected from archives (``Dataset.ENRICHMENT_KEY``) follow the same
rules as scraped rows: sharing a website says nothing about whether two events are alike.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
from sklearn.linear_model import LogisticRegression

from classification import Dataset as ds

# A one-off live row is a suspected mislabel when the out-of-fold surrogate gives its own label less than this
# probability. 0.05 marks 84 of the 8,510 one-off scraped rows; 0.10 would mark 470, too many to be mislabels.
SUSPECT_MAX_PROBABILITY = 0.05


@dataclass(frozen=True)
class ClassLayout:
    """One class's rows: those always kept, and the units its tribe's genes switch."""
    fixed: np.ndarray
    units: Tuple[np.ndarray, ...]
    kinds: Tuple[str, ...]

    def rows(self, bits: np.ndarray) -> np.ndarray:
        """Global pool indices kept by a genome's expressed bits."""
        kept = [self.fixed] + [unit for unit, bit in zip(self.units, bits) if bit]
        return np.concatenate(kept)

    def bits_from_rows(self, row_mask: np.ndarray) -> np.ndarray:
        """The genome closest to a pool row mask: a unit is on when most of its rows are. The always-kept
        rows cannot be switched off, so a mask that drops some of them maps to a genome that keeps them."""
        return np.array([int(row_mask[unit].mean() >= 0.5) for unit in self.units], dtype=np.int8)


def _suspects(in_group: np.ndarray) -> np.ndarray:
    """One-off rows whose label the out-of-fold surrogate finds very unlikely."""
    labels = ds.pool_labels
    probability = np.zeros(labels.shape[0])
    for train, held in ds.POOL_FOLDS:
        model = LogisticRegression(solver="liblinear", random_state=ds.CV_SEED, max_iter=100,
                                   class_weight="balanced").fit(ds.X_pool[train], labels[train])
        column = {c: j for j, c in enumerate(model.classes_)}
        proba = model.predict_proba(ds.X_pool[held])
        probability[held] = [proba[k, column[labels[i]]] if labels[i] in column else 0.0
                             for k, i in enumerate(held)]
    return (~in_group) & (probability < SUSPECT_MAX_PROBABILITY)


def class_layouts() -> List[ClassLayout]:
    """The genome layout of every class, in class order. Deterministic for a given split."""
    labels = ds.pool_labels
    groups = np.asarray(ds.training_group_ids)
    n = labels.shape[0]
    group_size = Counter(groups.tolist())
    in_group = np.array([group_size[g] > 1 for g in groups])
    group_labels: Dict[int, set] = defaultdict(set)
    for i in range(n):
        group_labels[int(groups[i])].add(int(labels[i]))
    suspect = _suspects(in_group)

    units: List[Dict[Tuple[str, object], List[int]]] = [defaultdict(list) for _ in range(ds.num_classes)]
    fixed: List[List[int]] = [[] for _ in range(ds.num_classes)]
    representative_taken: set = set()
    for i in range(n):
        c, g = int(labels[i]), int(groups[i])
        if in_group[i] and len(group_labels[g]) > 1:
            units[c][("conflict", g)].append(i)
        elif in_group[i]:
            if g in representative_taken:
                units[c][("copies", g)].append(i)
            else:
                representative_taken.add(g)
                fixed[c].append(i)
        elif suspect[i]:
            units[c][("suspect", i)].append(i)
        else:
            fixed[c].append(i)

    layouts = []
    for c in range(ds.num_classes):
        keys = sorted(units[c], key=lambda k: (k[0], str(k[1])))
        layouts.append(ClassLayout(fixed=np.array(fixed[c], dtype=np.int64),
                                   units=tuple(np.array(units[c][k], dtype=np.int64) for k in keys),
                                   kinds=tuple(k[0] for k in keys)))
    return layouts
