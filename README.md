# Wellington Events Scrapper

A comprehensive event aggregation and classification system for Wellington, New Zealand. This project combines web scraping from multiple event sources with machine learning-based automatic categorization using neural networks and genetic algorithm optimization.

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Architecture](#architecture)
- [Web Scraping](#web-scraping)
- [Data Generation](#data-generation-generatedatapy)
- [Text Classifier](#text-classifier-textclassifierpy)
- [Training-Set Curation: SAGA](#training-set-curation-saga-run_sagapy)
- [Project Structure](#project-structure)
- [Data Formats](#data-formats)
- [Configuration](#configuration)
- [Workflow](#workflow)
- [Troubleshooting](#troubleshooting)

## Overview

This project scrapes event data from various Wellington event sources and classifies them into 16 categories:

| Category | Category |
|----------|----------|
| Arts & Theatre | Health & Wellness |
| Business & Networking | Hobbies & Interests |
| Classes & Workshops | Kids & Parents |
| Community & Culture | Markets & Fairs |
| Conservation & Nature | Music & Concerts |
| Festivals | Religion & Spirituality |
| Film & Media | Sports & Fitness |
| Food & Drink | Government & Politics |

## Features

- **Multi-source Scraping**: Aggregates events from 18+ Wellington event platforms
- **Automatic Classification**: linear text classifier (TF-IDF + logistic regression), ~79% on a clean held-out test set
- **Data Augmentation**: AI-generated synthetic training data support
- **Genetic Algorithm Optimization**: Finds optimal training data subsets
- **Duplicate Detection**: Identifies and handles duplicate events across sources
- **Auto-labeling**: High-confidence predictions automatically update labels

## Installation

### Prerequisites

- **Python 3.11** (required: `StrEnum` needs ≥3.11, and the pinned TensorFlow 2.15 supports up to 3.11). The version is pinned in `.python-version` and `pyproject.toml` (`requires-python`).
- Chrome/Chromium (for Selenium-based scrapers)

### Set up the environment

Create a 3.11 virtual environment at `.venv` and install the pinned dependencies:

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**PyCharm:** on first open it detects `requirements.txt` / `pyproject.toml` and offers to create the `.venv` and install everything automatically — just accept the prompt (it reads `requires-python` to pick 3.11). Run scripts **from the repo root**; auxiliary scripts run as modules, e.g. `python -m classification.TextClassifier`.

Dependencies are pinned in `requirements.txt` (the single source; `pyproject.toml` reads from it). ChromeDriver is managed automatically by `webdriver-manager`.

## Quick Start

### 1. Scrape Events

```bash
python MainScrapper.py
```

This runs all scrapers and aggregates events into `events.json`.

### 2. Generate Training Data

```bash
python GenerateData.py
```

Processes scraped events into training and unclassified datasets.

### 3. Train the Classifier

```bash
python -m classification.TextClassifier train
```

### 4. Classify Events

```bash
python -m classification.TextClassifier predict
```

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        Wellington Events Scrapper                        │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐              │
│  │  Eventbrite  │    │   Facebook   │    │  EventFinder │   ...18+     │
│  │   Scrapper   │    │   Scrapper   │    │   Scrapper   │   sources    │
│  └──────┬───────┘    └──────┬───────┘    └──────┬───────┘              │
│         │                   │                   │                       │
│         └───────────────────┼───────────────────┘                       │
│                             ▼                                           │
│                    ┌────────────────┐                                   │
│                    │  MainScrapper  │                                   │
│                    │  (Aggregator)  │                                   │
│                    └───────┬────────┘                                   │
│                            ▼                                            │
│                    ┌────────────────┐                                   │
│                    │  events.json   │                                   │
│                    └───────┬────────┘                                   │
│                            ▼                                            │
│                    ┌────────────────┐                                   │
│                    │ GenerateData   │                                   │
│                    └───────┬────────┘                                   │
│                            │                                            │
│                            ▼                                            │
│                    ┌────────────────┐                                   │
│                    │ generated_data │                                   │
│                    │     .json      │                                   │
│                    └───────┬────────┘                                   │
│                            ▼                                            │
│                 ┌─────────────────┐                                     │
│                 │    run_saga     │ (GA training-set curation)          │
│                 └────────┬────────┘                                     │
│                          ▼                                              │
│                 ┌─────────────────┐                                     │
│                 │ TextClassifier  │                                     │
│                 │ (linear model)  │                                     │
│                 └────────┬────────┘                                     │
│                          │                                              │
│                          ▼                                              │
│             ┌──────────────────────────┐                                │
│             │ event_classifier.joblib  │                                │
│             └──────────────────────────┘                                │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

## Web Scraping

### Supported Event Sources

| Scrapper | Source | Notes |
|----------|--------|-------|
| `AllEventsInScrapper` | allevents.in | General events |
| `EventbriteScrapper` | Eventbrite | Major event platform |
| `EventFinderScrapper` | EventFinder | NZ events |
| `FacebookScrapper` | Facebook Events | Social events |
| `FringeScrapper` | Fringe Festival | Arts festival |
| `HumanitixScrapper` | Humanitix | Charity events |
| `RoxyScrapper` | Roxy Cinema | Film screenings |
| `SanFranScrapper` | San Fran venue | Live music |
| `TicketekScrapper` | Ticketek | Major ticketing |
| `TicketmasterScrapper` | Ticketmaster | Major ticketing |
| `UnderTheRaderScrapper` | Under The Radar | Indie events |
| `ValhallaScrapper` | Valhalla | Venue events |
| `WellingtonHeritageFestivalScrapper` | Heritage Festival | Cultural events |
| `WellingtonHighschoolScrapper` | WHS Events | School events |
| `WellingtonNZScrapper` | Wellington.govt.nz | City events |
| `WoapScrapper` | WOAP | Food & wine festival |
| `RougueScrapper` | Rogue & Vagabond | Venue events |

### Running Scrapers

**All scrapers:**
```bash
python MainScrapper.py
```

**Individual scrapper** (run from the repo root):
```python
from scrapers import EventbriteScrapper
scrapper = EventbriteScrapper.EventbriteScrapper()
events = scrapper.fetch_events([], [])
```

**Auxiliary pipeline scripts** run as modules from the repo root, e.g.:
```bash
python -m classification.TextClassifier
python -m classification.GenerateData
```

### Scraper Output

Each scraper keeps its files in its own folder, `data/scrapers/{Source}/`:
- `data/scrapers/{Source}/events.json` - Scraped event data
- `data/scrapers/{Source}/urls.json` - Processed URLs (for deduplication)
- `data/scrapers/{Source}/banned.json` - Blocked/invalid URLs

## Data Generation (`GenerateData.py`)

The data generation module prepares training data from scraped events.

### Key Functions

#### `generate_data()`
Ingests new events from `events.json` into the single dataset `generated_data.json`:
1. Reads events with a valid `long_description` (any `eventType`)
2. Cleans descriptions by removing boilerplate ("You may also like...", "Also check out other...")
3. Deduplicates by description against the existing dataset
4. Appends new entries as `{description: "Event Name, Long Description", label: eventType}` — uncategorised events come in as `Other` for later labeling
5. Marks short entries (<110 characters) as `skip: true` to exclude from training

#### `clean_data(key, events)`
Removes noise from event descriptions by stripping:
- "You may also like the following events from..."
- "Also check out other..."

#### `count_categories()`
Prints the label distribution of `generated_data.json` to spot class imbalance.

### Data File
- `generated_data.json` - The single labeled dataset (both categorised and `Other` entries)

## Text Classifier (`TextClassifier.py`)

Unigram TF-IDF into a class-weighted logistic regression (scikit-learn). It replaced a Conv1D
network in Dec 2026: on the held-out test split the linear model scored 0.788 against the network's
0.753 (mean of 5 seeds, same training rows), and a network given the linear model as a starting
point ended exactly where it started. The linear model also has no seed, so one training subset
gives one score.

### Model (`fit_model()`)

| Parameter | Value |
|-----------|-------|
| Features | TF-IDF, unigrams, sublinear term frequency |
| Vocabulary | the 20,000 most frequent words of the training subset |
| Classifier | logistic regression, `C=20`, `class_weight="balanced"` |

`fit_model()` is the only place the model is configured. Production training, `eval_subset.py` and
SAGA all call it, so the model a subset is selected under is the model that ships.

### Training (`train_from_manual_training_files()`)

1. Loads the deployed curation `data/training/ga_output.json` and refuses it if it holds rows that
   are not in the current training pool (redeploy against the current split first)
2. Fits the model on the whole subset
3. Prints accuracy on the validation and test splits
4. Saves `models/event_classifier.joblib`

### Prediction (`predict_from_file()`)

Predicts categories for events in a file:
1. Loads the trained model
2. Returns the top 2 predictions when the second is at least 0.3 times as probable as the first and at
   least 0.20 probable itself
3. Auto-updates labels for high-confidence predictions in select categories:
   - Music & Concerts
   - Markets & Fairs
   - Classes & Workshops
   - Arts & Theatre
4. Logs predictions to `predictions_log.txt`

### Usage

```bash
.venv/bin/python -m classification.TextClassifier train     # retrain from ga_output.json, then predict
.venv/bin/python -m classification.TextClassifier predict   # predict generated_data.json
```

## Training-Set Curation: SAGA (`run_saga.py`)

SAGA (surrogate-assisted genetic algorithm) searches for the subset of labelled rows that the classifier
trains best on, without regressing any single class. It is the one GA in the repo; the older
PyGAD `DataCreator.py` and the standalone `tribes_ga` runner were removed in Sep 2026.

### How It Works

1. **Split** (`classification/Dataset.py`): one canonical, group-aware, append-stable
   train / validation / test split. Near-duplicate rows are clustered and kept in one split, and
   held-out rows never migrate as the pool grows. Rebuild after labelling with
   `python -m classification.Dataset --rebuild`.
2. **Warm start**: the deployed subset (`ga_output.json`) *and* the one before it
   (`ga_output_backup.json`) are mapped onto the pool and injected into every tribe's starting
   population, and both are always finalists, so each run can only improve on the last.
3. **Tribes** (`tribes_ga/`): one diploid population per class (cooperative coevolution). A gene is a
   **unit** of rows, not a single row (`tribes_ga/units.py`): the extra copies of a near-duplicate
   group, one label's side of a group whose rows disagree on the label, or a one-off row whose label the
   out-of-fold surrogate finds very unlikely. Every other row, a one-off event with a plausible label,
   is always kept; archive (enrichment) rows follow the same rules. That leaves ~1,900 genes where one per row gave
   ~13,600, few enough that the search cannot tune itself to the rows it is scored on.
   A fast class-weighted linear surrogate scores candidates with a shaped fitness: balanced accuracy,
   vetoed when any class's recall is more than 0.08 below the **floor**, the deployed curation's
   per-class recall. Its folds are **redrawn every generation**, so no fixed partition is scored
   thousands of times. Keeping every unit is the tribes' starting genome, and the full pool the
   fallback floor on a first run with nothing deployed.
4. **Judging in the loop**: each generation the stitched champion plus a few alternates are judged.
   Their score is balanced accuracy over all five pool folds (~13,600 rows). The production model
   (`TextClassifier.fit_model`) is also fitted on each, and a candidate is **vetoed** when any class's
   validation recall is more than `SAGA_VETO` (0.11, i.e. five or more of a class's ~38 validation
   rows) below the deployed curation's, and ranked below every other candidate when its balanced
   validation accuracy is lower than the deployed curation's. So a subset outranks the deployed one only
   when it is ahead on the pool folds and not behind on validation: two measurements with no rows in
   common, neither of which ranks subsets reliably alone. A slice the judge prefers is adopted into the search and held for `SAGA_ADOPT_HOLD`
   generations. The archive keeps the best scores.
5. **Final pick**: nothing has a seed, so nothing is re-measured: the champion is the
   highest-scoring subset among the archive, the prior curations and the full pool. It is tested once
   and persisted as `saga_champion_rows.json` + `saga_champion_mask.npy`. If nothing beats the deployed
   curation, the champion *is* the deployed curation and deploy is a no-op.
6. **Deploy** (`deploy_champion.py`, run automatically at the end unless `SAGA_DEPLOY=0`): rotates the
   current `ga_output.json` / `ga_output_combined.json` to `*_backup.json`, then writes the champion as
   `ga_output.json` (next warm start, and what `TextClassifier` trains on) and `ga_output_combined.json`
   (champion + validation + test, the tracked record of the deployment).

### Running it

```bash
cd Wellington-Events-Scrapper
python -m classification.Dataset --rebuild
nohup caffeinate -i -m ./run_saga.sh > saga_run.log 2>&1 &
# When the log prints "SAGA DONE", ga_output*.json already hold the new champion.
# Then retrain on ga_output.json:  .venv/bin/python -m classification.TextClassifier train
```

`run_saga.sh` sets the parameters below and documents why each is what it is; override any of them by
exporting the env var before calling it. Progress is checkpointed every generation to
`data/training/saga_archive_ckpt.npz` (top-10 masks) and `data/training/saga_results.json` (scores,
per-class recalls, every subset scored). The run's full state goes to `data/training/saga_state.pkl`: if
a run dies, `SAGA_RESUME=1 ./run_saga.sh` continues it from its last finished generation. While that file
exists a fresh run refuses to start; move it aside to start over. It is deleted when a run finishes.
Stopping `run_saga.sh` (time limit, Ctrl-C, `launchctl bootout`) stops the scoring workers with it.

The champion has to be ahead on the pool folds and not behind on the validation split, so most runs
keep the deployed curation. Its end-of-run `TEST=` is the number no part of the run has seen. `eval_subset.py <subset.json> ...` scores any subsets on the holdout in
seconds each.

### SAGA Parameters (env vars)

| Variable | Default | Description |
|-----------|---------|-------------|
| `SAGA_POP` | 40 | Population per class tribe |
| `SAGA_GEN` | 30 | Generations |
| `SAGA_FOLDS` | 3 | Surrogate CV folds |
| `SAGA_TOPK` | 3 | Subsets judged per generation |
| `SAGA_FINAL_TOPN` | 7 | Search-found finalists listed besides the forced ones |
| `SAGA_WARMSTART_FROM` | `ga_output,ga_output_backup` | Prior subsets to inject, comma list (`none` to disable) |
| `SAGA_DEPLOY` | 1 | Run `deploy_champion.py` at the end (`0` to only persist the champion files) |
| `SAGA_VETO` | 0.11 | Gate: veto a subset with a class this far below the deployed curation |
| `SAGA_ADOPT_HOLD` | 3 | Generations an adopted slice is protected |
| `SAGA_WORKERS` | 8 | Processes scoring the surrogate |
| `SAGA_RESUME` | 0 | `1` continues the run in `saga_state.pkl` |
| `SAGA_PREFIX` | `saga` | Artifact filename prefix (use another value for test runs) |
| `RICH_FEATURES` | 1 | Set `0` for the fast unigram surrogate |

## Project Structure

```
Wellington-Events-Scrapper/
├── MainScrapper.py              # Entry point: runs all scrapers -> events.json
├── RecoverFromLast.py           # Resume a scrape from the last-run source
│
├── scrapers/                    # One module per event source + factory/registry
│   ├── ScrapperFactory.py       # Maps a source name to its scraper class
│   ├── ScrapperNames.py         # Source name constants + active-source list
│   ├── AllEventsInScrapper.py   # allevents.in
│   ├── EventbriteScrapper.py    # Eventbrite
│   ├── EventFinderScrapper.py   # EventFinder
│   ├── FacebookScrapper.py      # Facebook Events
│   ├── FringeScrapper.py        # Fringe Festival
│   ├── HumanitixScrapper.py     # Humanitix
│   ├── RoxyScrapper.py          # Roxy Cinema
│   ├── RougueScrapper.py        # Rogue & Vagabond
│   ├── SanFranScrapper.py       # San Fran venue
│   ├── TicketekScrapper.py      # Ticketek
│   ├── TicketmasterScrapper.py  # Ticketmaster
│   ├── UnderTheRaderScrapper.py # Under The Radar
│   ├── ValhallaScrapper.py      # Valhalla
│   ├── WellingtonHeritageFestivalScrapper.py
│   ├── WellingtonHighschoolScrapper.py
│   ├── WellingtonNZScrapper.py  # Wellington.govt.nz
│   └── WoapScrapper.py          # WOAP
│
├── model/                       # Domain data models
│   ├── EventInfo.py             # Event data class
│   ├── Buger.py                 # Burger data class (Wellington on a Plate)
│   └── CategoryMapping.py       # Source-to-standard category mapping
│
├── classification/              # ML pipeline (run as: python -m classification.<name>)
│   ├── TextClassifier.py        # Event-type classifier (train/predict)
│   ├── KidFriendlyClassifier.py # Kid-friendly binary classifier
│   ├── GenerateData.py          # Build/clean training + unclassified datasets
│   ├── Dataset.py               # Canonical group-aware train/val/test split
│   └── LabelEvents.py           # Label events with the trained model
│
├── run_saga.py                  # SAGA: GA training-set curation scored by the classifier
├── run_saga.sh                  # One curation cycle, with the rationale for each setting
├── deploy_champion.py           # Champion rows -> ga_output*.json
├── eval_subset.py               # Score curated subsets on the clean holdout
├── tribes_ga/                   # GA library used by SAGA (genome, engine, fitness, stitch)
│
├── util/                        # Shared helpers and I/O
│   ├── paths.py                 # Central data/ & models/ path resolution
│   ├── FileNames.py             # Canonical file paths
│   ├── FileUtils.py             # Event file I/O
│   ├── CurrentFestivals.py      # Active festival registry
│   ├── DateFormatting.py        # Date parsing utilities
│   ├── CoordinatesMapper.py     # Geographic coordinate mapping
│   ├── Summarizer.py            # Description summarisation
│   └── tryAddLocation.py        # One-off location backfill utility
│
├── data/
│   ├── scrapers/<Source>/       # Per-scraper checkpoints: events.json, urls.json, banned.json
│   ├── training/                # Training/GA datasets (generated_data, ga_*, ...)
│   └── logs/                    # Prediction/debug logs
├── models/                      # Saved models (event_classifier.joblib, kid-friendly Keras model)
│
├── events.json                  # Published feed (aggregated events), read via raw URL
├── events_filtered.json         # Published filtered feed
├── currentFestivals.json        # Published active-festival list
├── currentFestivalDetails.json  # Published festival details (carries per-festival URLs)
├── burgers.json                 # Published feed consumed directly by the iOS client
├── wellington-fringe.json       # Published festival feed (linked from festival details)
├── heritage-festival.json       #   "
├── *-film-festival*.json         # Published Roxy festival feeds (linked from festival details)
│
├── requirements.txt
└── README.md
```

> **Published feeds stay at the repo root.** The iOS client
> (`WellingtonEventsApp`) fetches these by `raw.githubusercontent.com/.../main/<file>` URL —
> directly (`events.json`, `currentFestivals.json`, `currentFestivalDetails.json`,
> `burgers.json`) or via the `url` fields inside `currentFestivalDetails.json`. Do not move
> them into `data/`; only internal working data lives there.

## Data Formats

### Event Entry (`events.json`)

```json
{
  "id": "unique_event_id",
  "name": "Event Name",
  "venue": "Venue Name, Wellington",
  "dates": ["2026-03-15-19:30"],
  "url": "https://source.com/event",
  "source": "Eventbrite",
  "eventType": "Music & Concerts",
  "long_description": "Full event description text...",
  "imageUrl": "https://..."
}
```

### Data Entry (`generated_data.json`)

```json
{
  "description": "Event Name, Full event description text...",
  "label": "Music & Concerts",
  "skip": false,
  "new": true
}
```

**Field descriptions:**
- `description`: Concatenation of event name and long description
- `label`: One of 16 category labels
- `skip`: If `true`, excluded from training (e.g., too short)
- `new`: If `true`, newly added entry

## Configuration

### TextClassifier Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `num_words` | 20000 | Vocabulary size |
| `REGULARISATION_C` | 20 | Inverse regularisation strength of the logistic regression |
| class weighting | balanced | Loss reweighted by inverse class frequency |

### GenerateData Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `min_description_length` | 110 | Minimum characters (shorter = skipped) |
| `BOILERPLATE` | [...] | Ticketing text that does not count towards the minimum |
| `JUNK_MARKERS` | [...] | Text that marks a row as unusable |

## Workflow

### Complete Pipeline

```
┌─────────────────────────────────────────────────────────────────┐
│ STEP 1: SCRAPE EVENTS                                           │
│ $ python MainScrapper.py                                        │
│ Output: events.json                                             │
└─────────────────────────────┬───────────────────────────────────┘
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│ STEP 2: GENERATE / INGEST DATA                                  │
│ $ python -m classification.GenerateData                         │
│ Output: generated_data.json                                     │
└─────────────────────────────┬───────────────────────────────────┘
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│ STEP 3: CURATE TRAINING SET (SAGA)                              │
│ $ python -m classification.Dataset --rebuild                    │
│ $ ./run_saga.sh       (see "Training-Set Curation")             │
│ $ python deploy_champion.py                                     │
│ Output: ga_output.json, ga_output_combined.json                 │
└─────────────────────────────┬───────────────────────────────────┘
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│ STEP 4: TRAIN CLASSIFIER                                        │
│ $ python -m classification.TextClassifier train                 │
│ Output: models/event_classifier.joblib                          │
└─────────────────────────────┬───────────────────────────────────┘
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│ STEP 5: CLASSIFY EVENTS                                         │
│ $ python -m classification.TextClassifier predict               │
│ Output: predictions_log.txt, updated labels in source file      │
└─────────────────────────────────────────────────────────────────┘
```

### Manual Labeling Workflow

1. Run `python -m classification.GenerateData` to ingest new events into `generated_data.json`
2. Open `generated_data.json` and set/correct `label` fields (uncategorised events come in as `Other`)
3. Re-train the model with the updated data

## Troubleshooting

### Common Issues

**SAGA / Dataset import errors:**
Run from the repo root (or set `PYTHONPATH` to it) and rebuild the split first with
`python -m classification.Dataset --rebuild`.

**Low classifier accuracy:**
- Check category balance with `count_categories()` in GenerateData
- Add more training examples for underrepresented categories
- Try GA optimization to find better training subsets

**Scraper timeouts:**
- Check your internet connection
- Verify ChromeDriver version matches Chrome
- Some sites may have rate limiting

**Memory issues during training:**
- Reduce `num_words` vocabulary size

### Checking Training Data Quality

```python
# In GenerateData.py
count_categories()  # Shows category distribution with color coding
print_duplicates()  # Identifies conflicting labels
```

**Color codes in count_categories:**
- Green: Balanced (150 samples)
- Cyan: Below target
- Red/Yellow: Above target

### Model Not Learning

1. Verify training data is not too short (< 110 chars)
2. Check for label conflicts with `print_duplicates()`
3. Ensure sufficient examples per category (aim for 150+)
4. Review `skip` flags in training data
