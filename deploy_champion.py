"""Deploy a SAGA champion: turn `saga_champion_rows.json` (written by run_saga.py) into the
files the classifier trains on and the next SAGA loop warm-starts from.

    data/training/ga_output.json           = champion rows (training-pool subset)     -> SAGA_WARMSTART_FROM=ga_output,
                                                                                         TextClassifier train
    data/training/ga_output_combined.json  = champion rows + validation + test rows   -> the tracked record of
                                                                                         what was deployed

Previous versions are rotated to `ga_output_backup.json` / `ga_output_combined_backup.json` first.
Replaces the writer that lived in classification/DataCreator.py (deleted 13 Sep 2026).

Usage (repo root):
    .venv/bin/python deploy_champion.py                 # from saga_champion_rows.json
    .venv/bin/python deploy_champion.py --from-mask     # rebuild rows from saga_champion_mask.npy instead
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from typing import Any, Dict, List

from classification import Dataset as ds
from classification import TextClassifier
from util import FileNames, paths

CHAMP_ROWS = paths.data_path("training/saga_champion_rows.json")
CHAMP_MASK = paths.data_path("training/saga_champion_mask.npy")
GA_OUTPUT = FileNames.GA_OUTPUT
GA_OUTPUT_BACKUP = paths.data_path("training/ga_output_backup.json")
GA_COMBINED = paths.data_path("training/ga_output_combined.json")
GA_COMBINED_BACKUP = paths.data_path("training/ga_output_combined_backup.json")


def _rotate_backup(path: str, backup_path: str) -> None:
    """Snapshot the previous deployment so the next loop can still warm-start from it."""
    if os.path.exists(path):
        shutil.copy(path, backup_path)


def _write_json(path: str, payload: List[Dict[str, Any]]) -> None:
    """Replace `path` in one step, so an interrupted deploy never leaves a truncated file."""
    temporary = f"{path}.tmp"
    with open(temporary, "w") as f:
        json.dump(payload, f, indent=2)
    os.replace(temporary, path)


def load_champion_rows(from_mask: bool) -> List[Dict[str, Any]]:
    if from_mask:
        import numpy as np
        mask = np.load(CHAMP_MASK)
        pool = ds.load_split(ds.training_file_name)
        if mask.shape[0] != len(pool):
            raise SystemExit(f"mask length {mask.shape[0]} != current training pool {len(pool)}; "
                             "the split was rebuilt since the run — use the rows file instead")
        return [pool[i] for i in np.where(mask == 1)[0].tolist()]
    with open(CHAMP_ROWS) as f:
        return json.load(f)


def main() -> None:
    rows = load_champion_rows("--from-mask" in sys.argv)
    held_out = ds.load_split(ds.validation_file_name) + ds.load_split(ds.test_file_name)
    try:
        TextClassifier.check_subset_matches_split(rows, ds.load_split(ds.training_file_name), held_out)
    except TextClassifier.StaleSubsetError as error:
        raise SystemExit(f"champion rows do not match the current split: {error}; nothing deployed. "
                         f"Re-run SAGA on the current split.") from error
    if os.path.exists(GA_OUTPUT):
        with open(GA_OUTPUT) as f:
            if json.load(f) == rows:
                print("[deploy] champion is already deployed; nothing rotated or written")
                return
    _rotate_backup(GA_OUTPUT, GA_OUTPUT_BACKUP)
    _rotate_backup(GA_COMBINED, GA_COMBINED_BACKUP)
    _write_json(GA_OUTPUT, rows)
    combined = rows + held_out
    _write_json(GA_COMBINED, combined)
    print(f"[deploy] ga_output.json={len(rows)} rows  ga_output_combined.json={len(combined)} rows "
          f"(prev versions -> *_backup.json)")


if __name__ == "__main__":
    main()
