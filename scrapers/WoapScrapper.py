import random
from typing import Optional, Set, List, Any, Dict, Tuple

from util import CurrentFestivals
from util import FileNames
from model.Buger import Burger
from model.EventInfo import EventInfo
import requests
import json
from dateutil import parser
from datetime import datetime
from time import sleep
import re
from scrapers.ScrapperNames import ScraperName


class WoapScrapper:
    @staticmethod
    def make_request(batch: List[str]) -> Tuple[Dict[str, Any], float]:
        url = 'https://graphql.datocms.com/'
        headers = {
            'accept': '*/*',
            'accept-language': 'en-GB,en-US;q=0.9,en;q=0.8',
            'authorization': 'Bearer 6d1e8dce63e951295b5ec7f7aac0be',
            'content-type': 'application/json',
            'origin': 'https://visawoap.com',
            'priority': 'u=1, i',
            'referer': 'https://visawoap.com/',
            'sec-ch-ua': '"Not)A;Brand";v="8", "Chromium";v="138", "Google Chrome";v="138"',
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"macOS"',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'cross-site',
            'user-agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
            'x-environment': 'main'
        }

        data = {
            "operationName": "AllListings",
            "variables": {
                "skip": 0,
                "sort": None,
                "filter": {
                    "id": {
                        "in": batch
                    }
                }
            },
            "query": """
                           query AllListings($skip: IntType = 0, $filter: ListingModelFilter, $sort: [ListingModelOrderBy] = name_ASC) {
                             allListings(skip: $skip, filter: $filter, orderBy: $sort) {
                               ...ListingListLevel
                             }
                             _allListingsMeta(filter: $filter) {
                               count
                             }
                           }

                           fragment SessionNew on SessionNewRecord {
                             kickerberryId
                             start
                             end
                           }

                           fragment DietaryRequirements on ListingRecord {
                             dairyFree
                             dairyFreePossible
                             vegetarian
                             vegetarianPossible
                             vegan
                             veganPossible
                             nutFree
                             nutFreePossible
                             glutenFree
                             glutenFreePossible
                             mainProtein
                             __typename
                           }

                           fragment ListingListLevel on ListingRecord {
                             id
                             sidesIncluded
                             kickerberryId
                             name
                             image
                             description
                             price
                             lowestPrice
                             highestPrice
                             beerMatchPrice
                             availableForLunch
                             availableForDinner
                             beerMatch
                             venue {
                               kickerberryId
                               slug
                               address1
                               suburb
                               name
                               coordinates {
                                 latitude
                                 longitude
                               }
                             }
                             sessionsNew {
                               ...SessionNew
                             }
                             link
                             ...DietaryRequirements
                             waitlistLink
                           }
                           """
        }

        response = requests.post(url, headers=headers, data=json.dumps(data))
        return response.json(), response.status_code

    @staticmethod
    def get_events_from_batch(batch: List[str]) -> List[EventInfo]:
        events: List[EventInfo] = []
        response, code = WoapScrapper.make_request(batch)

        # You can check the response
        if code == 200:
            listings = response["data"]["allListings"]
            for listing in listings:
                title: str = listing["name"]
                image: str = listing["image"]
                description: str = listing["description"]
                venue_dict = listing["venue"]
                address: str = venue_dict["address1"]
                venue_name = venue_dict["name"]
                venue: str = f"{venue_name}, {address}"
                venue_coordinates = venue_dict["coordinates"]
                coordinates = None
                if venue_coordinates:
                    coordinates = {
                        "lat": float(venue_coordinates["latitude"]),
                        "long": float(venue_coordinates["longitude"])
                    }

                sessions: List[Dict[str, str]] = listing["sessionsNew"]
                dates: List[datetime] = []
                for session in sessions:
                    start = session["start"]
                    if not start:
                        print(sessions)
                        continue
                    date: datetime = parser.parse(start)
                    dates.append(parser.parse(date.strftime("%Y-%m-%d %H:%M")))
                venue_slug = venue_dict["slug"]
                kickerberry_id = listing["kickerberryId"]
                event_url = f"https://visawoap.com/venue/{venue_slug}/{kickerberry_id}"
                print(f"title: {title} url: {event_url}")
                try:
                    event = EventInfo(name=title,
                                      image=image,
                                      venue=venue,
                                      dates=dates,
                                      url=event_url,
                                      source=ScraperName.WOAP,
                                      event_type="Food & Drink",
                                      description=description,
                                      coordinates=coordinates)
                    events.append(event)
                except Exception as e:
                    print(e)
                print("-" * 100)
            return events
        else:
            print(f"Error: {code}")
            print(response)
            return []

    @staticmethod
    def fetch_burgers():
        filters_url = 'https://visawoap.com/api/search'

        headers = {
            'accept': '*/*',
            'accept-language': 'en-GB,en-US;q=0.9,en;q=0.8',
            'baggage': 'sentry-environment=vercel-production,sentry-release=1f2f56039bf37684942469927923241d14731493,sentry-public_key=5e7a72c26cb3c4dbc1327375d02401fb,sentry-trace_id=46b4c963cc774abb8773ff64776c1c92,sentry-sample_rate=1,sentry-sampled=true',
            'content-type': 'application/json',
            'origin': 'https://visawoap.com',
            'priority': 'u=1, i',
            'referer': 'https://visawoap.com/explore',
            'sec-ch-ua': '"Not)A;Brand";v="8", "Chromium";v="138", "Google Chrome";v="138"',
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"macOS"',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-origin',
            'sentry-trace': '46b4c963cc774abb8773ff64776c1c92-b1942d046695663d-1',
            'user-agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
        }

        data = {
            "filters": {
                "OR": [
                    {"listingType": {"eq": "burger"}, "OR": []}
                ],
                "AND": []
            },
            "keyword": "",
            "sort": None
        }

        filter_response = requests.post(filters_url, headers=headers, data=json.dumps(data)).json()
        ids = filter_response["ids"]
        if not ids:
            # The search returns no ids once the festival season has ended.
            print("no WOAP burgers listed, skipping Burger Wellington")
            return
        batches = []
        batch: List[str] = []
        for i in range(0, len(ids)):
            if i != 0 and i % 20 == 0:
                batches.append(batch)
                batch = []
            batch.append(ids[i])
        if batch:
            batches.append(batch)
        burgers = []
        for batch in batches:
            response = WoapScrapper.make_request(batch)[0]
            for response_dict in response["data"]["allListings"]:
                dict_venue = response_dict["venue"]
                venue_name = dict_venue['name']
                venue_address = dict_venue['address1']
                venue_suburb = dict_venue['suburb']
                venue = f"{venue_name}, {venue_address}, {venue_suburb}"
                coordinates = {"lat": dict_venue["coordinates"]["latitude"],
                               "long": dict_venue["coordinates"]["longitude"]}
                lunch = response_dict["availableForLunch"]
                dinner = response_dict["availableForDinner"]
                meal_available = "Dinner"
                if lunch and dinner:
                    meal_available = "Lunch and Dinner"
                elif lunch:
                    meal_available = "Lunch"
                dietary_requirements = []
                dairy_free = response_dict["dairyFree"]
                dairy_free_possible = response_dict["dairyFreePossible"]
                vegetarian = response_dict["vegetarian"]
                vegetarian_possible = response_dict["vegetarianPossible"]
                vegan = response_dict["vegan"]
                vegan_possible = response_dict["veganPossible"]
                nut_free = response_dict["nutFree"]
                nut_free_possible = response_dict["nutFreePossible"]
                gluten_free = response_dict["glutenFree"]
                gluten_free_possible = response_dict["glutenFreePossible"]
                if dairy_free_possible or dairy_free:
                    dietary_requirements.append("Dairy Free Available")

                if vegan_possible or vegan:
                    dietary_requirements.append("Vegan Available")

                if vegetarian_possible or vegetarian:
                    dietary_requirements.append("Vegetarian Available")

                if nut_free_possible or nut_free:
                    dietary_requirements.append("Nut Free Available")

                if gluten_free_possible or gluten_free:
                    dietary_requirements.append("Gluten Free Available")

                kickerberry_id = response_dict["kickerberryId"]
                venue_slug = dict_venue["slug"]
                burger_url = f"https://visawoap.com/venue/{venue_slug}/{kickerberry_id}"

                burger = Burger(
                    id=response_dict["id"],
                    name=response_dict["name"],
                    description=response_dict["description"],
                    image=response_dict["image"],
                    beer_match=response_dict["beerMatch"],
                    coordinates=coordinates,
                    price=response_dict["price"],
                    venue=venue,
                    meal_available=meal_available,
                    beer_match_price=response_dict["beerMatchPrice"],
                    dietary_requirements=dietary_requirements,
                    url=burger_url,
                    sides_included=response_dict["sidesIncluded"],
                    main_protein=re.sub(",", ", ", re.sub(r"\s*\(.*\)", "", response_dict["mainProtein"]))
                )
                burgers.append(burger)
        dietary_requirements_filters = set()
        beer_match = set()
        proteins = set()
        burger_dicts = []
        burgers = sorted(burgers, key=lambda b: b.name)
        for burger in burgers:
            for requirement in burger.dietary_requirements:
                dietary_requirements_filters.add(requirement)
            if burger.beer_match:
                beer_match.add(burger.beer_match)
            for protein in burger.main_protein.split(","):
                proteins.add(protein.strip())
            burger_dicts.append(burger.to_dict())
        # With no burgers there is no price; 0 keeps priceRange a finite number the clients can decode.
        prices = [burger.price for burger in burgers]
        price_range = {"min": min(prices, default=0), "max": max(prices, default=0)}
        sleep(random.uniform(1, 3))
        burgers_json = {
            "burgers": burger_dicts,
            "filters": {
                "dietaryRequirements": sorted(list(dietary_requirements_filters)),
                "priceRange": price_range,
                "beerMatch": sorted(list(beer_match)),
                "proteins": sorted(list(proteins))
            }
        }
        CurrentFestivals.CURRENT_FESTIVALS.append("BurgerWellington")
        CurrentFestivals.CURRENT_FESTIVALS_DETAILS.append({
            "id": "BurgerWellington",
            "name": "BurgerWellington",
            "icon": "burger",
            "url": "https://raw.githubusercontent.com/intiMRA/Wellington-Events-Scrapper/refs/heads/main/burgers.json"
        })
        with open(FileNames.BURGERS_COPY, mode="w") as cpy:
            with open(FileNames.BURGERS, mode="r") as f:
                cpy.write(f.read())

        # Serialised before the file is opened, so a value JSON can't hold fails without truncating the feed.
        payload = json.dumps(burgers_json, indent=2, allow_nan=False)
        with open(FileNames.BURGERS, mode="w") as f:
            f.write(payload)

    @staticmethod
    def fetch_events(previous_urls: Set[str], previous_titles: Optional[Set[str]]) -> List[EventInfo]:
        filters_url = 'https://visawoap.com/api/search'

        headers = {
            'accept': '*/*',
            'accept-language': 'en-GB,en-US;q=0.9,en;q=0.8',
            'baggage': 'sentry-environment=vercel-production,sentry-release=1f2f56039bf37684942469927923241d14731493,sentry-public_key=5e7a72c26cb3c4dbc1327375d02401fb,sentry-trace_id=46b4c963cc774abb8773ff64776c1c92,sentry-sample_rate=1,sentry-sampled=true',
            'content-type': 'application/json',
            'origin': 'https://visawoap.com',
            'priority': 'u=1, i',
            'referer': 'https://visawoap.com/explore',
            'sec-ch-ua': '"Not)A;Brand";v="8", "Chromium";v="138", "Google Chrome";v="138"',
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"macOS"',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-origin',
            'sentry-trace': '46b4c963cc774abb8773ff64776c1c92-b1942d046695663d-1',
            'user-agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36',
        }

        data = {
            "filters": {
                "OR": [
                    {"listingType": {"eq": "event"}, "OR": []}
                ],
                "AND": []
            },
            "keyword": "",
            "sort": None
        }

        filter_response = requests.post(filters_url, headers=headers, data=json.dumps(data)).json()
        ids = filter_response["ids"]
        batches = []
        batch: List[str] = []
        for i in range(0, len(ids)):
            if i != 0 and i % 20 == 0:
                batches.append(batch)
                batch = []
            batch.append(ids[i])
        if batch:
            batches.append(batch)
        events: List[EventInfo] = []
        for batch in batches:
            events += WoapScrapper.get_events_from_batch(batch)
            sleep(random.uniform(1, 3))
        WoapScrapper.fetch_burgers()
        return events

# events = WoapScrapper.fetch_events(set(), set())
# WoapScrapper.fetch_burgers()
