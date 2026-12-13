import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares
from scipy.special import expit
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import GridSearchCV, GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

from ticket_data import (
    ARCHIVE, BASE_CATEGORIES, DAYS, EXTRA_CATEGORIES, FEATURES, FLIGHT, LIVE, PRICE,
    UNKNOWN, load_data, route_profile_lookup,
)


LOGISTIC = "S-curve"
FOREST = "Random Forest"
REFERENCE = "Routegemiddelde"
PROJECT_DIR = Path(__file__).resolve().parent
DATA_PATH = next(
    (path for path in [
        PROJECT_DIR / "data" / "Europese_ticketprijzen.csv",
        PROJECT_DIR / "data" / "Europese_ticketprijzen.csv.gz",
        PROJECT_DIR.parent / "data" / "Europese_ticketprijzen.csv",
    ] if path.is_file()),
    PROJECT_DIR / "data" / "Europese_ticketprijzen.csv",
)
REPORT_PATH = PROJECT_DIR / "modelvalidatie.json"


@dataclass(frozen=True)
class Curve:
    log_ratio: float
    midpoint: float
    transition: float

    def multiplier(self, days):
        return 1 + np.expm1(self.log_ratio) * expit(6 * (self.midpoint - days) / self.transition)


def fit_curve(data):
    """Estimate the shape from price changes within the same flight and source."""
    groups = data.groupby([FLIGHT, "source"]).ngroup().to_numpy(dtype=int)
    if not len(groups):
        raise ValueError("Er zijn geen trainingsmetingen.")
    counts = np.bincount(groups)
    repeated = counts[groups] > 1
    if not repeated.any():
        return Curve(0, 14, 30)
    groups = groups[repeated]
    days = data.loc[repeated, DAYS].to_numpy(dtype=float)
    log_prices = np.log(data.loc[repeated, PRICE].to_numpy(dtype=float))

    def within_group(values):
        totals = np.bincount(groups, weights=values, minlength=len(counts))
        return values - totals[groups] / counts[groups]

    observed = within_group(log_prices)
    weights = 1 / np.sqrt(counts[groups])

    def residual(params):
        curve = Curve(*params)
        fitted = within_group(np.log(curve.multiplier(days)))
        return (fitted - observed) * weights

    max_day = max(float(days.max()), 2)
    fit = least_squares(
        residual, [0.7, min(14, max_day), 30],
        bounds=([0, 0, 2], [np.log(20), max_day, max(30, 2 * max_day)]),
        loss="soft_l1", f_scale=0.15, max_nfev=100,
    )
    return Curve(*map(float, fit.x))


@dataclass
class LogisticPriceModel:
    curve: Curve
    baseline: object

    def predict(self, data):
        base_price = np.maximum(0, self.baseline.predict(data))
        return base_price * self.curve.multiplier(data[DAYS].to_numpy(dtype=float))


class RouteProfile(TransformerMixin, BaseEstimator):
    def fit(self, data, y=None):
        self.lookup_ = route_profile_lookup(data)
        return self

    def transform(self, data):
        return data.assign(route_profile=data["route"].map(self.lookup_).fillna(UNKNOWN))


def fit_logistic(data):
    curve = fit_curve(data)
    factor = curve.multiplier(data[DAYS].to_numpy(dtype=float))
    transformer = ColumnTransformer([
        ("labels", OneHotEncoder(handle_unknown="ignore"), BASE_CATEGORIES + EXTRA_CATEGORIES),
        ("duration", StandardScaler(), ["duration_min"]),
    ])
    baseline = make_pipeline(RouteProfile(), transformer, Ridge(alpha=30, solver="lsqr"))
    baseline.fit(data, data[PRICE].to_numpy() / factor, ridge__sample_weight=factor**2)
    return LogisticPriceModel(curve, baseline)


def forest_pipeline(additional, parameters):
    transformer = ColumnTransformer([
        ("labels", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1),
         BASE_CATEGORIES + list(additional)),
        ("numbers", "passthrough", [DAYS, "duration_min"]),
    ])
    defaults = {"max_depth": 18, "min_samples_leaf": 8, "max_features": 0.9}
    forest = RandomForestRegressor(
        n_estimators=70, random_state=42, n_jobs=4, **(defaults | parameters),
    )
    transforms = [RouteProfile(), transformer] if "route_profile" in additional else [transformer]
    return make_pipeline(*transforms, forest)


def fit_forest(data, additional, parameters):
    return forest_pipeline(additional, parameters).fit(data, data[PRICE])


@dataclass
class PriceModels:
    logistic: LogisticPriceModel
    forest: object

    def predict(self, data):
        return {LOGISTIC: self.logistic.predict(data), FOREST: self.forest.predict(data)}


def fit_models(data, additional, parameters):
    return PriceModels(fit_logistic(data), fit_forest(data, additional, parameters))


def forecast(models, scenario, days):
    # Keep a fixed mix of flights across every point on the booking curve.
    # Identical feature combinations share a prediction and keep their flight weight.
    mix = (scenario.drop_duplicates(FLIGHT).groupby(FEATURES).size()
           .rename("weight").reset_index())
    grid = pd.DataFrame({DAYS: days}).merge(mix, how="cross")
    for label, prediction in models.predict(grid).items():
        grid[label] = prediction * grid["weight"]
    by_day = grid.groupby(DAYS)[[LOGISTIC, FOREST]].sum() / mix["weight"].sum()
    actual = scenario.groupby(DAYS)[PRICE].agg(
        **{"Gemeten gemiddelde": "mean", "Metingen": "size"}
    )
    curve = by_day.join(actual).reset_index()
    curve["Metingen"] = curve["Metingen"].fillna(0).astype(int)
    return curve


def errors(data, prediction):
    delta = np.asarray(prediction) - data[PRICE].to_numpy()
    return {
        "Metingen": len(delta), "Vluchten": data[FLIGHT].nunique(),
        "MAE (€)": np.abs(delta).mean(), "RMSE (€)": np.sqrt(np.square(delta).mean()),
        "Bias (€)": delta.mean(),
    }


def reference_prediction(train, test):
    route_means = train.groupby("route")[PRICE].mean()
    return test["route"].map(route_means).fillna(train[PRICE].mean()).to_numpy()


def evaluate(data):
    archive = data.loc[data["observation_type"].eq(ARCHIVE)]
    departures = archive.drop_duplicates(FLIGHT)["departure_date"].sort_values()
    if len(departures) < 10:
        raise ValueError("Voor de chronologische vergelijking zijn minstens tien archiefvluchten nodig.")
    validation_start = departures.iloc[int(len(departures) * 0.70)]
    test_start = departures.iloc[int(len(departures) * 0.85)]
    train = archive.loc[archive["departure_date"].lt(validation_start)]
    validation = archive.loc[
        archive["departure_date"].between(validation_start, test_start, inclusive="left")
        & archive["observation_date"].ge(validation_start)
    ]
    historical = archive.loc[archive["observation_date"].ge(test_start)]
    if train[FLIGHT].nunique() < 5 or validation.empty or historical.empty:
        raise ValueError("Er zijn onvoldoende archiefvluchten in de chronologische deelsets.")
    live = data.loc[data["observation_type"].eq(LIVE) & ~data[FLIGHT].isin(archive[FLIGHT])]

    folds = GroupKFold(5)
    search = GridSearchCV(
        forest_pipeline(tuple(EXTRA_CATEGORIES), {}),
        {
            "randomforestregressor__max_depth": [16, 24],
            "randomforestregressor__min_samples_leaf": [4, 10],
            "randomforestregressor__max_features": [0.65, 1.0],
        },
        scoring="neg_root_mean_squared_error", cv=folds, refit=False, error_score="raise",
    )
    search.fit(train, train[PRICE], groups=train[FLIGHT])
    parameters = {key.split("__", 1)[1]: value for key, value in search.best_params_.items()}
    grid = []
    for i, candidate in enumerate(search.cv_results_["params"]):
        row = {key.split("__", 1)[1]: value for key, value in candidate.items()}
        row["RMSE gemiddeld (€)"] = -float(search.cv_results_["mean_test_score"][i])
        row["RMSE spreiding (€)"] = float(search.cv_results_["std_test_score"][i])
        for fold in range(5):
            row[f"Vouw {fold + 1}"] = -float(search.cv_results_[f"split{fold}_test_score"][i])
        grid.append(row)
    grid.sort(key=lambda result: result["RMSE gemiddeld (€)"])

    modifications, cv_rows = [], []
    for label, columns in [
        ("Oorspronkelijke invoer", ()),
        ("+ maatschappij", ("airline",)),
        ("+ routeprofiel", ("route_profile",)),
        ("+ maatschappij en routeprofiel", tuple(EXTRA_CATEGORIES)),
    ]:
        forest = fit_forest(train, columns, parameters)
        modifications.append({
            "Invoer Random Forest": label, "kolommen": list(columns),
            **errors(validation, forest.predict(validation)),
        })
    best_features = min(modifications, key=lambda row: row["RMSE (€)"])
    additional = best_features["kolommen"]

    for fold, (train_idx, test_idx) in enumerate(folds.split(train, groups=train[FLIGHT]), 1):
        fold_train, fold_test = train.iloc[train_idx], train.iloc[test_idx]
        for label, prediction in {
            LOGISTIC: fit_logistic(fold_train).predict(fold_test),
            REFERENCE: reference_prediction(fold_train, fold_test),
        }.items():
            cv_rows.append({"Vouw": fold, "Model": label, "RMSE (€)": errors(fold_test, prediction)["RMSE (€)"]})
        cv_rows.append({"Vouw": fold, "Model": FOREST, "RMSE (€)": grid[0][f"Vouw {fold}"]})

    refit = archive.loc[archive["departure_date"].lt(test_start)]
    models = fit_models(refit, additional, parameters)
    rows, by_horizon = [], []

    def split_results(name, test):
        predictions = models.predict(test)
        predictions[REFERENCE] = reference_prediction(refit, test)
        for label, prediction in predictions.items():
            rows.append({"Toets": name, "Model": label, **errors(test, prediction)})
            for horizon, positions in test.groupby("horizon", observed=True).indices.items():
                by_horizon.append({
                    "Toets": name, "Boekingsvenster": horizon, "Model": label,
                    **errors(test.iloc[positions], prediction[positions]),
                })

    split_results("Latere archiefvluchten", historical)
    if not live.empty:
        split_results("Recente economyprijzen", live)
    return {
        "parameters": parameters, "additional": additional, "feature_label": best_features["Invoer Random Forest"],
        "validation_start": validation_start.strftime("%d-%m-%Y"), "test_start": test_start.strftime("%d-%m-%Y"),
        "splits": [
            {"Deelset": name, "Dagmetingen": len(part), "Vluchten": part[FLIGHT].nunique()}
            for name, part in [
                ("Training en vijfvoudige CV", train), ("Chronologische validatie", validation),
                ("Model opnieuw getraind vóór eindtest", refit), ("Eindtest archief", historical),
                ("Externe test op recentere bronnen", live),
            ]
        ],
        "results": rows, "horizons": by_horizon, "features": modifications, "grid": grid, "cv": cv_rows,
    }


def data_hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


if __name__ == "__main__":
    fingerprint = data_hash(DATA_PATH)
    data, _ = load_data(DATA_PATH)
    report = evaluate(data)
    if fingerprint != data_hash(DATA_PATH):
        raise RuntimeError("De CSV is gewijzigd tijdens de modelvalidatie.")
    report["csv_sha256"] = fingerprint
    ready = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    temporary = REPORT_PATH.with_suffix(".json.tmp")
    temporary.write_text(ready + "\n", encoding="utf-8")
    temporary.replace(REPORT_PATH)
    print(f"Modelvalidatie opgeslagen in {REPORT_PATH.name}")
