"""Score curated subsets on the clean holdout: the production model (TextClassifier.fit_model) is
fitted on each subset and scored on the validation and test splits. The model has no seed, so each
subset has exactly one score.

    .venv/bin/python eval_subset.py <subset.json> [<subset.json> ...]

With no arguments it scores the deployed curation, the one before it, and the full pool. Writes
data/training/eval_<subset name>.json per subset. Does NOT overwrite the deployed model.

Reading the numbers: the test split has ~620 rows, so accuracy carries about ±0.017 of sampling
error, and one row is ~2.6 points of a class's recall — read per-class differences in rows."""
import json
import os
import sys
from typing import Any, Dict, List

os.environ["RICH_FEATURES"] = "0"
import numpy as np
from sklearn.metrics import recall_score

from classification import Dataset as ds
from classification import TextClassifier
from util import FileNames, paths

DEFAULT_SUBSETS = [FileNames.GA_OUTPUT, paths.data_path("training/ga_output_backup.json"),
                   ds.training_file_name]
CLASSES = [str(c) for c in ds._label_encoder.classes_]


def evaluate(subset_path: str) -> Dict[str, Any]:
    with open(subset_path) as f:
        rows: List[Dict[str, Any]] = json.load(f)
    # A subset is a set of POOL rows. A file written before a split rebuild can hold rows that are now
    # held out, or twins of them that the split leaves out of training on purpose; either inflates
    # the score, so this stops instead of warning. Re-filter the file against the pool to fix it.
    pool_label = {d["description"]: d["label"] for d in ds._training}
    outside = sum(1 for r in rows if r["description"] not in pool_label)
    if outside:
        raise SystemExit(f"{subset_path}: {outside} of {len(rows)} rows are not training-pool rows "
                         f"(held-out rows or their twins). Re-filter it against {ds.training_file_name}.")
    texts = [r["description"] for r in rows]
    # The pool supplies the label, so a subset written before a relabel is scored the way SAGA scores it.
    model = TextClassifier.fit_model(texts, ds._label_encoder.transform([pool_label[t] for t in texts]))
    val_pred, test_pred = model.predict(ds._val_desc), model.predict(ds._test_desc)
    recalls = recall_score(ds.test_labels, test_pred, labels=np.arange(ds.num_classes), average=None,
                           zero_division=0)
    return {"subset": os.path.basename(subset_path), "rows": len(rows),
            "model": {"vocab": TextClassifier.num_words, "C": TextClassifier.REGULARISATION_C,
                      "max_iter": TextClassifier.MAX_ITERATIONS},
            "val_acc": float(np.mean(val_pred == ds.val_labels)),
            "test_acc": float(np.mean(test_pred == ds.test_labels)),
            "test_balanced": float(recalls.mean()),
            "test_min_class_recall": float(recalls.min()),
            "test_min_class": CLASSES[int(recalls.argmin())],
            "test_per_class_recall": {c: round(float(v), 4) for c, v in zip(CLASSES, recalls)}}


def main() -> None:
    for subset_path in sys.argv[1:] or DEFAULT_SUBSETS:
        result = evaluate(subset_path)
        tag = os.path.splitext(os.path.basename(subset_path))[0]
        out = paths.data_path(f"training/eval_{tag}.json")
        with open(out, "w") as f:
            json.dump(result, f, indent=2)
        print(f"[eval] {result['subset']:45} rows={result['rows']:6d} val={result['val_acc']:.4f} "
              f"TEST={result['test_acc']:.4f} balanced={result['test_balanced']:.4f} "
              f"min-class={result['test_min_class_recall']:.3f} ({result['test_min_class']}) -> {out}", flush=True)


if __name__ == "__main__":
    main()
