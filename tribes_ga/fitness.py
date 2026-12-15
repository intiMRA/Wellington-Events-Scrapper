"""Shaped cross-validated fitness over the shared training pool.

Data (pool, labels, per-fold trainer) comes from ``classification.Dataset``. The scoring is here so a run owns
its own folds, baseline and tolerance.

recall_c = a class's recall averaged over the folds
fitness  = mean_c(recall_c)                    # balanced accuracy (surrogate trains class-weighted)
           - penalty_weight                    # once, when ANY class has
             if recall_c < baseline_recall_c - floor_tolerance

The floor is a veto on a deep hole in one class, not a charge for every small shortfall: adding the
shortfalls of 16 classes up swamps the balanced accuracy the fitness is meant to rank by, and the
ranking then follows held-out accuracy far less well (Spearman +0.29 against +0.72 on 30 subsets).

The folds can be redrawn (set_fold_seed). A run redraws them every generation: scored on one fixed partition
thousands of times, the search learns which rows suit those particular folds rather than which rows help.

`selected` are GLOBAL training-pool indices (into Dataset.X_pool / pool_labels).
"""
from __future__ import annotations

from concurrent.futures import Executor
from functools import lru_cache
from typing import List, Optional, Tuple

import numpy as np
# loky (vendored in joblib, so no extra dependency) rather than multiprocessing: its workers do not
# re-import the launching script, and run_saga.py does heavy module-level work that a multiprocessing
# "spawn" child would repeat.
from joblib.externals.loky import get_reusable_executor
from sklearn.metrics import recall_score
from sklearn.model_selection import StratifiedGroupKFold

from classification import Dataset as ds

Folds = List[Tuple[np.ndarray, np.ndarray]]

# How many folds a fitness evaluation uses, and which partition they come from: None means Dataset's fixed
# POOL_FOLDS, an integer a fresh group-aware partition drawn with that seed.
_n_folds: int = len(ds.POOL_FOLDS)
_fold_seed: Optional[int] = None
# Per-class recall of the floor subset(s) on the current folds; None leaves the floor inactive (used while the
# floor subsets themselves are being measured).
_baseline: Optional[np.ndarray] = None

# Worker processes for cv_fitness_many, or None to score in this process. Evaluations are
# independent and deterministic, so the scores are the same either way.
_executor: Optional[Executor] = None
# Seconds an idle worker survives. A worker costs ~30 s to start (it imports Dataset); between
# generations the workers idle for under a minute while the production model scores the candidates,
# so ten minutes keeps them alive through a run and lets strays of a dead run exit soon.
WORKER_IDLE_SECONDS = 600


@lru_cache(maxsize=4)
def _partition(seed: Optional[int]) -> Folds:
    if seed is None:
        return [(np.asarray(t), np.asarray(v)) for t, v in ds.POOL_FOLDS]
    splitter = StratifiedGroupKFold(n_splits=len(ds.POOL_FOLDS), shuffle=True, random_state=seed)
    return [(t, v) for t, v in splitter.split(np.zeros(len(ds.pool_labels)), ds.pool_labels,
                                              groups=ds.training_group_ids)]


def _folds() -> Folds:
    return _partition(_fold_seed)[:_n_folds]


def set_folds(n: int) -> None:
    """Use `n` folds per evaluation (all of them for 0)."""
    global _n_folds
    _n_folds = n if n else len(ds.POOL_FOLDS)


def set_fold_seed(seed: Optional[int]) -> None:
    """Draw the folds from a fresh group-aware partition with this seed (None: Dataset's fixed folds). The
    baseline belongs to the folds it was measured on, so it is cleared: call set_baseline_multi again."""
    global _fold_seed, _baseline
    _fold_seed = seed
    _baseline = None


def _check_split(split_fingerprint: str) -> None:
    # A worker loads the split from disk when it starts, and workers are respawned during a run. If the
    # split was rebuilt since the run began, this worker's pool differs from the run's: refuse to score.
    if ds.SPLIT_FINGERPRINT != split_fingerprint:
        raise RuntimeError("worker loaded a different split from the run's; was the split rebuilt mid-run?")


def start_workers(n_workers: int) -> None:
    """Score cv_fitness_many batches in `n_workers` processes from now on. Each batch carries the current
    folds and baseline, so they may change between batches."""
    global _executor
    _executor = get_reusable_executor(max_workers=n_workers, timeout=WORKER_IDLE_SECONDS,
                                      initializer=_check_split, initargs=(ds.SPLIT_FINGERPRINT,))


def stop_workers() -> None:
    """Shut the worker processes down and score in this process again."""
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=True)
        _executor = None


def _fold_recalls(selected: np.ndarray, folds: Folds) -> Optional[np.ndarray]:
    """Per-class recall averaged over `folds`: trained on the subset's rows outside each fold, validated on
    the whole fold. None when a fold's training part covers fewer than two classes."""
    recalls = []
    for train_fold, val_fold in folds:
        preds = ds.fit_predict(np.intersect1d(selected, train_fold), val_fold)
        if preds is None:
            return None
        recalls.append(recall_score(ds.pool_labels[val_fold], preds, labels=ds.ALL_LABELS,
                                    average=None, zero_division=0))
    return np.mean(recalls, axis=0)


def set_baseline_multi(subsets: List[np.ndarray]) -> None:
    """No-regression floor on the current folds = per-class ELEMENTWISE MAX of recall over the reference
    subsets (normally just the deployed curation)."""
    global _baseline
    per_subset = []
    for sub in subsets:
        recalls = _fold_recalls(sub, _folds())
        if recalls is None:
            raise ValueError("A floor subset covers <2 classes in a training fold; cannot set the baseline.")
        per_subset.append(recalls)
    _baseline = np.max(per_subset, axis=0)


def baseline_min_recall() -> float:
    assert _baseline is not None
    return float(_baseline.min())


def cv_fitness(selected: np.ndarray, floor_tolerance: float, reward_weight: float,
               penalty_weight: float) -> float:
    """Shaped fitness of a subset over the current folds (see the module docstring)."""
    if selected.shape[0] < 2:
        return float("-inf")
    recalls = _fold_recalls(selected, _folds())
    if recalls is None:
        return 0.0
    # BALANCED accuracy (mean per-class recall), not raw accuracy: the surrogate trains
    # class-weighted (Dataset.fit_predict), so raw accuracy would let the 3k-row classes
    # dominate the ruler. reward_weight is retained in the signature and unused.
    balanced = float(recalls.mean())
    if _baseline is None:
        return balanced
    return balanced - (penalty_weight if bool(np.any(recalls < _baseline - floor_tolerance)) else 0.0)


def cv_balanced_accuracy(selected: np.ndarray) -> float:
    """Balanced accuracy of a subset over ALL of Dataset's fixed training-pool folds, with no floor: the
    judge a run ranks its candidates by. It rests on every pool row, where the validation split has
    ~38 rows per class."""
    recalls = _fold_recalls(selected, _partition(None))
    return 0.0 if recalls is None else float(recalls.mean())


def _cv_fitness_in_worker(selected: np.ndarray, floor_tolerance: float, reward_weight: float, penalty_weight: float,
                          n_folds: int, fold_seed: Optional[int], baseline: Optional[np.ndarray]) -> float:
    global _n_folds, _fold_seed, _baseline
    _n_folds, _fold_seed, _baseline = n_folds, fold_seed, baseline
    return cv_fitness(selected, floor_tolerance, reward_weight, penalty_weight)


def cv_fitness_many(selections: List[np.ndarray], floor_tolerance: float, reward_weight: float,
                    penalty_weight: float) -> List[float]:
    """cv_fitness of each subset, in order; scored across the workers when start_workers has run."""
    if _executor is None:
        return [cv_fitness(selected, floor_tolerance, reward_weight, penalty_weight) for selected in selections]
    futures = [_executor.submit(_cv_fitness_in_worker, selected, floor_tolerance, reward_weight, penalty_weight,
                                _n_folds, _fold_seed, _baseline)
               for selected in selections]
    return [future.result() for future in futures]
