"""Shaped cross-validated fitness over the shared training pool.

Data (pool, labels, folds, per-fold trainer) comes from ``classification.Dataset``. The scoring
is here so a run owns its own baseline and tolerance.

recall_c = a class's recall averaged over the folds
fitness  = mean_c(recall_c)                    # balanced accuracy (surrogate trains class-weighted)
           - penalty_weight                    # once, when ANY class has
             if recall_c < baseline_recall_c - floor_tolerance

The floor is a veto on a deep hole in one class, not a charge for every small shortfall: adding the
shortfalls of 16 classes up swamps the balanced accuracy the fitness is meant to rank by, and the
ranking then follows held-out accuracy far less well (Spearman +0.29 against +0.72 on 30 subsets).

`selected` are GLOBAL training-pool indices (into Dataset.X_pool / pool_labels).
"""
from __future__ import annotations

from concurrent.futures import Executor
from typing import List, Optional

import numpy as np
# loky (vendored in joblib, so no extra dependency) rather than multiprocessing: its workers do not
# re-import the launching script, and run_saga.py does heavy module-level work (tokenizers, padded
# arrays) that a multiprocessing "spawn" child would repeat. "fork" is unsafe once TensorFlow is loaded.
from joblib.externals.loky import get_reusable_executor
from sklearn.metrics import recall_score

from classification import Dataset as ds

# Per-fold per-class recall of the warm-start seed; the no-regression floor is
# measured against it. None until set_baseline() runs (then the floor is inactive
# and fitness is just overall_acc + reward — used while measuring the seed itself).
_baseline_fold_recall: Optional[List[np.ndarray]] = None

# CV folds used for fitness (a prefix of Dataset's fixed training folds). set_folds() lets a
# run trade fold count for speed; baseline and fitness must use the same folds.
_folds: List[np.ndarray] = list(ds.POOL_FOLDS)


# Worker processes for cv_fitness_many, or None to score in this process. Evaluations are
# independent and deterministic, so the scores are the same either way.
_executor: Optional[Executor] = None
# Seconds an idle worker survives. A worker costs ~30 s to start (it imports Dataset); between
# generations the workers idle for under a minute while the production model scores the candidates,
# so ten minutes keeps them alive through a run and lets strays of a dead run exit soon.
WORKER_IDLE_SECONDS = 600


def set_folds(n: int) -> None:
    global _folds
    _folds = list(ds.POOL_FOLDS)[:n] if n else list(ds.POOL_FOLDS)


def _init_worker(n_folds: int, baseline: Optional[List[np.ndarray]], split_fingerprint: str) -> None:
    global _baseline_fold_recall
    # A worker loads the split from disk when it starts, and workers are respawned during a run. If the
    # split was rebuilt since the run began, this worker's pool differs from the run's: refuse to score.
    if ds.SPLIT_FINGERPRINT != split_fingerprint:
        raise RuntimeError("worker loaded a different split from the run's; was the split rebuilt mid-run?")
    set_folds(n_folds)
    _baseline_fold_recall = baseline


def start_workers(n_workers: int) -> None:
    """Score cv_fitness_many batches in `n_workers` processes from now on. Call after the folds
    and the baseline are set: each worker is started with a copy of both."""
    global _executor
    _executor = get_reusable_executor(max_workers=n_workers, timeout=WORKER_IDLE_SECONDS,
                                      initializer=_init_worker,
                                      initargs=(len(_folds), _baseline_fold_recall, ds.SPLIT_FINGERPRINT))


def stop_workers() -> None:
    """Shut the worker processes down and score in this process again."""
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=True)
        _executor = None


def set_baseline(seed_indices: np.ndarray) -> None:
    """Record the seed subset's per-fold per-class recall as the no-regression floor."""
    global _baseline_fold_recall
    recalls: List[np.ndarray] = []
    for train_fold, val_fold in _folds:
        train_idx = np.intersect1d(seed_indices, train_fold)
        preds = ds.fit_predict(train_idx, val_fold)
        if preds is None:
            raise ValueError("Seed subset covers <2 classes in a training fold; cannot set baseline.")
        recalls.append(recall_score(ds.pool_labels[val_fold], preds, labels=ds.ALL_LABELS,
                                    average=None, zero_division=0))
    _baseline_fold_recall = recalls


def set_baseline_multi(subsets: List[np.ndarray]) -> None:
    """No-regression floor = per-fold, per-class ELEMENTWISE MAX of recall over several reference
    subsets (e.g. the full pool AND each previously deployed curation). A candidate is then penalised
    for dropping any class below the best recall any reference achieved on it — i.e. gated to the
    previous best, not just to all-data (added 14 Sep 2026)."""
    global _baseline_fold_recall
    per_subset: List[List[np.ndarray]] = []
    for sub in subsets:
        set_baseline(sub)
        per_subset.append(list(_baseline_fold_recall))  # type: ignore[arg-type]
    _baseline_fold_recall = [np.max([ps[f] for ps in per_subset], axis=0) for f in range(len(_folds))]


def baseline_min_recall() -> float:
    assert _baseline_fold_recall is not None
    return float(np.mean(_baseline_fold_recall, axis=0).min())


def cv_fitness(selected: np.ndarray, floor_tolerance: float, reward_weight: float,
               penalty_weight: float) -> float:
    """Mean shaped fitness of a subset over Dataset's fixed training-pool folds. Trains on
    the subset's samples outside each fold, validates on the whole fold."""
    if selected.shape[0] < 2:
        return float("-inf")
    fold_recalls: List[np.ndarray] = []
    for train_fold, val_fold in _folds:
        train_idx = np.intersect1d(selected, train_fold)
        preds = ds.fit_predict(train_idx, val_fold)
        if preds is None:
            return 0.0
        fold_recalls.append(recall_score(ds.pool_labels[val_fold], preds, labels=ds.ALL_LABELS,
                                         average=None, zero_division=0))
    recalls = np.mean(fold_recalls, axis=0)
    # BALANCED accuracy (mean per-class recall), not raw accuracy: the surrogate trains
    # class-weighted (Dataset.fit_predict), so raw accuracy would let the 3k-row classes
    # dominate the ruler. reward_weight is retained in the signature and unused.
    balanced = float(recalls.mean())
    if _baseline_fold_recall is None:
        return balanced
    floor = np.mean(_baseline_fold_recall, axis=0) - floor_tolerance
    return balanced - (penalty_weight if bool(np.any(recalls < floor)) else 0.0)


def cv_fitness_many(selections: List[np.ndarray], floor_tolerance: float, reward_weight: float,
                    penalty_weight: float) -> List[float]:
    """cv_fitness of each subset, in order; scored across the workers when start_workers has run."""
    if _executor is None:
        return [cv_fitness(selected, floor_tolerance, reward_weight, penalty_weight) for selected in selections]
    futures = [_executor.submit(cv_fitness, selected, floor_tolerance, reward_weight, penalty_weight)
               for selected in selections]
    return [future.result() for future in futures]
