from typing import List, Optional, Set, Tuple, TextIO

from util import CurrentFestivals
from util import FileNames
from util import paths
from scrapers import ScrapperNames
from model.EventInfo import EventInfo
import json
import os
from dateutil import parser
import re
import pytz
from datetime import datetime
import requests


def is_facebook_url_expired_now(image_url: str, source: str):
    if not image_url or source != "Facebook":
        return False
    matches = re.findall(r"oe=([aA-zZ0-9]+)", image_url)
    if not matches:
        return False
    try:
        oe_hex = matches[0].split("oe=")[0]
        nz_timezone = pytz.timezone('Pacific/Auckland')
        now_nz = datetime.now(nz_timezone)
        unix_time = int(oe_hex, 16)
        utc_expiry = datetime.fromtimestamp(unix_time, pytz.utc)

        nz_expiry = utc_expiry.astimezone(nz_timezone)

        expiration = now_nz > nz_expiry
        if expiration:
            return True
        else:
            code = requests.request(url=image_url, method="GET").status_code
            valid_code = code == 200
            if valid_code:
                return False
            print(f"invalid fetch: {image_url}")
            return True
    except:
        return False


def write_to_events_file(data: List[EventInfo], file: str = FileNames.EVENTS):
    events_dict = {}

    for event in data:
        event_id = event.id
        if event_id not in events_dict:
            events_dict[event_id] = event
        else:
            if not event.image:
                continue
            events_dict[event_id] = event

    data = list(events_dict.values())
    event_types = set()
    for event in data:
        event_types.update(event.labels)
    if "Other" in event_types:
        event_types.remove("Other")
    sources = set([event.source for event in data])
    event_dicts = list(map(lambda x: x.to_dict(), sorted(data, key=lambda k: k.name.strip())))
    event_dicts = sorted(event_dicts, key=lambda k: k["name"])
    event_dicts = sorted(event_dicts, key=lambda k: parser.parse(k["dates"][0]))
    filters = {
        "sources": sorted(list(sources)),
        "eventTypes": sorted(list(event_types)),
    }
    if file == FileNames.EVENTS:
        with open(FileNames.EVENTS, "r") as f:
            with open(FileNames.EVENTS_COPY, "w") as copy:
                copy.write(f.read())
    with open(FileNames.CURRENT_FESTIVALS, "w") as f:
        json.dump(list(set(CurrentFestivals.CURRENT_FESTIVALS)), f, indent=2)
    with open(FileNames.CURRENT_FESTIVALS_DETAILS, "w") as f:
        json.dump(CurrentFestivals.CURRENT_FESTIVALS_DETAILS, f, indent=2)
    with open(file, "w") as write:
        write.write('{ "events":')
        json.dump(event_dicts, write, indent=2)
        write.write(',')
        write.write('"filters":')
        json.dump(filters, write, indent=2)
        write.write('}')


def write_last_scrapper(scrapper_name: str):
    with open(FileNames.LAST_SCRAPPER, mode="w") as f:
        f.write(scrapper_name)


def load_last_scrapper() -> str:
    with open(FileNames.LAST_SCRAPPER, mode="r") as f:
        return f.read()


def write_classifier_model_applied(model_id: str) -> None:
    with open(FileNames.CLASSIFIER_MODEL_APPLIED, mode="w") as f:
        f.write(model_id)


def load_classifier_model_applied() -> Optional[str]:
    """Id of the model that labelled the published feed, or None before the first recorded run."""
    if not os.path.exists(FileNames.CLASSIFIER_MODEL_APPLIED):
        return None
    with open(FileNames.CLASSIFIER_MODEL_APPLIED, mode="r") as f:
        return f.read()


def load_events(from_file=FileNames.EVENTS) -> List[EventInfo]:
    with open(from_file, mode="r") as f:
        events_json = json.loads(f.read())
        events_json = events_json["events"]
        events = []
        skipped = 0
        for event_json in events_json:
            event = EventInfo.from_dict(event_json)
            if event and (from_file != FileNames.EVENTS or not is_facebook_url_expired_now(event.image, event.source)):
                events.append(event)
            else:
                skipped += 1
        print(f"in: {len(events_json)}")
        print(f"out: {len(events)}")
        print(f"skipped: {skipped}")
        return events


def get_files_for_scrapper(name: str) -> Tuple[TextIO, TextIO, TextIO]:
    paths.scraper_dir(name).mkdir(parents=True, exist_ok=True)
    return (open(paths.scraper_path(name, "events.json"), mode="w"),
            open(paths.scraper_path(name, "urls.json"), mode="w"),
            open(paths.scraper_path(name, "banned.json"), mode="a"))


def _load_json_array(f: TextIO) -> list:
    cleaned = f.read().replace(',\n}', '\n}').replace(',\n]', '\n]')
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Scrapers write these arrays incrementally and close them with "]" only at the end,
        # so a run that crashed mid-write leaves a truncated file (trailing "," and no "]").
        # Recover by trimming the dangling comma and closing the array.
        text = cleaned.strip().rstrip(",")
        if text.startswith("[") and not text.endswith("]"):
            text += "]"
        return json.loads(text)


def load_from_files(name: str) -> Tuple[List[EventInfo], List, List]:
    events: List[EventInfo] = []
    urls = []
    banned_urls = []
    with open(paths.scraper_path(name, "events.json"), mode="r") as f:
        events = _load_json_array(f)
    with open(paths.scraper_path(name, "urls.json"), mode="r") as f:
        urls = _load_json_array(f)
    with open(paths.scraper_path(name, "banned.json"), mode="r") as f:
        file_text = f.read()[0:-2]
        banned_urls = json.loads(f"[{file_text}]")
    return events, urls, banned_urls


def load_banned(name: str) -> Set[str]:
    with open(paths.scraper_path(name, "banned.json"), mode="r") as f:
        file_text = f.read()[0:-2]
        return json.loads(f"[{file_text}]")


def all_event_file_names() -> List[str]:
    names = []
    for scrapper in ScrapperNames.ALL_SCRAPER_NAMES:
        names.append(paths.scraper_path(scrapper, "events.json"))
    return names
