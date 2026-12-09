import numpy as np
from keras.preprocessing.text import tokenizer_from_json
from sklearn.preprocessing import LabelEncoder
from sklearn.utils.class_weight import compute_class_weight
from keras.preprocessing.text import Tokenizer
from keras.utils import pad_sequences, to_categorical,set_random_seed
import hashlib
import json
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import Embedding, Conv1D, GlobalMaxPooling1D, Dense
from tensorflow.config.experimental import enable_op_determinism
from keras.callbacks import EarlyStopping
from tensorflow.keras.models import load_model
import joblib
import sys
from typing import Any, Dict, List, Tuple

from util import FileNames, FileUtils, paths
from model.EventInfo import EventInfo

max_sequence_length = 1500
# MUST match cnn_eval_subset.py (CNN_EVAL_VOCAB / CNN_EVAL_CLASS_WEIGHT) and the SAGA defaults.
# These three are the configuration every subset is selected under, so when they drift from what is
# deployed, the GA's per-class recall floors protect a model that is never shipped. Raised from 2,000
# on 5 Oct 2026 for exactly that reason: a 2,000-word cap truncates the venue, artist and te reo tokens
# that separate the minority classes, leaving mostly the generic vocabulary the categories share.
num_words = 20000
embedding_dim = 400
# Files whose bytes identify the deployed model: a retrain rewrites all three.
_MODEL_ARTEFACTS = ("trained_model/variables/variables.data-00000-of-00001",
                    "tokenizer_config.json", "label_encoder.joblib")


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


def train_from_manual_training_files(subset_file: str = FileNames.GA_OUTPUT) -> float:
    """Train and save the model the way cnn_eval_subset.py measures a subset: fit on the whole
    curated subset, stop on the clean validation split, and never fit a held-out row. Returns
    the accuracy on the test split, which is therefore the saved model's own."""
    subset = _load_rows(subset_file)
    validation = _load_rows(FileNames.VALIDATION_SPLIT)
    test = _load_rows(FileNames.TEST_SPLIT)
    try:
        check_subset_matches_split(subset, _load_rows(FileNames.TRAINING_SPLIT), validation + test)
    except StaleSubsetError as error:
        raise SystemExit(f"{subset_file}: {error}. Redeploy the curation against the current split "
                         f"before training.") from error

    tokenizer = Tokenizer(num_words=num_words, oov_token="<unk>")
    tokenizer.fit_on_texts([row["description"] for row in subset])
    label_encoder = LabelEncoder()
    label_encoder.fit([row["label"] for row in subset])
    num_classes = len(label_encoder.classes_)
    set_random_seed(13453379)
    enable_op_determinism()

    def encode(rows: List[Dict[str, Any]]) -> Tuple[np.ndarray, np.ndarray]:
        sequences = tokenizer.texts_to_sequences([row["description"] for row in rows])
        return (pad_sequences(sequences, maxlen=max_sequence_length, padding='post'),
                to_categorical(label_encoder.transform([row["label"] for row in rows]), num_classes=num_classes))

    X_train, Y_train = encode(subset)
    X_val, Y_val = encode(validation)
    X_test, Y_test = encode(test)
    return train(num_classes, X_train, Y_train, X_val, Y_val, X_test, Y_test, label_encoder, tokenizer)

def train(num_classes, X_train, Y_train, X_val, Y_val, X_test, Y_test, label_encoder=None, tokenizer=None, epochs=100, verbose=1) -> float:
    model = Sequential()
    model.add(Embedding(input_dim=num_words, output_dim=embedding_dim, input_length=max_sequence_length))
    model.add(Conv1D(filters=512, kernel_size=3, activation='relu'))
    model.add(GlobalMaxPooling1D())
    model.add(Dense(units=64, activation='relu'))
    model.add(Dense(units=num_classes, activation='softmax'))

    model.compile(optimizer='adam', loss='categorical_crossentropy', metrics=['accuracy'])

    early_stopping_callback = EarlyStopping(
        monitor='val_loss',
        patience=5,
        mode='min',
        restore_best_weights=True,
        min_delta=0.0001
    )

    # Per-sample inverse-frequency weights. The class distribution is heavily skewed (the scarcest
    # class has ~115 pool rows against thousands for the largest), and without this the loss is
    # dominated by the majority classes, so the minority ones are never learned well. Reweighting
    # rather than undersampling is deliberate: this CNN is data-hungry, and cutting the majority
    # classes down to balance measured WORSE (0.737) than weighting all the data (0.752).
    # Validation is deliberately left unweighted so val_loss — what EarlyStopping monitors — keeps
    # meaning plain held-out loss, matching the eval harness.
    y_int = Y_train.argmax(axis=1)
    present = np.unique(y_int)
    weight_for = dict(zip(present.tolist(),
                          compute_class_weight("balanced", classes=present, y=y_int).tolist()))
    sample_weight = np.array([weight_for[int(c)] for c in y_int], dtype="float32")

    model.fit(
        X_train, Y_train,
        epochs=epochs,
        batch_size=32,
        validation_data=(X_val, Y_val),
        callbacks=[early_stopping_callback],
        sample_weight=sample_weight,
        verbose=verbose
    )

    loss, accuracy = model.evaluate(X_test, Y_test)
    print(f"Test Loss: {loss:.4f}, Test Accuracy: {accuracy:.4f}")
    if not label_encoder and not tokenizer:
        return accuracy
    # include_optimizer=False: Adam's m/v moment tensors are two extra copies of every trainable
    # weight (66 of 99 MB at 20k vocab) and are only needed to RESUME training. Nothing here does —
    # every retrain builds a fresh model, and load_model() is prediction-only. Keeping them tripled
    # the deployed artifact for nothing.
    model.save(paths.model_path('trained_model'), include_optimizer=False)
    tokenizer_json = tokenizer.to_json()
    with open(paths.model_path('tokenizer_config.json'), 'w', encoding='utf-8') as f:
        f.write(json.dumps(tokenizer_json, ensure_ascii=False))
    joblib.dump(label_encoder, paths.model_path('label_encoder.joblib'))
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
    classification_model, loaded_tokenizer, loaded_label_encoder = load_models_from_file()
    texts = [f"{event.name}, {event.long_description}" for event in targets]
    label_lists = _predict_label_lists(classification_model, loaded_tokenizer, loaded_label_encoder, texts)
    for event, labels in zip(targets, label_lists):
        event.labels = labels


def _predict_label_lists(classification_model, loaded_tokenizer, loaded_label_encoder, texts: List[str]) -> List[List[str]]:
    sequences = loaded_tokenizer.texts_to_sequences(texts)
    padded_sequences = pad_sequences(sequences, maxlen=max_sequence_length, padding='post')

    predictions = classification_model.predict(padded_sequences)

    label_lists = []
    for predictions_array in predictions:
        indecies = np.argpartition(predictions_array, -2)[-2:]
        indecies = indecies[np.argsort(-predictions_array[indecies])]

        if predictions_array[indecies[1]] < predictions_array[indecies[0]] * 0.5:
            indecies = indecies[:1]

        label_lists.append([str(label) for label in loaded_label_encoder.inverse_transform(indecies)])
    return label_lists
def predict_from_file(file_name, update_labels=False):
    """
    Predicts the labels for descriptions in a given file.
    If update_labels is True, OVERWRITES the label in the source file whenever the top
    prediction is Music & Concerts, Markets & Fairs, Classes & Workshops or Film & Media,
    whatever its confidence and whether or not a human set the existing label.
    """
    # Labels that should be auto-accepted when predicted
    AUTO_ACCEPT_LABELS = {"Music & Concerts", "Markets & Fairs", "Classes & Workshops", "Film & Media"}

    classification_model, loaded_tokenizer, loaded_label_encoder = load_models_from_file()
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

    sequences = loaded_tokenizer.texts_to_sequences(texts_to_predict)
    padded_sequences = pad_sequences(sequences, maxlen=max_sequence_length, padding='post')

    predictions = classification_model.predict(padded_sequences)

    predicted_labels = []
    for predictions_array in predictions:
        indecies = np.argpartition(predictions_array, -2)[-2:]
        indecies = indecies[np.argsort(-predictions_array[indecies])]

        if predictions_array[indecies[1]] < predictions_array[indecies[0]] * 0.5:
            indecies = [indecies[0]]

        if len(indecies) == 0:
            predicted_labels.append([{"label": None, "confidence": f"Confidence 0%"}])
        else:
            label_dict = [{"label": label, "confidence": f"Confidence: {predictions_array[index] * 100:.2f}%"} for label, index in zip(loaded_label_encoder.inverse_transform(indecies), indecies)]
            predicted_labels.append(label_dict)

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

def load_models_from_file():
    classification_model = load_model(paths.model_path("trained_model"), compile=False)
    with open(paths.model_path('tokenizer_config.json'), 'r', encoding='utf-8') as f:
        tokenizer_config_string = json.loads(f.read())
    loaded_tokenizer = tokenizer_from_json(tokenizer_config_string)

    loaded_label_encoder = joblib.load(paths.model_path('label_encoder.joblib'))
    return classification_model, loaded_tokenizer, loaded_label_encoder

if __name__ == "__main__":
    # `train` retrains from data/training/ga_output.json (the deployed curation), stopping on the
    # validation split, and OVERWRITES models/. `predict` only reads the deployed model.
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
