from util import paths

EVENTS = paths.root_path("events.json")
EVENTS_FILTERED = paths.root_path("events_filtered.json")
EVENTS_COPY = paths.data_path("events_copy.json")
LAST_SCRAPPER = paths.data_path("lastSrapper.txt")
CLASSIFIER_MODEL_APPLIED = paths.data_path("classifierModelApplied.txt")
CURRENT_FESTIVALS = paths.root_path("currentFestivals.json")
CURRENT_FESTIVALS_DETAILS = paths.root_path("currentFestivalDetails.json")

BURGERS_COPY = paths.root_path("burgersCopy.json")
BURGERS = paths.root_path("burgers.json")

TRAINING_SPLIT = paths.data_path("training/splits/training.json")
VALIDATION_SPLIT = paths.data_path("training/splits/validation.json")
TEST_SPLIT = paths.data_path("training/splits/test.json")
GA_OUTPUT = paths.data_path("training/ga_output.json")
