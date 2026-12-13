from pathlib import Path

import numpy as np
import pandas as pd


ARCHIVE = "archived_flight_fare"
LIVE = "flight_specific_one_way"
UNKNOWN = "Onbekend"
PRICE = "price"
DAYS = "days_before_departure"
FLIGHT = "flight_id"
HORIZONS = ["0–7 dagen", "8–14 dagen", "15–30 dagen", "31–60 dagen", "61+ dagen"]
SEASONS = ["Lente", "Zomer", "Herfst", "Winter"]
WEEKDAYS = ["Maandag", "Dinsdag", "Woensdag", "Donderdag", "Vrijdag", "Zaterdag", "Zondag"]
DAY_PARTS = ["Ochtend", "Middag", "Avond", "Nacht"]
LABELS = {
    "route": "Stedenpaar", "aircraft_category": "Vliegtuigcategorie",
    "season": "Seizoen", "weekday": "Vertrekdag", "day_part": "Dagdeel",
    "duration_min": "Vluchtduur (minuten)", "airline": "Maatschappij",
    "route_profile": "Routeprofiel", DAYS: "Dagen voor vertrek",
}
BASE_CATEGORIES = ["route", "aircraft_category", "season", "weekday", "day_part"]
EXTRA_CATEGORIES = ["airline", "route_profile"]
FEATURES = BASE_CATEGORIES + EXTRA_CATEGORIES + ["duration_min"]
COLUMNS = [
    "observation_date", "departure_date", "origin", "destination", "city_pair",
    "airline", "flight_number", "departure_time_local", DAYS, "duration_min",
    "aircraft_type", "aircraft_category", PRICE, "currency", "observation_type",
    "source", "cabin", "passengers", "extra_baggage", "route_profile",
]


def horizons(days):
    return pd.cut(days, [-1, 7, 14, 30, 60, np.inf], labels=HORIZONS)


def source_summary(data):
    return data.groupby("source", dropna=False).agg(
        metingen=(PRICE, "size"), vluchten=(FLIGHT, "nunique"),
        vanaf=("observation_date", "min"), tot=("observation_date", "max"),
        mediaan=(PRICE, "median"),
    ).reset_index()


def route_profile_lookup(data):
    """Use only the supplied labels, with each scheduled flight voting at most once."""
    known = data.dropna(subset=["route_profile_raw"])[["route", FLIGHT, "route_profile_raw"]]
    votes = known.drop_duplicates().drop_duplicates(["route", FLIGHT], keep=False)
    if votes.empty:
        return {}
    counts = votes.groupby(["route", "route_profile_raw"]).size().unstack(fill_value=0)
    top = counts.max(axis=1)
    confident = counts.loc[(top >= 3) & (top / counts.sum(axis=1) >= 0.8)]
    return confident.idxmax(axis=1).to_dict()


def load_data(path: Path):
    raw = pd.read_csv(path, usecols=COLUMNS, encoding="utf-8-sig", dtype="string")
    raw_sources = raw["source"].value_counts(dropna=False).rename_axis("Bron").reset_index(name="Ruwe rijen")
    audit = [("Ruwe rijen", len(raw))]
    for column in raw.columns:
        raw[column] = raw[column].str.strip().replace("", pd.NA)
    missing = (raw.isna().sum().sort_values(ascending=False).rename("Ontbreekt")
               .rename_axis("Kolom").reset_index())

    data = raw.drop_duplicates().copy()
    audit.append(("Na ontdubbeling van ingelezen velden", len(data)))
    scope = (
        data["observation_type"].isin([ARCHIVE, LIVE]) & data["currency"].eq("EUR")
        & data["cabin"].eq("economy") & pd.to_numeric(data["passengers"]).eq(1)
        & pd.to_numeric(data["extra_baggage"]).eq(0)
    )
    data = data.loc[scope.fillna(False)].copy()
    audit.append(("Na selectie van vergelijkbare economyprijzen", len(data)))

    for column in ("observation_date", "departure_date"):
        data[column] = pd.to_datetime(data[column], format="%Y-%m-%d", errors="coerce")
    for column in [PRICE, "duration_min", DAYS]:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    recalculated = (data["departure_date"] - data["observation_date"]).dt.days
    edits = int((recalculated.notna() & recalculated.ne(data[DAYS]).fillna(True)).sum())
    data[DAYS] = recalculated
    valid_time = data["departure_time_local"].str.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", na=False)
    valid = (
        np.isfinite(data[PRICE]) & data[PRICE].gt(0) & data[DAYS].ge(0)
        & np.isfinite(data["duration_min"]) & data["duration_min"].gt(0)
        & data["origin"].str.fullmatch("[A-Z]{3}", na=False)
        & data["destination"].str.fullmatch("[A-Z]{3}", na=False)
        & data["origin"].ne(data["destination"])
        & data["flight_number"].notna() & valid_time
    )
    data = data.loc[valid.fillna(False)].copy()
    audit.append(("Na controle op prijs, datum, route, vertrektijd en duur", len(data)))
    if data.empty:
        raise ValueError("De CSV bevat geen bruikbare economyprijzen.")

    data[DAYS] = data[DAYS].astype(int)
    data[PRICE] = data[PRICE].astype(float)
    data["duration_min"] = data["duration_min"].astype(float)
    data["route"] = data["origin"] + " → " + data["destination"]
    # Group by route, date and flight number even if two sources disagree on time.
    data[FLIGHT] = (data["route"] + "|" + data["departure_date"].dt.strftime("%Y-%m-%d")
                    + "|" + data["flight_number"].str.upper())
    calendar_seasons = ["Winter", "Lente", "Zomer", "Herfst"]
    data["season"] = data["departure_date"].dt.month.map(
        lambda month: calendar_seasons[(month % 12) // 3]
    )
    data["weekday"] = data["departure_date"].dt.dayofweek.map(dict(enumerate(WEEKDAYS)))
    hour = data["departure_time_local"].str[:2].astype(int)
    data["day_part"] = np.select(
        [hour.lt(5), hour.lt(12), hour.lt(18)], ["Nacht", "Ochtend", "Middag"], default="Avond",
    )
    data["aircraft_category"] = data["aircraft_category"].map({
        "narrowbody": "Narrow-body", "regional": "Regional", "widebody": "Wide-body",
    })
    aircraft_missing = int(data["aircraft_category"].isna().sum())
    data["aircraft_category"] = data["aircraft_category"].fillna(data["aircraft_type"].map({
        "E190-E2": "Regional", "Canadair (Bombardier) Regional Jet 1000": "Regional",
        "Airbus A220-300 Passenger": "Narrow-body", "Airbus A220-100 Passenger": "Narrow-body",
    }))
    data["aircraft_category"] = data["aircraft_category"].fillna(UNKNOWN)
    data["airline"] = data["airline"].fillna(UNKNOWN)
    data["source"] = data["source"].fillna(UNKNOWN)
    data["route_profile_raw"] = data["route_profile"].map({
        "leisure": "Vakantie", "gemengd": "Gemengd", "zakelijk/gemengd": "Zakelijk / gemengd",
    })

    # Multiple quotes from the same source on the same day count as one daily observation.
    daily_key = [FLIGHT, "source", "observation_date"]
    data[PRICE] = data.groupby(daily_key, dropna=False)[PRICE].transform("median")
    data = data.sort_values(
        "aircraft_category", key=lambda column: column.eq(UNKNOWN), kind="stable"
    ).drop_duplicates(daily_key).copy()
    audit.append(("Dagmetingen over na samenvoeging per vlucht en bron", len(data)))
    data["route_profile"] = data["route"].map(route_profile_lookup(data)).fillna(UNKNOWN)
    data["horizon"] = horizons(data[DAYS])
    route_names = data.dropna(subset=["city_pair"]).groupby(["route", "city_pair"]).size()
    route_names = route_names.sort_values(ascending=False).reset_index().drop_duplicates("route")
    names = route_names.set_index("route")["city_pair"].to_dict()
    return data.reset_index(drop=True), {
        "steps": pd.DataFrame(audit, columns=["Stap", "Rijen"]),
        "missing": missing,
        "raw_sources": raw_sources,
        "days_corrected": edits,
        "aircraft_missing": aircraft_missing,
        "route_names": names,
    }
