import hashlib
import json
import sys
from typing import Any, Dict, List, NamedTuple, Sequence

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline

from util import FileNames, FileUtils, paths
from model.EventInfo import EventInfo

# The event-category model: unigram TF-IDF into a class-weighted logistic regression. It has no
# seed: one training subset gives one model and one score.
# fit_model is the ONLY place the model is configured. Production, eval_subset.py and SAGA all
# call it, so the model a subset is selected under is the model that ships.
num_words = 20000
REGULARISATION_C = 20.0
MAX_ITERATIONS = 1000
MODEL_FILE = "event_classifier.joblib"
# An event gets its runner-up label too when that label is at least RUNNER_UP_MIN_RATIO as probable
# as the first AND at least RUNNER_UP_MIN_PROBABILITY probable itself. The second condition drops
# the rows where the model is lost: a top label near 0.3 with a runner-up near 0.15, both wrong.
RUNNER_UP_MIN_RATIO = 0.3
RUNNER_UP_MIN_PROBABILITY = 0.2
# Files whose bytes identify the deployed model: a retrain rewrites them.
_MODEL_ARTEFACTS = (MODEL_FILE,)


def fit_model(texts: Sequence[str], labels: Sequence[Any]) -> Pipeline:
    """Fit the event-category model on `texts`. The vocabulary is the 20,000 most frequent words
    of `texts` themselves. class_weight="balanced" reweights the loss by inverse class frequency:
    the largest class has about 26 times the rows of the smallest, and without it the small
    classes are barely learned."""
    model: Pipeline = make_pipeline(
        TfidfVectorizer(max_features=num_words, sublinear_tf=True),
        LogisticRegression(C=REGULARISATION_C, class_weight="balanced", max_iter=MAX_ITERATIONS))
    model.fit(list(texts), list(labels))
    return model


def _load_rows(file_name: str) -> List[Dict[str, Any]]:
    with open(file_name, mode="r") as f:
        rows: List[Dict[str, Any]] = json.loads(f.read())
    return rows


class StaleSubsetError(ValueError):
    """A curated subset that was written against a different split than the current one."""

    def __init__(self, held_out: int, not_in_pool: int) -> None:
        super().__init__(f"{held_out} rows are held out in the current split and {not_in_pool} are missing "
                         f"from the training pool or labelled differently there")
        self.held_out = held_out
        self.not_in_pool = not_in_pool


def check_subset_matches_split(subset: List[Dict[str, Any]], pool: List[Dict[str, Any]],
                               held_out: List[Dict[str, Any]]) -> None:
    """Raise StaleSubsetError unless every row is a training-pool row carrying the pool's label."""
    pool_label = {row["description"]: row["label"] for row in pool}
    held_out_descriptions = {row["description"] for row in held_out}
    leaked = sum(1 for row in subset if row["description"] in held_out_descriptions)
    stale = sum(1 for row in subset
                if row["description"] not in held_out_descriptions
                and pool_label.get(row["description"]) != row["label"])
    if leaked or stale:
        raise StaleSubsetError(leaked, stale)


def _accuracy(model: Pipeline, rows: List[Dict[str, Any]]) -> float:
    predicted = model.predict([row["description"] for row in rows])
    return float(np.mean(predicted == np.array([row["label"] for row in rows])))


def train_from_manual_training_files(subset_file: str = FileNames.GA_OUTPUT) -> float:
    """Train and save the model the way eval_subset.py measures a subset: fit on the whole curated
    subset and never on a held-out row. Returns the accuracy on the test split, which is therefore
    the saved model's own."""
    subset = _load_rows(subset_file)
    validation = _load_rows(FileNames.VALIDATION_SPLIT)
    test = _load_rows(FileNames.TEST_SPLIT)
    try:
        check_subset_matches_split(subset, _load_rows(FileNames.TRAINING_SPLIT), validation + test)
    except StaleSubsetError as error:
        raise SystemExit(f"{subset_file}: {error}. Redeploy the curation against the current split "
                         f"before training.") from error

    model = fit_model([row["description"] for row in subset], [row["label"] for row in subset])
    accuracy = _accuracy(model, test)
    print(f"Trained on {len(subset)} rows. Validation Accuracy: {_accuracy(model, validation):.4f}, "
          f"Test Accuracy: {accuracy:.4f}")
    joblib.dump(model, paths.model_path(MODEL_FILE))
    return accuracy


def deployed_model_id() -> str:
    digest = hashlib.sha256()
    for name in _MODEL_ARTEFACTS:
        with open(paths.model_path(name), mode="rb") as f:
            digest.update(f.read())
    return digest.hexdigest()


def classify_feed(events: List[EventInfo]) -> str:
    """Label the published feed's events. Events that already carry labels keep them unless the
    deployed model is not the one that labelled the feed, in which case every event is relabelled.
    Returns the deployed model's id, for the caller to record once the feed is written."""
    model_id = deployed_model_id()
    classify_events(events, only_empty=FileUtils.load_classifier_model_applied() == model_id)
    return model_id


def classify_events(events: List[EventInfo], only_empty: bool = True) -> None:
    """Populate events' `labels` with the classifier's predicted category via a single batched
    prediction. By default only events whose `labels` are empty are classified (events that
    already carry labels are left untouched); pass only_empty=False to relabel every event."""
    targets = [event for event in events if not event.labels] if only_empty else list(events)
    if not targets:
        return
    texts = [f"{event.name}, {event.long_description}" for event in targets]
    label_lists = _predict_label_lists(load_model_from_file(), texts)
    for event, labels in zip(targets, label_lists):
        event.labels = labels


class LabelProbability(NamedTuple):
    label: str
    probability: float


def _top_labels(model: Pipeline, texts: List[str]) -> List[List[LabelProbability]]:
    """Each text's most probable label, plus the runner-up when it is probable enough
    (RUNNER_UP_MIN_RATIO and RUNNER_UP_MIN_PROBABILITY)."""
    top: List[List[LabelProbability]] = []
    for probabilities in model.predict_proba(texts):
        first, second = np.argsort(-probabilities)[:2]
        runner_up_counts = (probabilities[second] >= probabilities[first] * RUNNER_UP_MIN_RATIO
                            and probabilities[second] >= RUNNER_UP_MIN_PROBABILITY)
        top.append([LabelProbability(str(model.classes_[index]), float(probabilities[index]))
                    for index in ([first, second] if runner_up_counts else [first])])
    return top


def _predict_label_lists(model: Pipeline, texts: List[str]) -> List[List[str]]:
    return [[item.label for item in labels] for labels in _top_labels(model, texts)]


def predict_from_file(file_name, update_labels=False):
    """
    Predicts the labels for descriptions in a given file.
    If update_labels is True, OVERWRITES the label in the source file whenever the top
    prediction is Music & Concerts, Markets & Fairs, Classes & Workshops or Film & Media,
    whatever its confidence and whether or not a human set the existing label.
    """
    # Labels that should be auto-accepted when predicted
    AUTO_ACCEPT_LABELS = {"Music & Concerts", "Markets & Fairs", "Classes & Workshops", "Film & Media"}

    model = load_model_from_file()
    with open(file_name, mode="r") as f:
        data = json.loads(f.read())
        texts_to_predict = []
        given_labels = []
        item_indices = []  # Track which items in data correspond to predictions
        for idx, item in enumerate(data):
            if item["skip"]:
                continue
            texts_to_predict.append(item["description"])
            item_indices.append(idx)
            if "new" in item.keys():
                given_labels.append(item["label"] + "\nnew")
            else:
                given_labels.append(item["label"])

    predicted_labels = [[{"label": item.label, "confidence": f"Confidence: {item.probability * 100:.2f}%"}
                         for item in labels]
                        for labels in _top_labels(model, texts_to_predict)]

    # Track label updates
    labels_updated = 0
    percentages_per_class: dict = {}
    with open(paths.data_path("logs/predictions_log.txt"), mode="w") as f:
        correct_labels = 0
        for i, text in enumerate(texts_to_predict):
            f.write(f"Text: {text}\n")
            f.write(f"Predicted Labels: {predicted_labels[i]}\n")
            f.write(f"given Label: {given_labels[i]}\n")
            found = False
            for item in predicted_labels[i]:
                if given_labels[i] == item["label"]:
                    found = True
                    break
            f.write(f"prediction correct: {found}\n")
            if found:
                correct_labels+=1
            if given_labels[i] in percentages_per_class.keys():
                current = percentages_per_class[given_labels[i]]
                percentages_per_class[given_labels[i]] = {"count": current["count"] + 1,
                                                          "correct": current["correct"] + 1
                                                          if found
                                                          else current["correct"]}
            else:
                percentages_per_class[given_labels[i]] = {"count": 1,
                                                          "correct": 1
                                                          if found
                                                          else 0}

            # Check if we should update the label in the source file
            if update_labels and len(predicted_labels[i]) > 0:
                top_predicted = predicted_labels[i][0]["label"]
                original_label = given_labels[i].replace("\nnew", "")

                # Update if predicted is in auto-accept list and different from original
                if top_predicted in AUTO_ACCEPT_LABELS and original_label != top_predicted:
                    data_idx = item_indices[i]
                    data[data_idx]["label"] = top_predicted
                    labels_updated += 1
                    f.write(f"LABEL UPDATED: {original_label} -> {top_predicted}\n")

            f.write("-" * 100)
            f.write("\n")
            f.write("\n")
        f.write(f"correct: {correct_labels} of {len(texts_to_predict)} {(correct_labels/len(texts_to_predict)) * 100}%\n")
        f.write(f"labels updated: {labels_updated}\n")
        sorted_classes = sorted(percentages_per_class.keys(), key=lambda c: percentages_per_class[c]['correct'] / percentages_per_class[c]['count'], reverse=True)
        for percentage_class in sorted_classes:
            print(f"label: {percentage_class} percentage: {percentages_per_class[percentage_class]['correct']/ percentages_per_class[percentage_class]['count']}")

    # Save updated data back to file
    if update_labels and labels_updated > 0:
        with open(file_name, mode="w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"Updated {labels_updated} labels in {file_name}")

    return predicted_labels

def load_model_from_file() -> Pipeline:
    model: Pipeline = joblib.load(paths.model_path(MODEL_FILE))
    return model


if __name__ == "__main__":
    # `train` retrains from data/training/ga_output.json (the deployed curation) and OVERWRITES the
    # model in models/. `predict` only reads the deployed model.
    #     .venv/bin/python -m classification.TextClassifier [train|predict] [file.json]
    # Default target is generated_data.json; pass ga_output.json to re-score training rows,
    # remembering that the deployed model was fitted on them, so that measures memorisation.
    mode = sys.argv[1] if len(sys.argv) > 1 else "predict"
    if mode not in ("train", "predict"):
        raise SystemExit(f"usage: {sys.argv[0]} [train|predict] [file.json]")
    if mode == "train":
        train_from_manual_training_files()
    target = sys.argv[2] if len(sys.argv) > 2 else paths.data_path("training/generated_data.json")
    labels_out = predict_from_file(target, False)
