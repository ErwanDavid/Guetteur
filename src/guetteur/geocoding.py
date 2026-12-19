from __future__ import annotations

import csv
import unicodedata
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select

from .db import GeocodeCache, ObservationRecord, utcnow


def location_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def geocode_observations(session_factory, cities_file: Path, countries_file: Path, limit: int = 0, retry: bool = False):
    countries = {}
    with countries_file.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.reader(source, delimiter="\t"):
            if not row or row[0].startswith("#"):
                continue
            if len(row) < 5:
                raise ValueError("Invalid GeoNames countryInfo file")
            for name in (row[0], row[1], row[4]):
                if name:
                    countries[location_key(name)] = row[0]
    if not countries:
        raise ValueError("GeoNames countryInfo file contains no countries")

    with session_factory() as session:
        cached = {(item.city_key, item.country_key): item for item in session.scalars(select(GeocodeCache))}
        pending = {}
        for city, country in session.execute(select(ObservationRecord.city, ObservationRecord.country).distinct()):
            if not city or not country or not city.strip() or not country.strip():
                continue
            key = (location_key(city), location_key(country))
            if key not in pending and (key not in cached or (retry and cached[key].status != "matched")):
                pending[key] = (city.strip(), country.strip())
                if limit and len(pending) >= limit:
                    break

        wanted = defaultdict(list)
        for key in pending:
            code = countries.get(key[1])
            if code:
                wanted[(key[0], code)].append(key)

        matches = defaultdict(dict)
        has_cities = False
        with cities_file.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.reader(source, delimiter="\t"):
                if not row:
                    continue
                if len(row) < 19:
                    raise ValueError("Invalid GeoNames cities file")
                has_cities = True
                if row[6] != "P":
                    continue
                names = {location_key(name) for name in (row[1], row[2], *row[3].split(",")) if name}
                keys = {key for name in names for key in wanted.get((name, row[8]), ())}
                if keys:
                    latitude, longitude = float(row[4]), float(row[5])
                    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                        raise ValueError("Invalid GeoNames coordinates")
                    for key in keys:
                        matches[key][row[0]] = (row[1], latitude, longitude, row[7])

        if not has_cities:
            raise ValueError("GeoNames cities file is empty")

        counts = {"matched": 0, "ambiguous": 0, "not_found": 0}
        for key, (city, country) in pending.items():
            candidates = list(matches[key].values())
            status = "matched" if len(candidates) == 1 else "ambiguous" if candidates else "not_found"
            entry = cached.get(key) or GeocodeCache(city_key=key[0], country_key=key[1])
            entry.city, entry.country, entry.status = city, country, status
            entry.source, entry.updated_at = "GeoNames", utcnow()
            entry.latitude = entry.longitude = entry.display_name = entry.precision = None
            if status == "matched":
                name, entry.latitude, entry.longitude, feature = candidates[0]
                entry.display_name = f"{name}, {country}"
                entry.precision = f"city ({feature})"
            session.add(entry)
            counts[status] += 1
        session.commit()
    return counts