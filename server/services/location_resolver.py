"""Deterministic, root-scoped location and identity resolution."""
import logging
import math
from pathlib import Path
import re
from typing import Optional

import pandas as pd
import yaml

from scripts.clean.name_words import STATION_KIND_WORDS, named_by, similar, station_named, words
from scripts.clean.port_names import port_label
from scripts.clean.standardize import clean_state_name
from server.config import settings
from server.dependencies import DataStore
from server.models.phase1 import (
    LocationReference, CoordinateLocation, DistrictLocation, HubLocation, PlaceLocation, ResolvedLocation,
)
from server.services.districts import close_districts
from server.services.exceptions import (
    LocationNotFoundError, AmbiguousLocationError, InvalidLocationError, DataIntegrityError, PlaceNotFoundError,
)

LOGGER = logging.getLogger(__name__)
ESTATE_WORDS = re.compile(r"\b(?:midc|gidc|sipcot|riico|kiadb|hs?iidc|industrial (?:area|estate|park|complex))\b")
STATION_WORDS = re.compile(r"\brailway station$")
RAIL_KINDS = {"rail_station", "freight_terminal"}
TOWN_WORDS = re.compile(r"\b(?:m cl|m corp|np|nagar panchayat|ct|m)$")  # Census town classes: "Chakan (M Cl)"
SAME_PLACE_KM = 25.0  # places of one name closer than this are the same town (its station, port or estate)


def _text(value):
    return str(value).strip().lower() if pd.notna(value) else ""


def _state(value):
    return _text(clean_state_name(value) or value)


def _clean_name(value):
    return re.sub(r"[^\w\s]", "", _text(value))


class LocationResolver:
    """Caches are bound to a data root; explicit alias paths remain overrides.

    Files are treated as a snapshot for an instance's lifetime. Root switches use
    separate instances, never another root's aliases or representative points.
    """
    _instance: Optional["LocationResolver"] = None

    def __init__(self, aliases_path: Optional[Path] = None, *, data_dir: Optional[Path] = None):
        self.data_dir = Path(data_dir if data_dir is not None else settings.DATA_PATH).resolve()
        self._explicit_aliases_path = Path(aliases_path).resolve() if aliases_path is not None else None
        self.aliases_path = self._explicit_aliases_path or self.data_dir / "aliases/location_aliases.yaml"
        self._aliases, self._aliases_by_code = self._load_aliases()
        self._district_centroids = {}
        self._code_state_centroids = {}
        self._centroids_initialized = False
        self._root_resolvers = {}

    @classmethod
    def get_instance(cls, aliases_path: Optional[Path] = None, *, data_dir: Optional[Path] = None):
        root = Path(data_dir if data_dir is not None else settings.DATA_PATH).resolve()
        override = Path(aliases_path).resolve() if aliases_path is not None else None
        if (cls._instance is None or cls._instance.data_dir != root
                or cls._instance._explicit_aliases_path != override):
            cls._instance = cls(aliases_path=aliases_path, data_dir=root)
        return cls._instance

    def _load_aliases(self):
        by_name, by_code = {}, {}
        if self.aliases_path.exists():
            try:
                data = yaml.safe_load(self.aliases_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for name, entry in data.items():
                        if isinstance(entry, dict):
                            by_name[_text(name)] = entry
                            if entry.get("code"):
                                by_code.setdefault(_text(entry["code"]), []).append(entry)
            except Exception as exc:
                LOGGER.warning("Failed to load location aliases from %s: %s", self.aliases_path, exc)
        return by_name, by_code

    def _ensure_centroids_initialized(self):
        if self._centroids_initialized:
            return
        pq_path = self.data_dir / "administrative/india_districts_lgd.parquet"
        geo_path = self.data_dir / "administrative/india_districts_lgd.geojson"
        # Prefer Parquet when present and at least as new as GeoJSON (~10x faster cold start).
        use_pq = pq_path.is_file() and (
            not geo_path.is_file() or pq_path.stat().st_mtime_ns >= geo_path.stat().st_mtime_ns
        )
        path = pq_path if use_pq else (geo_path if geo_path.is_file() else None)
        if path is not None:
            try:
                import geopandas as gpd
                if use_pq:
                    frame = gpd.read_parquet(path, columns=["state", "district", "district_code", "geometry"])
                else:
                    frame = gpd.read_file(path)
                points = frame.to_crs(7755).geometry.representative_point().to_crs(4326)
                names, codes = {}, {}
                # Positional iteration also handles non-contiguous frame indices.
                for position, (_, row) in enumerate(frame.iterrows()):
                    point = points.iloc[position]
                    coords = (round(float(point.y), 5), round(float(point.x), 5))
                    if not all(math.isfinite(v) for v in coords):
                        continue
                    state = _state(row.get("state"))
                    names.setdefault((state, _text(row.get("district"))), []).append(coords)
                    if pd.notna(row.get("district_code")):
                        codes.setdefault((int(row["district_code"]), state), []).append(coords)
                self._district_centroids = {key: values[0] for key, values in names.items() if len(values) == 1}
                self._code_state_centroids = {key: values[0] for key, values in codes.items() if len(values) == 1}
                self._district_source = path.name
            except Exception as exc:
                LOGGER.warning("Could not pre-calculate projected district centroids: %s", exc)
        self._centroids_initialized = True

    def resolve(self, loc: LocationReference, store: DataStore) -> ResolvedLocation:
        # Coordinates need neither aliases for a different root nor boundaries.
        if isinstance(loc, CoordinateLocation):
            return self._resolve_coordinate(loc, store)
        root = Path(getattr(store, "data_dir", settings.DATA_PATH)).resolve()
        if root != self.data_dir:
            if root not in self._root_resolvers:
                self._root_resolvers[root] = type(self)(self._explicit_aliases_path, data_dir=root)
            return self._root_resolvers[root].resolve(loc, store)
        if isinstance(loc, DistrictLocation):
            return self._resolve_district(loc, store)
        if isinstance(loc, HubLocation):
            return self._resolve_hub(loc, store)
        if isinstance(loc, PlaceLocation):
            return self._resolve_place(loc, store)
        raise InvalidLocationError(f"Unsupported location reference type: {type(loc)}")

    def _resolve_coordinate(self, loc, store):
        if not (-90 <= loc.latitude <= 90 and -180 <= loc.longitude <= 180):
            raise InvalidLocationError("Coordinates are out of valid geographic range")
        return ResolvedLocation(
            type="coordinate", canonical_name=(loc.label or "").strip() or f"Coord ({loc.latitude:.4f}, {loc.longitude:.4f})",
            state=None, district=None, district_code=None, latitude=loc.latitude, longitude=loc.longitude,
            source_dataset="user_coordinate", match_method="coordinate",
        )

    def _resolve_district(self, loc, store):
        df = getattr(store, "districts_df", None)
        if (not isinstance(df, pd.DataFrame) or df.empty
                or not {"district_code", "district", "state"}.issubset(df.columns)):
            raise DataIntegrityError("District identity source is unavailable or invalid")
        name = _text(loc.district)
        target_state = loc.state
        method = "exact_code"
        if loc.district_code is not None:
            matches = df[pd.to_numeric(df.district_code, errors="coerce") == loc.district_code]
            method = "exact_code"
        elif name:
            here = df if target_state is None else df[df.state.map(_state) == _state(target_state)]
            if self._district_name_matches(here, name).empty:
                # Resolve common aliases and Census 2011 former names (e.g. Gurgaon -> GURUGRAM, Kutch -> KACHCHH)
                # at the service boundary so SDK, CLI, REST and MCP behave identically.
                from server.services.logistics_insights import canonical_district, district_anywhere
                canon_name, canon_state = canonical_district(store, loc.district, loc.state)
                if _text(canon_name) != name:
                    name = _text(canon_name)
                    if target_state is None and canon_state:
                        target_state = canon_state
                    method = "alias_lookup"
                else:
                    # Also check if the name or the alias exists in another state (conflicting state constraint).
                    if not self._district_name_matches(df, name).empty:
                        raise InvalidLocationError("Supplied district code, name and state constraints conflict")
                    if loc.state:
                        any_name = _text(district_anywhere(store, loc.district))
                        if any_name != name and not self._district_name_matches(df, any_name).empty:
                            raise InvalidLocationError("Supplied district code, name and state constraints conflict")
                    close = close_districts(df, loc.district, loc.state)
                    if close:
                        raise PlaceNotFoundError(close, location_query=loc.model_dump())
                    raise LocationNotFoundError("District not found in official LGD register", location_query=loc.model_dump())
            else:
                method = "exact_name"
                if target_state is None:
                    from server.services.logistics_insights import refuse_shared_name
                    refuse_shared_name(store, loc.district)
            matches = df
        else:
            raise InvalidLocationError("District name or district_code must be provided")
        if matches.empty:
            raise LocationNotFoundError("District not found in official LGD register", location_query=loc.model_dump())
        if target_state:
            matches = matches[matches.state.map(_state) == _state(target_state)]
        if name:
            matches = self._district_name_matches(matches, name)
        if matches.empty:
            raise InvalidLocationError("Supplied district code, name and state constraints conflict")
        if len(matches) != 1:
            candidates = [dict(district=r["district"], state=r["state"],
                               district_code=int(r["district_code"]) if pd.notna(r.get("district_code")) else None)
                          for _, r in matches.iterrows()]
            raise AmbiguousLocationError("District matches multiple records; supply distinguishing identifiers", candidates=candidates)
        return self._build_district_resolved(matches.iloc[0], method)

    @staticmethod
    def _district_name_matches(df, name):
        exact = df[df.district.map(_text) == name]
        return exact if not exact.empty else df[df.district.map(_clean_name) == _clean_name(name)]

    def _get_district_centroid(self, d_code, state, district):
        self._ensure_centroids_initialized()
        # Known codes must never be assigned another same-name identity's point.
        if pd.notna(d_code):
            coords = self._code_state_centroids.get((int(d_code), _state(state)))
        else:
            coords = self._district_centroids.get((_state(state), _text(district)))
        if coords is None:
            raise LocationNotFoundError(
                f"Representative coordinates for district '{district}', state '{state}' could not be resolved uniquely from boundary layer")
        return coords

    def _build_district_resolved(self, row, match_method):
        name, state = str(row["district"]).strip(), str(row["state"]).strip()
        code = int(row["district_code"]) if pd.notna(row.get("district_code")) else None
        lat, lon = self._get_district_centroid(code, state, name)
        canonical = name.title() if name.isupper() else name
        return ResolvedLocation(
            type="district", canonical_name=canonical, district=canonical,
            state=clean_state_name(state) or (state.title() if state.isupper() else state),
            district_code=code, latitude=lat, longitude=lon,
            source_dataset=self._district_source, match_method=match_method,
        )

    def _hub_frame(self, hub_type, store):
        if hub_type == "rail_station":
            return getattr(store, "rail_stations_df", None), "station_name", ["station_code", "former_station_code"], "railway_stations.csv"
        if hub_type == "freight_terminal":
            df = getattr(store, "freight_terminals_df", None)
            name = "terminal_name" if isinstance(df, pd.DataFrame) and "terminal_name" in df else "name"
            return df, name, ["facility_id", "matched_station_code", "station_code"], "freight_terminals.csv"
        keys = {"port": "ports", "icd": "icds", "mmlp": "mmlps", "air_cargo": "air_cargo",
                "iw_terminal": "iw_terminals", "icp": "icps", "fci_depot": "fci_depots",
                "cold_chain": "cold_chain", "mandi": "enam_mandis"}
        key = keys.get(hub_type)
        hubs = getattr(store, "hubs_dict", None)
        df = hubs.get(key) if isinstance(hubs, dict) else None
        return df, "name", ["hub_code", "unlocode", "code", "station_code"], f"{key}.csv"

    def _check_alias_type(self, entry, query, hub_type):
        if entry.get("type") and entry["type"] != hub_type:
            raise InvalidLocationError(
                f"Alias '{query}' refers to category '{entry['type']}', not requested category '{hub_type}'")

    def _resolve_hub(self, loc, store):
        name, code = _text(loc.name), _text(loc.code)
        if not name and not code:
            raise InvalidLocationError("Hub name or facility code must be provided")
        df, name_col, code_cols, source = self._hub_frame(loc.hub_type, store)
        if not isinstance(df, pd.DataFrame) or name_col not in df.columns:
            raise DataIntegrityError("Logistics hub identity source is unavailable or invalid")
        # Registry (alias) codes are external codes such as UN/LOCODEs, never the
        # repository's own hub_code or facility_id, so "does this row carry a registry
        # code" looks only at the external columns; our own still match a literal request.
        registry_cols = [col for col in code_cols if col not in ("hub_code", "facility_id")]
        if df.empty:
            raise LocationNotFoundError("Logistics hub identity not found", location_query=loc.model_dump())
        alias = self._aliases.get(name)
        if alias and alias.get("type") and alias["type"] != loc.hub_type:
            # A name in the requested table is not an alias to another category: "Pune" is the station, and as an ICD "ICD Pune".
            # What stands in brackets does not count: "CFS Urse (JNPT hinterland)" is not JNPT.
            if ((df[name_col].map(_text) == name).any()
                    or named_by(name, df[name_col].astype("string").str.replace(r"\(.*?\)", " ", regex=True))):
                alias = None
            else:
                self._check_alias_type(alias, name, loc.hub_type)
        code_aliases = self._aliases_by_code.get(code, []) if code else []
        literal_code = bool(code and df is not None and any(
            (df[col].map(_text) == code).any() for col in code_cols if col in df))
        compatible_code_aliases = []
        for entry in code_aliases:
            if literal_code and entry.get("type") and entry["type"] != loc.hub_type:
                continue
            self._check_alias_type(entry, code, loc.hub_type)
            compatible_code_aliases.append(entry)
        code_aliases = compatible_code_aliases
        # Reset indices so duplicate source indices cannot bypass row identity checks.
        df = df.reset_index(drop=True)
        matches = df
        if code:
            mask = pd.Series(False, index=df.index)
            for col in code_cols:
                if col in df:
                    mask |= df[col].map(_text) == code
            # Registry codes identify canonical rows where no source code exists.
            uncoded = pd.Series(True, index=df.index)
            for col in registry_cols:
                if col in df:
                    uncoded &= df[col].map(_text) == ""
            for entry in code_aliases:
                mask |= uncoded & (df[name_col].map(_text) == _text(entry.get("canonical_name")))
            matches = df[mask]
            if matches.empty:
                if loc.hub_type == "freight_terminal":
                    from server.services.logistics_insights import NO_POINT, pending_terminal
                    if pending_terminal(store, code):
                        raise PlaceNotFoundError(NO_POINT, location_query=loc.model_dump())
                raise LocationNotFoundError("Logistics hub code not found", location_query=loc.model_dump())
        if name:
            wanted = _text(alias.get("canonical_name")) if alias else name
            name_mask = matches[name_col].map(_text) == wanted
            if alias and alias.get("code"):
                # Alias name AND its coded identity must agree, where source codes exist.
                alias_code = _text(alias["code"])
                available = [col for col in registry_cols if col in matches]
                if available:
                    coded = pd.Series(False, index=matches.index)
                    uncoded = pd.Series(True, index=matches.index)
                    for col in available:
                        coded |= matches[col].map(_text) == alias_code
                        uncoded &= matches[col].map(_text) == ""
                    name_mask &= coded | uncoded
            named = matches[name_mask]
            if loc.hub_type in RAIL_KINDS and (not alias or named.empty):
                as_written, named = not named.empty, self._stations_named(loc.name, matches, name_col)
                alias = not as_written
            elif named.empty:
                named, alias = self._hubs_named(loc.name, loc.hub_type, matches, name_col, code_cols), True
            if named.empty:
                if code:
                    raise InvalidLocationError("Supplied hub code and name constraints conflict")
                raise PlaceNotFoundError(self._no_hub(loc.name, loc.hub_type, df, name_col), location_query=loc.model_dump())
            matches = named
        if len(matches) != 1:
            candidates = [{"name": str(r[name_col]), "state": str(r["state"]) if pd.notna(r.get("state")) else None, "source_dataset": source,
                           "code": next((str(r[col]) for col in code_cols if col in r and pd.notna(r[col])), None)}
                          for _, r in matches.head(10).iterrows()]
            raise AmbiguousLocationError("Logistics hub matches multiple records", candidates=candidates)
        row = matches.iloc[0]
        try:
            lat, lon = float(row.get("latitude")), float(row.get("longitude"))
        except (TypeError, ValueError):
            lat, lon = math.nan, math.nan
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise LocationNotFoundError("Logistics hub is catalogued but lacks geographic coordinates for routing", location_query=loc.model_dump())
        canonical = str(row[name_col])
        if loc.hub_type == "rail_station":
            canonical += f" ({row.get('station_code', loc.code or '')})"
        elif loc.hub_type == "freight_terminal" and code:
            canonical += f" ({code.upper()})"
        state = row.get("state")
        return ResolvedLocation(
            type="hub", canonical_name=canonical,
            state=str(state).strip() if pd.notna(state) else None, district=None,
            district_code=int(row["district_code"]) if loc.hub_type == "rail_station" and pd.notna(row.get("district_code")) else None,
            latitude=lat, longitude=lon, source_dataset=source,
            match_method="exact_code" if code else "alias_lookup" if alias else "exact_name",
        )

    def _hubs_named(self, asked, hub_type, df, name_col, code_cols):
        """The hubs whose name has all the words, in any order: "Nagpur MMLP" is "MMLP Nagpur (Sindi)". For a port, as in every
        other tool, a code and a common name ("Madras") as well."""
        if hub_type != "port":
            return df.iloc[named_by(asked, df[name_col])]
        coded = df[[any(_text(row.get(col)) == _text(asked) for col in code_cols) for _, row in df.iterrows()]]
        if len(coded):
            return coded
        label = port_label(asked, self.data_dir)
        exact = df[df[name_col].map(_text) == _text(label)]
        return exact if len(exact) else df.iloc[named_by(label, df[name_col])]

    @staticmethod
    def _stations_named(asked, df, name_col):
        """The stations or terminals of this name. "Akola" is the station of that name and not the junction beside it, but
        "Srinagar" is a station in Rajasthan and another one in Jammu and Kashmir, whose row says "Railway Station"."""
        town = max(words(asked) - STATION_KIND_WORDS, key=len, default="")
        df = df[df[name_col].astype("string").str.contains(town, case=False, regex=False).fillna(False)]
        same, written = station_named(asked, df[name_col])
        if len(same) > 1 and len(written) == 1:
            from server.services.logistics_insights import geodesic_km
            one, rows = df.iloc[written[0]], df.iloc[same]
            km = geodesic_km(float(one["longitude"]), float(one["latitude"]), rows["longitude"].to_numpy(float), rows["latitude"].to_numpy(float))
            if words(asked) & STATION_KIND_WORDS or (km <= SAME_PLACE_KM).all():
                same = written
        return df.iloc[same]

    @staticmethod
    def _no_hub(asked, hub_type, df, name_col) -> str:
        names = df[name_col].astype("string").fillna("")
        if hub_type == "port":
            return f"No port has this name. The ports are: {', '.join(names)}."
        towns = df["city"].astype("string").fillna("") if "city" in df else ""      # "Delhi" stands in the name of no ICD
        labels = list(names)
        if hub_type in RAIL_KINDS and "state" in df:
            labels = [f"{name} ({state})" if pd.notna(state) else name for name, state in zip(names, df["state"])]
        close = similar(asked, names + " " + towns, labels=labels)
        return "No facility of this kind has this name." + (f" Close to it: {', '.join(close)}." if close else "")

    def _resolve_place(self, loc: PlaceLocation, store: DataStore) -> ResolvedLocation:
        """A place whose name, alias, former name or code is the query. Never a similar name: a route from the wrong
        town looks as good as a right one, so anything less certain is an error that lists the options."""
        from server.services import logistics_insights as insights

        try:
            found = insights.search_places(store, query=loc.query, place_type="any", state=loc.state, limit=50, with_match=True)
        except PlaceNotFoundError as exc:
            raise PlaceNotFoundError(str(exc), location_query=loc.model_dump()) from None
        except insights.ToolInputError as exc:
            raise InvalidLocationError(str(exc)) from None
        located = [r for r in found["results"] if r.get("latitude") is not None and r.get("longitude") is not None]
        exact = [r for r in located if r["exact"] or self._same_name(loc.query, r)]
        if (any(r["type"] == "state" and r["exact"] for r in found["results"])
                and not any(r["type"] == "district" for r in exact)):
            raise InvalidLocationError("The query is a state; name a district, town or facility in it")
        if not exact:
            if insights.NO_POINT in found["notes"]:
                raise PlaceNotFoundError(insights.NO_POINT, location_query=loc.model_dump())
            if not located:
                raise LocationNotFoundError(f"Place '{loc.query}' could not be resolved to coordinates",
                                            location_query=loc.model_dump())
            raise AmbiguousLocationError("No place has exactly this name; choose one of the similar names",
                                         candidates=self._place_options(located))
        # "Nagpur" means the district, whatever smaller places share its name; among equals, all must be one place.
        rank = {"district": 0, "sub_district": 1, "village": 3}
        best = min(rank.get(r["type"], 2) for r in exact)
        if best == 0 and not loc.state:
            try:
                insights.refuse_shared_name(store, loc.query)   # "South District" of Sikkim, and the South district of Delhi
            except AmbiguousLocationError as shared:            # the candidates of a place all have a name and a kind
                shared.candidates = [{"type": "district", "name": c["district"], **c} for c in shared.candidates]
                raise
        same = [r for r in exact if rank.get(r["type"], 2) == best]
        if all(self._by_code(loc.query, r) for r in same):  # Mora in Gujarat: villages, and the code of Moraiya station
            same += [r for r in exact if r not in same and not self._by_code(loc.query, r)]
        top = same[0]
        if best == 1:                                       # Bandra: a sub-district of Bihar, and a station of Mumbai
            same += self._elsewhere(store, top, [r for r in exact if rank.get(r["type"], 2) == 2 and not self._by_code(loc.query, r)])
        if float(max(self._km(top, same))) > SAME_PLACE_KM:
            raise AmbiguousLocationError("Several places have this name or code; choose one, or give its state",
                                         candidates=self._place_options(same))
        return ResolvedLocation(
            type="place",
            canonical_name=str(top.get("name") or loc.query),
            state=str(top["state"]) if top.get("state") else None,
            district=str(top["district"]) if top.get("district") else (str(top["name"]) if top.get("type") == "district" else None),
            district_code=int(top["district_code"]) if top.get("district_code") is not None else None,
            latitude=float(top["latitude"]),
            longitude=float(top["longitude"]),
            source_dataset=f"place_search:{top.get('type', 'place')}",
            match_method="place_search",
        )

    @staticmethod
    def _km(place, others):
        from server.services.logistics_insights import geodesic_km
        return geodesic_km(place["longitude"], place["latitude"], [r["longitude"] for r in others], [r["latitude"] for r in others])

    def _elsewhere(self, store, place, others) -> list[dict]:
        """Those of the others that are not at this sub-district: over SAME_PLACE_KM from its middle, and in another district
        (Bhuj station is 29 km from the middle of its own large sub-district)."""
        from server.services.logistics_insights import district_at
        far = [r for r, km in zip(others, self._km(place, others)) if km > SAME_PLACE_KM] if others else []
        home = district_at(store, place["latitude"], place["longitude"]) if far else None
        return [r for r in far if home is None or district_at(store, r["latitude"], r["longitude"]) != home]

    @staticmethod
    def _by_code(query, place) -> bool:
        """The query is the code of this place, and not its name."""
        asked = _clean_name(query)
        return asked != _clean_name(place["name"]) and asked in {_clean_name(place.get(k)) for k in ("code", "former_code", "unlocode")}

    @staticmethod
    def _same_name(query, place) -> bool:
        """The names differ only in words for the kind of place: "Chakan" and "Chakan Industrial Area"."""
        kind = {"industrial_estate": ESTATE_WORDS, "rail_station": STATION_WORDS, "village": TOWN_WORDS}.get(place["type"])
        if kind is None:
            return False
        asked, name = (" ".join(re.sub(r"[^\w\s]", " ", _text(v)).split()) for v in (query, place["name"]))
        if place["type"] == "industrial_estate":
            asked = kind.sub(" ", asked)
        return " ".join(asked.split()) == " ".join(kind.sub(" ", name).split()) != ""

    @staticmethod
    def _place_options(places) -> list[dict]:
        """What tells the places apart, with the point of each: the one that is meant can always be given by its coordinates."""
        return [{"name": p["name"], "type": p["type"], "district": p.get("district") or (p["name"] if p["type"] == "district" else None),
                 "state": p.get("state"), "district_code": p.get("district_code"), "code": p.get("code"),
                 "latitude": p.get("latitude"), "longitude": p.get("longitude")} for p in places[:10]]


def get_location_resolver() -> LocationResolver:
    """Dependency injector honoring the current configured data root."""
    return LocationResolver.get_instance()
