"""Head-to-head: train the production CNN (classification.TextClassifier, unchanged code path) on two
curations and score each on generated_data.json exactly as `python -m classification.TextClassifier` does.

    prev = data/training/ga_output.json          (currently deployed curation)
    saga = data/training/saga_champion_rows.json (what deploy_champion.py would deploy)

*** NOT the yardstick for choosing a subset — use cnn_eval_subset.py / run_cnn_eval.sh for that. ***
Roughly 60% of generated_data.json is each model's own training data, so the agreement rate this prints
is mostly memorisation and it is single-seed besides. Production trains the way the eval harness does, so
the test accuracy printed for each curation is one seed of what run_cnn_eval.sh reports over five; what
this script adds is the per-class view on the whole labelled corpus and the saved models themselves.

Models are saved under models/compare/<name>/ so the deployed models/trained_model is NOT touched.
Per-run prediction logs are copied to data/logs/predictions_log_<name>.txt.
Run from repo root:  .venv/bin/python -u compare_curations.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time

from classification import TextClassifier as TC
from util import FileNames, paths

REPO = os.path.dirname(os.path.abspath(__file__))
PREV = FileNames.GA_OUTPUT
CHAMP_ROWS = paths.data_path("training/saga_champion_rows.json")
GENERATED = paths.data_path("training/generated_data.json")
LOG = paths.data_path("logs/predictions_log.txt")
OUT = paths.data_path("training/compare_curations_results.json")
MODEL_ROOT = os.path.join(REPO, "models", "compare")

_orig_model_path = paths.model_path


def _use_model_dir(name: str) -> None:
    d = os.path.join(MODEL_ROOT, name)
    os.makedirs(d, exist_ok=True)
    paths.model_path = lambda n, _d=d: os.path.join(_d, n)   # TC calls paths.model_path at call time


def parse_log() -> dict:
    txt = open(LOG).read()
    m = re.search(r"correct: (\d+) of (\d+) ([\d.]+)%", txt)
    per_class = {}
    for blk in txt.split("-" * 100):
        g = re.search(r"given Label: (.*?)\nprediction correct: (True|False)", blk, re.S)
        if g:
            c = per_class.setdefault(g.group(1).strip(), {"count": 0, "correct": 0})
            c["count"] += 1; c["correct"] += g.group(2) == "True"
    return {"correct": int(m.group(1)), "total": int(m.group(2)), "acc": float(m.group(3)) / 100,
            "per_class": {k: round(v["correct"] / v["count"], 4) for k, v in sorted(per_class.items())}}


def main() -> None:
    rows = {"prev": len(json.load(open(PREV))), "saga": len(json.load(open(CHAMP_ROWS)))}
    print(f"[compare] prev={PREV} ({rows['prev']} rows)  saga={CHAMP_ROWS} ({rows['saga']} rows)", flush=True)
    results = {}
    for name, fn in (("prev", PREV), ("saga", CHAMP_ROWS)):
        t0 = time.time()
        _use_model_dir(name)
        test_acc = TC.train_from_manual_training_files(fn)
        print(f"[compare] {name}: trained in {(time.time()-t0)/60:.1f}m, test acc={test_acc:.4f}", flush=True)
        TC.predict_from_file(GENERATED, False)
        shutil.copy(LOG, paths.data_path(f"logs/predictions_log_{name}.txt"))
        r = parse_log(); r["train_rows"] = rows[name]; r["test_acc"] = test_acc
        results[name] = r
        print(f"[compare] {name}: generated_data acc={r['acc']:.4f} ({r['correct']}/{r['total']})", flush=True)
        json.dump(results, open(OUT, "w"), indent=2)
    paths.model_path = _orig_model_path
    print("[compare] per-class (prev -> saga):")
    for c in sorted(results["saga"]["per_class"]):
        p, s = results["prev"]["per_class"][c], results["saga"]["per_class"][c]
        print(f"  {c:28} {p:.3f} -> {s:.3f}  ({(s - p)*100:+.1f})")
    print(f"[compare] wrote {OUT}\nCOMPARE DONE", flush=True)


if __name__ == "__main__":
    main()
