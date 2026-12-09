from datetime import datetime

from util import Summarizer
from util.DateFormatting import DateFormatting
import pytz
from model.CategoryMapping import CategoryMapping
from dateutil import parser
from typing import List, Optional, Dict
from util.CoordinatesMapper import CoordinatesMapper
from bs4 import BeautifulSoup

nz_tz = pytz.timezone("Pacific/Auckland")


class EventInfo:
    locationsCache: Dict[str, Optional[Dict[str, float]]] = {}

    id: str
    name: str
    image: str
    venue: str
    coordinates: Optional[Dict[str, float]]
    dates: List[str]
    displayDate: str
    url: str
    source: str
    eventType: str
    description: str
    long_description: str
    labels: List[str]

    def __init__(
            self,
            name: str,
            image: str,
            venue: str,
            dates: List[datetime],
            url: str,
            source: str,
            event_type: str,
            description: str = "",
            long_description = "",
            coordinates: Optional[Dict[str, float]] = None,
            loaded_from_dict: bool = False,
            labels: List[str] = []):
        """
        @type name: str
        @param name: The name of the event.
        @type image: str
        @param image: The image of the event.
        @type venue: str
        @param venue: The venue for the event.
        @type dates: str
        @param dates: The date of the event.
        @type displayDate: str
        @param date: The display date of the event.
        @type url: str
        @param url: The url of the event.
        @type source: str
        @param source: The source of the event.
        @type eventType: str
        @param eventType: The type of event.
        """
        self.id = f"{name}-{venue}-{source}"
        self.name = name
        self.image = image
        og_dates = dates
        try:
            dates = list(filter(lambda date: date >= datetime.now(), dates))
            dates = list(sorted(dates, key=lambda date: date))
        except:
            now = datetime.now(nz_tz)
            dates = [
                d.astimezone(nz_tz) if d.tzinfo is not None else d.replace(tzinfo=nz_tz)
                for d in dates
            ]
            dates = sorted(d for d in dates if d >= now)
        if not dates:
            print(f"in: {og_dates}")
            print(f"out: {dates}")
            raise Exception(f"No dates found for: {name}")
        self.displayDate = DateFormatting.format_display_date(dates[0]) \
            if len(dates) == 1 \
            else f"{DateFormatting.format_display_date(dates[0])} + more"
        self.venue = venue
        if loaded_from_dict:
            self.description = description
            self.coordinates = coordinates
            self.long_description = long_description
        else:
            try:
                self.coordinates = coordinates if coordinates else EventInfo.get_location(venue)
            except:
                self.coordinates = None
            you_may_like_regex = "You may also like the following events from"
            also_check_out_regex = "Also check out other"
            description = description.split(you_may_like_regex)[0]
            description = description.split(also_check_out_regex)[0]
            self.long_description = description
            description = EventInfo.clean_html_tags(description)
            description = Summarizer.sumerize(description)
            self.description = description
        self.dates = list(map(lambda date: DateFormatting.format_date_stamp(date), dates))
        self.url = url
        self.source = source
        self.eventType = CategoryMapping.map_category(event_type)
        self.labels = labels


    def to_dict(self):
        """Convert the EventInfo object to a dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "imageUrl": self.image,
            "venue": self.venue,
            "coordinates": self.coordinates,
            "dates": self.dates,
            "displayDate": self.displayDate,
            "url": self.url,
            "source": self.source,
            "eventType": self.eventType,
            "long_description": self.long_description,
            "description": self.description,
            "labels": self.labels
        }

    @classmethod
    def from_dict(cls, data: dict):
        """Create an EventInfo object from a dictionary."""
        try:
            return cls(
                name=data["name"],
                image=data["imageUrl"],
                venue=data["venue"],
                dates=[parser.parse(date) for date in data["dates"]],
                url=data["url"],
                source=data["source"],
                event_type=data["eventType"],
                coordinates=data["coordinates"],
                description=data["description"],
                long_description=data["long_description"],
                labels=data.get("labels", []),
                loaded_from_dict=True
            )
        except Exception as e:
            print("failed to load:")
            print(e)
            print("-" * 100)
            if not "No dates found for" in str(e):
                raise e
            return None

    @staticmethod
    def get_location(venue: str) -> Optional[Dict[str, float]]:
        if venue in EventInfo.locationsCache.keys():
            return EventInfo.locationsCache[venue]
        else:
            coordinates = CoordinatesMapper.get_coordinates(venue)
            EventInfo.locationsCache[venue] = coordinates
            return coordinates

    @staticmethod
    def clean_html_tags(html_text: str) -> str:
        if not html_text:
            return ""

        soup = BeautifulSoup(html_text, 'html.parser')
        clean_text = soup.get_text()
        clean_text = '\n'.join(line.strip() for line in clean_text.splitlines() if line.strip())
        clean_text = clean_text.strip()
        return clean_text

