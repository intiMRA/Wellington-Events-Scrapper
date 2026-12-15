"""Surrogate-assisted GA (SAGA) — DIPLOID COEVOLUTION + judged archive + WARM-START from prev curation.

A fast class-weighted linear surrogate ranks candidates inside each generation on cross-validation folds of the
pool; the stitched champion and two alternates are then JUDGED: ranked by balanced accuracy over all five pool
folds, and vetoed when the PRODUCTION model (classification.TextClassifier.fit_model) fitted on them loses a class
on the validation split. An archive keeps the best judged subsets. Neither model has a seed, so one subset has one
score and nothing is re-measured. On top of that sits the continual-loop
piece: inject the previous best curation (`ga_output.json`, the last DEPLOYED subset) into the search so the run
can only IMPROVE on it. Two injection points, both cheap and complementary:
  * PREV-CURATION ANCHORS: score each prior subset (deployed + backup) up front so they live in the archive and
    are finalists — the run can only replace the deployed subset by beating it. The DEPLOYED subset (the first
    warm-start source) alone defines the recall floors. The full pool is a finalist too, so "keep every row" is
    an answer the run can give.
  * POPULATION SEED: each tribe's gen-0 population gets the prior curation's per-class slice as one individual
    (next to the full-pool clone + perturbations), for crossover and mutation to refine.
Also persists the champion (mask .npy + deployable rows json) so this run is materialisable AND the NEXT loop can
warm-start from it. Honest: surrogate & model fit on TRAIN subset, selected on VAL, TEST touched once.

Launch with RICH_FEATURES=0 and PYTHONPATH=<repo>. Env: SAGA_POP/GEN/TOPK/FOLDS/SEED/OUT, plus
SAGA_WARMSTART_FROM (comma list, default "ga_output,ga_output_backup" = the deployed curation AND the one before
it; "none" disables warm-start), SAGA_SEED_ONLY_FROM (comma list, default empty: subsets that seed the gen-0
populations but are NOT anchors and NOT forced finalists), SAGA_DEPLOY (default 1: at the end run
deploy_champion.py, rotating ga_output*.json -> *_backup.json and writing the champion into ga_output*.json),
SAGA_WORKERS (processes scoring the surrogate, default 8), SAGA_VETO (the gate's deep-hole threshold),
SAGA_ADOPT_HOLD (generations an adopted slice is protected) and SAGA_RESUME (1 = continue the run whose
state file a dead run left behind).
Prior curations are always finalists, so the deployed subset is only replaced by a subset that scores higher.
"""
from __future__ import annotations

import hashlib
from collections import Counter
import json
import os
import pickle
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sklearn.metrics import accuracy_score, recall_score

from classification import Dataset as ds
from classification import TextClassifier
from tribes_ga import engine, fitness, genome, stitch, units, warmstart
from tribes_ga.config import TribesConfig
from util import paths

PREFIX = os.environ.get("SAGA_PREFIX", "saga")   # artifact name prefix (use e.g. saga_smoke for test runs)
OUT = os.environ.get("SAGA_OUT", paths.data_path(f"training/{PREFIX}_results.json"))
CHAMP_MASK_OUT = paths.data_path(f"training/{PREFIX}_champion_mask.npy")
CHAMP_ROWS_OUT = paths.data_path(f"training/{PREFIX}_champion_rows.json")
CKPT_OUT = paths.data_path(f"training/{PREFIX}_archive_ckpt.npz")   # per-gen top-10 masks
# Everything a dead run needs to carry on from its last finished generation (populations, bests, archive, RNG,
# score cache); the archive checkpoint alone can only re-seed a new run, not continue one.
STATE_OUT = paths.data_path(f"training/{PREFIX}_state.pkl")
RESUME = os.environ.get("SAGA_RESUME", "0") == "1"

POP          = int(os.environ.get("SAGA_POP", "40"))
GEN          = int(os.environ.get("SAGA_GEN", "30"))
TOPK         = int(os.environ.get("SAGA_TOPK", "3"))
FOLDS        = int(os.environ.get("SAGA_FOLDS", "3"))
# Search-found subsets listed next to the forced finalists at the end.
FINAL_TOPN   = int(os.environ.get("SAGA_FINAL_TOPN", "7"))
SEED         = int(os.environ.get("SAGA_SEED", "42"))
# Comma-separated list of data/training/<name>.json subsets to inject (14 Sep: BOTH the deployed curation and
# the previous one, which deploy_champion.py rotates into *_backup). "none" disables warm-start.
WARMSTART_FROM = os.environ.get("SAGA_WARMSTART_FROM", "ga_output,ga_output_backup")
WARMSTART_SOURCES = [w.strip() for w in WARMSTART_FROM.split(",") if w.strip() and w.strip() != "none"]
# The first warm-start source is the deployed curation: it sets the recall floors and is the subset a "KEPT"
# verdict refers to.
DEPLOYED_TAG = f"prev_{WARMSTART_SOURCES[0]}" if WARMSTART_SOURCES else None
# SEED-ONLY sources. A SAGA_WARMSTART_FROM entry is (a) an individual injected into every tribe's gen-0
# population, (b) a judged anchor in the archive and (c) a forced finalist; the FIRST entry additionally sets
# the recall floors. Sources listed here get (a) ONLY: they seed the search and can win on their merits, but are
# not forced into the final. Use for subsets we want the search to explore FROM, not ones we are protecting.
SEED_ONLY_FROM = os.environ.get("SAGA_SEED_ONLY_FROM", "")
SEED_ONLY_SOURCES = [w.strip() for w in SEED_ONLY_FROM.split(",") if w.strip() and w.strip() != "none"]
DEPLOY = os.environ.get("SAGA_DEPLOY", "1") == "1"   # run deploy_champion at the end (prev -> *_backup, champ -> main)
FULL_POOL_TAG = "full_pool"
# Processes scoring surrogate candidates. The surrogate is ~70% of a generation and single-threaded;
# 8 leaves two of the ten performance cores free.
WORKERS = int(os.environ.get("SAGA_WORKERS", "8"))
# Generations an adopted slice is protected from the tribe's surrogate champion, which always outranks its own
# runner-up on the surrogate and would otherwise displace the adoption at once. Short, because one adoption rests
# on one comparison of two subsets that differ in a single class's rows.
ADOPT_HOLD = int(os.environ.get("SAGA_ADOPT_HOLD", "3"))
# Most genes one mutation may flip, as a share of the tribe's class size. 0.14 keeps the largest class at the
# 400-gene maximum it had (400 of ~2,900 rows) and stops the smallest (~115 rows) being re-randomised.
MUT_MAX_FRACTION = float(os.environ.get("SAGA_MUT_MAX_FRACTION", "0.14"))
# GATE. A judged subset has to win on TWO measurements that share no rows before it can outrank the deployed
# curation: its score is its balanced accuracy over all five pool folds (fitness.cv_balanced_accuracy), and it
# loses BEHIND_COST when the production model fitted on it scores lower balanced val accuracy than the deployed
# curation does. It is VETOED — VETO_COST lower, below everything else — when a class's val recall is more than
# VETO below the floor, the per-class val recall of the DEPLOYED curation (the full pool when nothing is deployed).
#
# Neither measurement ranks subsets on its own. Validation has ~38 rows per class, and its pick among one run's
# ten best subsets lost 7 test rows to the deployed curation. The pool folds are what the search itself climbs:
# in a run judged on them alone the score rose from 0.810 to 0.824 while every one of the ten best subsets fell
# below the deployed curation on test, and over that run's 57 judged subsets the score ranked AGAINST test
# accuracy (Spearman -0.58). A subset that is ahead on both is ahead on rows the search never optimised.
#
# A class has ~38 validation rows, so 0.11 vetoes a loss of FIVE or more of them (four rows is 0.105): up to
# four is within what a different validation sample would move.
VETO = float(os.environ.get("SAGA_VETO", "0.11"))
VETO_COST = 1.0   # balanced accuracy is in [0, 1], so a vetoed score sorts below every other one
BEHIND_COST = 0.5   # below every subset that matches the deployed curation on validation, above the vetoed

if ds.RICH_FEATURES:
    print("[saga] WARNING: RICH_FEATURES is ON — coev surrogate will be slow. Launch with RICH_FEATURES=0.", flush=True)

y_tr, y_va, y_te = ds.pool_labels, ds.val_labels, ds.test_labels
POOL_N = warmstart.pool_size()
NC = len(ds._label_encoder.classes_)

_score_cache: Dict[bytes, Dict] = {}          # key = the selected pool indices
_floor: Optional[np.ndarray] = None           # per-class val recall floor (set after the anchors)
_floor_bal: Optional[float] = None            # the floor subset's balanced val accuracy


def vetoed(recalls: np.ndarray, floor: Optional[np.ndarray]) -> bool:
    """True when some class's recall is more than VETO below its floor. Never with no floor yet (the anchors
    themselves are being scored)."""
    return floor is not None and bool(np.any(recalls < floor - VETO))


def behind(balanced_val: float) -> bool:
    """True when a subset's balanced val accuracy is below the deployed curation's."""
    return _floor_bal is not None and balanced_val < _floor_bal - 1e-9


def gated(r: Dict[str, Any], floor: Optional[np.ndarray]) -> float:
    """Pool-fold balanced accuracy, less VETO_COST when a class falls through the floor, else less BEHIND_COST
    when the subset is behind the deployed curation on validation (see the GATE note)."""
    if vetoed(r["recalls"], floor):
        return r["cv"] - VETO_COST
    return r["cv"] - (BEHIND_COST if behind(r["bal"]) else 0.0)


def subset_id(sel: np.ndarray) -> str:
    """Short stable name for a subset (its selected pool indices); the score cache dump uses the same name."""
    return hashlib.sha1(sel.tobytes()).hexdigest()[:12]


def _score(sel: np.ndarray, want_test: bool = False) -> Dict:
    """Judge the pool rows `sel`: the production model fitted on them and scored on validation, plus their
    balanced accuracy over the pool folds; returns {"acc","bal","recalls","min_recall","cv"[, "test","test_bal"]}."""
    key = sel.tobytes()
    if not want_test and key in _score_cache:
        return _score_cache[key]
    model = TextClassifier.fit_model([ds._train_desc[i] for i in sel.tolist()], y_tr[sel])
    pv = model.predict(ds._val_desc)
    recalls = recall_score(y_va, pv, labels=np.arange(NC), average=None, zero_division=0)
    r = {"acc": float(accuracy_score(y_va, pv)), "bal": float(recalls.mean()),
         "recalls": recalls, "min_recall": float(recalls.min()),
         "cv": _score_cache[key]["cv"] if key in _score_cache else fitness.cv_balanced_accuracy(sel)}
    if want_test:
        pt = model.predict(ds._test_desc)
        r["test"] = float(accuracy_score(y_te, pt))
        r["test_bal"] = float(recall_score(y_te, pt, labels=np.arange(NC), average=None, zero_division=0).mean())
    _score_cache[key] = {k: v for k, v in r.items() if k not in ("test", "test_bal")}
    return r


def build_prev_masks(sources: Optional[List[str]] = None,
                     seen: Optional[set] = None) -> List[Tuple[str, np.ndarray, int]]:
    """Map each subset named in `sources` (default: WARMSTART_SOURCES) onto the current pool by description. The
    pool supplies the label, so a row relabelled since the subset was written stays in its mask.
    Returns [(name, mask over POOL_N, n_hits)] for sources that exist and map at least one row; a source that is a
    duplicate of an earlier one (identical mask) is dropped so we don't inject the same individual twice.
    `seen` lets a second call (the seed-only sources) dedup against the masks the first call already produced."""
    sources = WARMSTART_SOURCES if sources is None else sources
    idx: Dict[str, int] = {d["description"]: i for i, d in enumerate(ds._training)}
    out: List[Tuple[str, np.ndarray, int]] = []
    seen = set() if seen is None else seen
    for name in sources:
        path = paths.data_path(f"training/{name}.json")
        if not os.path.exists(path):
            print(f"[saga] warm-start: {name}.json not found, skipping", flush=True); continue
        m = np.zeros(POOL_N, np.int8); hit = 0
        for r in json.load(open(path)):
            i = idx.get(r.get("description"))
            if i is not None:
                m[i] = 1; hit += 1
        if hit == 0 or m.tobytes() in seen:
            print(f"[saga] warm-start: {name}.json mapped {hit} rows / duplicate of earlier source, skipping", flush=True)
            continue
        seen.add(m.tobytes()); out.append((name, m, hit))
    return out


def _resume_config(source_masks: List[np.ndarray]) -> Dict[str, Any]:
    """Settings a resumed run must share with the run that wrote the state, including the CONTENT of the
    warm-start and seed-only files (`source_masks`): they set the surrogate floor, which is rebuilt on resume.
    GEN may grow (a resume can extend a run); the final-stage settings do not shape the search and may change."""
    return {"sources": [subset_id(np.where(m == 1)[0]) for m in source_masks], "rich_features": ds.RICH_FEATURES,
            "model": [TextClassifier.num_words, TextClassifier.REGULARISATION_C, TextClassifier.MAX_ITERATIONS],
            "surrogate": [TribesConfig.floor_tolerance, TribesConfig.penalty_weight],
            "judge": "pool folds, not behind on val",
            "genome": ["units", units.SUSPECT_MAX_PROBABILITY], "surrogate_folds": "redrawn every generation",
            "pop": POP, "topk": TOPK, "folds": FOLDS, "seed": SEED,
            "warmstart_from": WARMSTART_FROM, "seed_only_from": SEED_ONLY_FROM,
            "mut_max_fraction": MUT_MAX_FRACTION, "veto": VETO, "adopt_hold": ADOPT_HOLD}


def _save_state(state: Dict[str, Any]) -> None:
    """Write the run state atomically: a kill mid-write leaves the previous generation's state intact."""
    tmp = STATE_OUT + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, STATE_OUT)


def _load_state(source_masks: List[np.ndarray]) -> Dict[str, Any]:
    with open(STATE_OUT, "rb") as f:
        state: Dict[str, Any] = pickle.load(f)
    if state.get("split") != ds.SPLIT_FINGERPRINT:
        raise SystemExit(f"[saga] {STATE_OUT} was written against a different split; it cannot be resumed. "
                         f"Move it aside to start a new run.")
    diff = {k: (v, state["config"].get(k)) for k, v in _resume_config(source_masks).items()
            if state["config"].get(k) != v}
    if diff:
        raise SystemExit(f"[saga] resume settings differ from the saved run's (now, saved): {diff}")
    return state


def main():
    t0 = time.time()
    print(f"[saga] DIPLOID-COEV (warm-start={WARMSTART_FROM}) | pop={POP} gen={GEN} topk={TOPK} "
          f"folds={FOLDS} rich={ds.RICH_FEATURES} pool={POOL_N} nc={NC}", flush=True)
    rng = np.random.default_rng(SEED)
    if os.path.exists(STATE_OUT) and not RESUME:
        raise SystemExit(f"[saga] {STATE_OUT} holds an unfinished run. SAGA_RESUME=1 continues it; move the file "
                         f"aside to start a new run (a new run would overwrite it).")
    if RESUME and not os.path.exists(STATE_OUT):
        raise SystemExit(f"[saga] SAGA_RESUME=1 but there is no {STATE_OUT} to resume.")
    cfg = TribesConfig(diploid=True, pop_per_tribe=POP, n_folds=FOLDS, elitism=2,
                       crossover_prob=0.7, tournament_k=3, mut_genes_min=5, mut_genes_max=400,
                       mut_max_fraction=MUT_MAX_FRACTION)
    fitness.set_folds(cfg.n_folds)
    seed = warmstart.seed_mask()                 # full pool (all ones) — the tribes' gen-0 base
    seed_sel = np.where(seed == 1)[0]
    full_sel = np.arange(POOL_N)
    # The genome: per class, rows always kept plus the units of rows a gene switches (tribes_ga.units).
    layouts = units.class_layouts()
    kinds = Counter(k for layout in layouts for k in layout.kinds)
    print(f"[saga] genome: {sum(len(l.units) for l in layouts)} units ({dict(kinds)}) over "
          f"{sum(len(np.concatenate(l.units)) if l.units else 0 for l in layouts)} rows; "
          f"{sum(len(l.fixed) for l in layouts)} rows always kept", flush=True)

    _seen: set = set()
    prevs = build_prev_masks(seen=_seen)
    # Seed-only sources: injected into the populations, but NOT anchors and NOT forced finalists (see
    # SEED_ONLY_FROM above). Deduped against `prevs` via the shared `_seen`, so naming the same subset in both
    # lists injects it once, as an anchor.
    seed_only = build_prev_masks(SEED_ONLY_SOURCES, seen=_seen) if SEED_ONLY_SOURCES else []
    prev_hit = sum(h for _, _, h in prevs)
    for name, m, hit in seed_only:
        print(f"[saga] seed-only: mapped {hit} rows from {name}.json into pool ({100*hit/POOL_N:.1f}% of {POOL_N}) "
              f"— seeds the search, NOT an anchor and NOT a forced finalist", flush=True)
    for name, m, hit in prevs:
        print(f"[saga] warm-start: mapped {hit} rows from {name}.json into pool ({100*hit/POOL_N:.1f}% of {POOL_N})",
              flush=True)
    # SURROGATE FLOOR: per-class recall of the deployed curation (the first warm-start source); the full pool
    # for a first run with nothing deployed yet. A class may not drop below it (−tolerance).
    if prevs and prevs[0][0] != WARMSTART_SOURCES[0]:
        raise SystemExit(f"[saga] the deployed curation ({WARMSTART_SOURCES[0]}.json) is missing or maps no pool "
                         f"rows, so there is nothing to set the floors from. Fix it or set SAGA_WARMSTART_FROM.")
    floor_sets = [np.where(prevs[0][1] == 1)[0]] if prevs else [seed_sel]

    def use_generation_folds(gen: int) -> None:
        """Redraw the surrogate's folds for generation `gen` (-1: the initial populations) and re-measure the
        floor on them, so no fixed partition is scored thousands of times."""
        fitness.set_fold_seed(SEED * 10007 + gen + 1)
        fitness.set_baseline_multi(floor_sets)

    use_generation_folds(-1)
    print(f"[saga] surrogate floor = {prevs[0][0] if prevs else 'full_pool (no prior curation)'}; "
          f"min class recall floor={fitness.baseline_min_recall():.3f} tol={cfg.floor_tolerance}", flush=True)
    if WORKERS > 1:
        fitness.start_workers(WORKERS)

    def make_eval(c):
        def _e(cand):
            full = stitch.stitch_with(cand, c, bests, layouts, POOL_N)
            return fitness.cv_fitness(np.where(full == 1)[0], cfg.floor_tolerance,
                                      cfg.reward_weight, cfg.penalty_weight)
        return _e

    def make_batch_eval(c):
        def _e(cands):
            return fitness.cv_fitness_many(
                [np.where(stitch.stitch_with(cand, c, bests, layouts, POOL_N) == 1)[0] for cand in cands],
                cfg.floor_tolerance, cfg.reward_weight, cfg.penalty_weight)
        return _e

    def _rec(tag, gen, r, sel, msk):
        return {"tag": tag, "gen": gen, "val": r["acc"], "bal": r["bal"], "cv": r["cv"], "min_recall": r["min_recall"],
                "recalls": r["recalls"], "score": gated(r, _floor),
                "vetoed": vetoed(r["recalls"], _floor), "size": int(sel.shape[0]),
                "mask": msk.copy()}

    global _floor, _floor_bal
    archive: List[Dict] = []
    source_masks = [pm for _, pm, _ in prevs + seed_only]
    if RESUME:
        state = _load_state(source_masks)
        bests, tribe_pops, archive, hold = state["bests"], state["tribe_pops"], state["archive"], state["hold"]
        rng.bit_generator.state = state["rng"]
        _score_cache.update(state["score_cache"])
        _floor = state["floor"]
        _floor_bal = state["floor_bal"]
        start_gen = state["gen"] + 1
        print(f"[saga] RESUMED from {STATE_OUT}: generation {state['gen']} was the last finished; "
              f"archive={len(archive)} cache={len(_score_cache)}", flush=True)
    else:
        everything = [np.ones(len(layouts[c].units), np.int8) for c in range(NC)]
        bests = [genome.from_mask(everything[c], True) for c in range(NC)]
        for c in range(NC):
            bests[c].fitness = make_eval(c)(bests[c])
        tribe_pops = [engine.make_population(len(layouts[c].units), POP, everything[c], cfg, rng, make_eval(c),
                                             make_batch_eval(c))
                      for c in range(NC)]

        # WARM-START SEED: drop EACH prior curation's per-class slice into each tribe's gen-0 population
        # (replace the last perturbations, keep the full-pool clone at index 0). Guarantees the prior bests are
        # in the search from the start; elitism keeps them if they aren't beaten.
        # Seed-only sources are injected here too — this is the ONLY place they are used.
        for j, (name, pm, _) in enumerate(prevs + seed_only):
            for c in range(NC):
                ind = genome.from_mask(layouts[c].bits_from_rows(pm), cfg.diploid)
                ind.fitness = make_eval(c)(ind)
                tribe_pops[c][-(1 + j)] = ind

        # Anchors = the prior curations, deployed first. Fallback for a first run with nothing deployed: the full
        # pool itself, so a floor and a forced finalist still exist.
        anchors = [(f"prev_{name}", np.where(pm == 1)[0], pm.copy()) for name, pm, _ in prevs]
        if not anchors:
            anchors = [("prev_full_pool", full_sel, np.ones(POOL_N, np.int8))]
        for nm, sel, msk in anchors:
            r = _score(sel)
            archive.append(_rec(nm, -1, r, sel, msk))
            print(f"[saga] anchor {nm:22} cv={r['cv']:.4f} val={r['acc']:.4f} min_recall={r['min_recall']:.3f} "
                  f"size={sel.shape[0]}", flush=True)
        # FLOOR = per-class val recall of the first anchor: the deployed curation, or the full pool without one.
        _floor = archive[0]["recalls"].copy()
        _floor_bal = float(archive[0]["bal"])
        for a in archive:   # re-score the anchors against the floor so they rank comparably
            a["score"] = gated(a, _floor)
            a["vetoed"] = vetoed(a["recalls"], _floor)
        if all(a["size"] != POOL_N for a in archive):
            archive.append(_rec(FULL_POOL_TAG, -1, _score(full_sel), full_sel, np.ones(POOL_N, np.int8)))
        hold = [0] * NC
        start_gen = 0
    floor_tag = archive[0]["tag"]   # the anchors come first, the deployed curation first among them
    print(f"[saga] floor from {floor_tag}: balanced val={_floor_bal:.4f} min={_floor.min():.3f} "
          f"veto={VETO} adopt_hold={ADOPT_HOLD}", flush=True)

    for gen in range(start_gen, GEN):
        use_generation_folds(gen)
        # Scores from earlier folds are not comparable with this generation's: re-score the standing bests (all
        # of them express the same stitched mask, so one evaluation serves every tribe) and, after breeding,
        # the elites each tribe carried over.
        stitched_best = make_eval(0)(bests[0])
        for c in range(NC):
            bests[c].fitness = stitched_best
        for c in range(NC):
            tribe_pops[c] = engine.evolve(tribe_pops[c], make_eval(c), cfg, rng, make_batch_eval(c))
            carried = tribe_pops[c][:cfg.elitism]
            for ind, fit in zip(carried, make_batch_eval(c)(carried)):
                ind.fitness = fit
            champ = max(tribe_pops[c], key=lambda x: x.fitness)
            if hold[c] > 0:
                hold[c] -= 1   # an adopted slice stands; the tribe keeps evolving around it
            elif champ.fitness >= bests[c].fitness:
                bests[c] = champ.copy()

        champ_mask = stitch.stitch(bests, layouts, POOL_N)
        cands = [("champ", champ_mask, None)]
        for c in rng.choice(NC, size=min(TOPK - 1, NC), replace=False):
            ranked = sorted(tribe_pops[c], key=lambda x: x.fitness, reverse=True)
            if len(ranked) > 1:
                alt = ranked[1]
                cands.append((f"alt_c{c}", stitch.stitch_with(alt, c, bests, layouts, POOL_N), (c, alt)))

        champ_rec, best = None, None
        for desc, mask, adopt in cands:
            sel = np.where(mask == 1)[0]
            rec = _rec(f"g{gen}_{desc}", gen, _score(sel), sel, mask)
            archive.append(rec)
            if desc == "champ":
                champ_rec = rec
            if best is None or rec["score"] > best[0]:
                best = (rec["score"], adopt)
        if best[1] is not None and best[0] > champ_rec["score"]:
            c, alt = best[1]
            bests[c] = alt.copy()
            bests[c].fitness = make_eval(c)(bests[c])
            hold[c] = ADOPT_HOLD
            print(f"[saga] adopted tribe {c}'s runner-up on the pool folds; held for {ADOPT_HOLD} generations", flush=True)

        ba = max(archive, key=lambda a: a["score"])
        print(f"[saga] gen {gen:2d}/{GEN} champ: cv={champ_rec['cv']:.4f} val={champ_rec['val']:.4f} "
              f"min={champ_rec['min_recall']:.3f} score={champ_rec['score']:.4f}{' VETOED' if champ_rec['vetoed'] else ' BEHIND' if behind(champ_rec['bal']) else ''}"
              f" | archive_best score={ba['score']:.4f} val={ba['val']:.4f} (size {ba['size']}, {ba['tag']}) "
              f"cache={len(_score_cache)} t={(time.time()-t0)/60:.0f}m", flush=True)
        classes = [str(c) for c in ds._label_encoder.classes_]
        top10 = sorted(archive, key=lambda a: -a["score"])[:10]
        _KEYS = ('tag', 'gen', 'cv', 'val', 'bal', 'min_recall', 'score', 'vetoed', 'size')
        json.dump({"note": "SAGA (diploid-coev, warm-start, judged on pool folds, vetoed on validation) in progress", "gen": gen,
                   "warmstart_from": WARMSTART_FROM, "seed_only_from": SEED_ONLY_FROM, "prev_hit": prev_hit,
                   "floor": {"from": floor_tag, "veto": VETO, "per_class": dict(zip(classes, map(float, _floor)))},
                   # Per-class recalls, so a low score can be read as one deep hole or thin noise without
                   # retraining anything.
                   "archive_top": [{**{k: a[k] for k in _KEYS}, "subset_id": subset_id(np.where(a["mask"] == 1)[0]),
                                    "per_class_recall": dict(zip(classes, map(float, a["recalls"])))}
                                   for a in top10],
                   # Every subset scored so far, readable without unpickling the state.
                   "scored": [{"subset_id": subset_id(np.frombuffer(k, dtype=np.int64)),
                               "cv": v["cv"], "val": v["acc"], "bal": v["bal"],
                               "per_class_recall": dict(zip(classes, map(float, v["recalls"])))}
                              for k, v in _score_cache.items()]},
                  open(OUT, "w"), indent=2)
        # CHECKPOINT (added 13 Sep): persist the top-10 archive MASKS every generation so a crash/reboot
        # leaves a materialisable subset behind (the 9 Sep run died with val scores only, no masks).
        np.savez_compressed(CKPT_OUT, **{a["tag"]: a["mask"] for a in top10},
                            _vals=np.array([a["score"] for a in top10]),
                            _tags=np.array([a["tag"] for a in top10]),
                            _recalls=np.array([a["recalls"] for a in top10]))
        _save_state({"split": ds.SPLIT_FINGERPRINT, "config": _resume_config(source_masks), "gen": gen, "bests": bests,
                     "tribe_pops": tribe_pops, "archive": archive, "hold": hold, "rng": rng.bit_generator.state,
                     "score_cache": _score_cache, "floor": _floor, "floor_bal": _floor_bal})
    fitness.stop_workers()

    # ---- final: the champion is the best-scoring subset in the archive; TEST once on it ----
    # The prior curations and the full pool are ALWAYS listed, deployed first, and a tie keeps the earlier
    # entry: the run replaces the deployed subset only with a subset that scores strictly higher.
    uniq: Dict[bytes, Dict] = {}
    for a in archive:
        if a["tag"].startswith("prev_") or a["tag"] == FULL_POOL_TAG:
            uniq.setdefault(a["mask"].tobytes(), a)
    forced = len(uniq)
    for a in sorted(archive, key=lambda a: -a["score"]):
        if len(uniq) >= FINAL_TOPN + forced:
            break
        uniq.setdefault(a["mask"].tobytes(), a)
    finalists = list(uniq.values())
    print(f"[saga] {len(finalists)} finalists (ranked by pool-fold balanced accuracy among those not behind {floor_tag} on balanced val; "
          f"vetoed if a val class is > {VETO} below "
          f"{floor_tag})", flush=True)
    for a in finalists:
        print(f"  finalist {a['tag']:22} size={a['size']:5d} cv={a['cv']:.4f} val={a['val']:.4f} "
              f"min={a['min_recall']:.3f} worst_vs_floor={float((a['recalls'] - _floor).min()):+.3f} "
              f"SCORE={a['score']:.4f}{' VETOED' if a['vetoed'] else ' BEHIND' if behind(a['bal']) else ''}", flush=True)
    champ = max(finalists, key=lambda a: a["score"])
    champ_mask_final = champ["mask"]
    csel = np.where(champ_mask_final == 1)[0]
    _r = _score(csel, want_test=True); ft, ft_bal = _r["test"], _r["test_bal"]

    # PERSIST champion so it's deployable AND the next loop can warm-start from it.
    np.save(CHAMP_MASK_OUT, champ_mask_final)
    champ_rows = [ds._training[i] for i in csel.tolist()]
    json.dump(champ_rows, open(CHAMP_ROWS_OUT, "w"), indent=2)

    prev_anchor = next((a for a in archive if a["tag"] == DEPLOYED_TAG), None)
    classes = [str(c) for c in ds._label_encoder.classes_]
    payload = {
        "note": "SAGA diploid-coev + judged archive + warm-start (deployed + backup curations). Floors = the "
                "deployed curation's per-class recall (surrogate and model). Scores = balanced accuracy over the "
                "pool folds, marked down when the production model's balanced val acc is below the deployed "
                "curation's, vetoed when its val recall of a class falls more than the veto below that floor. "
                "Prior curations "
                "and the full pool are forced finalists; the champion is the highest score; test once. champion "
                "mask/rows persisted.",
        "config": {"engine": "diploid_coevolution", "pop": POP, "gen": GEN, "topk": TOPK, "folds": FOLDS,
                   "surrogate": "unigram TF-IDF balanced CV with a class veto (RICH_FEATURES=0)",
                   "model": {"vocab": TextClassifier.num_words, "C": TextClassifier.REGULARISATION_C,
                             "max_iter": TextClassifier.MAX_ITERATIONS},
                   "warmstart_from": WARMSTART_FROM, "seed_only_from": SEED_ONLY_FROM, "prev_hit": prev_hit,
                   "veto": VETO, "adopt_hold": ADOPT_HOLD, "floor_from": floor_tag,
                   "floor_per_class": dict(zip(classes, map(float, _floor)))},
        "champion": {"tag": champ["tag"], "size": champ["size"], "cv": champ["cv"], "val": champ["val"],
                     "bal": champ["bal"],
                     "min_recall": champ["min_recall"], "score": champ["score"],
                     "test": ft, "test_bal": ft_bal, "mask_file": CHAMP_MASK_OUT, "rows_file": CHAMP_ROWS_OUT},
        "finalists": [{**{k: a[k] for k in ('tag', 'size', 'cv', 'val', 'bal', 'min_recall', 'score', 'vetoed')},
                       "per_class_recall": {c: round(float(v), 4) for c, v in zip(classes, a["recalls"])}}
                      for a in finalists],
        "prev_curation_ref": ({"val": prev_anchor["val"], "size": prev_anchor["size"],
                               "score": prev_anchor["score"]} if prev_anchor else None),
        "pool_size": int(POOL_N),
        "archive_top": sorted(({k: a[k] for k in ('tag', 'gen', 'cv', 'val', 'bal', 'min_recall', 'score', 'vetoed',
                                                   'size')} for a in archive),
                              key=lambda a: -a["score"])[:12],
        "subsets_scored": len(_score_cache),
    }
    json.dump(payload, open(OUT, "w"), indent=2)
    # The results are written, so the run's state is no longer needed and must not block the next run (see the
    # guard at the top of main).
    if os.path.exists(STATE_OUT):
        os.remove(STATE_OUT)
    replaced = not champ["tag"].startswith("prev_")
    if replaced:
        verdict = "NEW subset beats the deployed one"
    elif champ["tag"] == DEPLOYED_TAG:
        verdict = "deployed curation KEPT (nothing beat it)"
    else:
        # 17 Sep: a prior OTHER than the deployed one won — i.e. the deployed subset is not the best thing we
        # have. Deploy still does nothing (rotating a *_backup into place is a rollback, which is the user's
        # call, not the GA's), so say so loudly instead of reporting a plain "KEPT".
        verdict = (f"ROLLBACK CANDIDATE: {champ['tag']} beat the deployed curation — nothing deployed, "
                   f"decide manually whether to promote it")
    print(f"\n[saga] CHAMPION tag={champ['tag']} size={champ['size']} cv={champ['cv']:.4f} val={champ['val']:.4f} "
          f"min={champ['min_recall']:.3f} score={champ['score']:.4f} | TEST={ft:.4f} (bal {ft_bal:.4f}) | {verdict}",
          flush=True)
    print(f"[saga] champion persisted -> {CHAMP_MASK_OUT} + {CHAMP_ROWS_OUT}", flush=True)
    print(f"[saga] wrote {OUT} wall={(time.time()-t0)/3600:.1f}h subsets_scored={len(_score_cache)}", flush=True)
    if DEPLOY and replaced:
        # prev ga_output*.json -> *_backup.json ; champion -> ga_output.json + ga_output_combined.json.
        # Next run's default warm-start injects both, so the loop can only move forward.
        import deploy_champion
        deploy_champion.main()
    elif DEPLOY:
        # 15 Sep: when the champion IS a prior curation there is nothing to deploy. Running the rotation anyway
        # copied ga_output -> ga_output_backup and destroyed the second warm-start anchor (the 8,521-row prior
        # curation was overwritten with a duplicate of the deployed one). Skip it.
        print(f"[deploy] skipped: champion is {champ['tag']}, deployed files unchanged", flush=True)
    print("SAGA DONE", flush=True)


if __name__ == "__main__":
    main()
