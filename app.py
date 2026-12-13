import json

import numpy as np
import pandas as pd
import streamlit as st

from ticket_data import (
    DAYS, DAY_PARTS, FLIGHT, HORIZONS, LABELS, PRICE, SEASONS, WEEKDAYS,
)
from ticket_data import horizons as booking_windows
from ticket_models import (
    DATA_PATH, FOREST, LOGISTIC, REFERENCE, REPORT_PATH, data_hash, fit_models, forecast,
)
from ticket_ui import ACTUAL, chart, dataset, euro, labels, number, show_table


st.set_page_config(page_title="Europese ticketprijzen", page_icon=":material/flight_takeoff:", layout="wide")
COMPARISON = "Vergelijking"


@st.cache_data(max_entries=2)
def validation_report(data_revision, report_revision):
    if report_revision is None:
        return None
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    return report if report["csv_sha256"] == data_hash(DATA_PATH) else None


@st.cache_resource(max_entries=2, show_spinner="De S-curve en Random Forest trainen…")
def dashboard_models(revision, additional, parameters, _data):
    return fit_models(_data, additional, parameters)


def scenario_filter(data, column, order=None):
    present = set(data[column].unique())
    values = sorted(present) if order is None else [value for value in order if value in present]
    key = f"scenario_{column}"
    if st.session_state.get(key) not in [None, *values]:
        st.session_state[key] = None
    choice = st.selectbox(
        LABELS[column], [None, *values], key=key,
        format_func=lambda value: "Alle" if value is None else (
            f"{value:g} min" if column == "duration_min" else str(value)
        ),
    )
    return data if choice is None else data.loc[data[column].eq(choice)]


def select_flight_profile(data):
    with st.sidebar:
        st.subheader("Vluchtprofiel", anchor=False)
        origins = sorted(data["origin"].unique())
        origin = st.selectbox(
            "Vertrekluchthaven", origins, key="origin", index=origins.index("AMS") if "AMS" in origins else 0,
        )
        outbound = data.loc[data["origin"].eq(origin)]
        destinations = sorted(outbound["destination"].unique())
        if st.session_state.get("destination") not in destinations:
            st.session_state["destination"] = "MAD" if origin == "AMS" and "MAD" in destinations else destinations[0]
        destination = st.selectbox("Bestemmingsluchthaven", destinations, key="destination")
        subset = outbound.loc[outbound["destination"].eq(destination)]
        subset = scenario_filter(subset, "aircraft_category")
        subset = scenario_filter(subset, "season", SEASONS)
        subset = scenario_filter(subset, "weekday", WEEKDAYS)
        subset = scenario_filter(subset, "day_part", DAY_PARTS)
        subset = scenario_filter(subset, "duration_min")
        subset = scenario_filter(subset, "airline")
    return subset


def booking_control(first, last):
    with st.container(border=True, gap="xxsmall"):
        st.subheader("Boekingsmoment", anchor=False)
        if first == last:
            st.caption(f"Voor dit vluchtprofiel zijn alleen metingen beschikbaar op {first} dagen vóór vertrek.")
            return first
        bounds = (first, last)
        if st.session_state.get("booking_bounds") != bounds or "booking_day" not in st.session_state:
            previous = st.session_state.get("booking_day", st.session_state.get("preferred_booking_day", 14))
            st.session_state["booking_day"] = min(max(previous, first), last)
            st.session_state["booking_bounds"] = bounds
        day = st.slider("Dagen vóór vertrek", first, last, key="booking_day")
        st.session_state["preferred_booking_day"] = day
        return day


def show_forecast(values, subset, route, day, view):
    point = values.loc[values[DAYS].eq(day)].iloc[0]
    models_to_show = [LOGISTIC, FOREST] if view == COMPARISON else [view]
    st.subheader(f"Ticketprijs op {day} dagen vóór vertrek", anchor=False)
    cards = st.columns(len(models_to_show) + 1)
    for card, model in zip(cards, models_to_show):
        card.metric(model, euro(point[model]), border=True, height="stretch")
    count = int(point["Metingen"])
    cards[-1].metric(
        "Gemeten prijs op deze dag", euro(point[ACTUAL]),
        f"{number(count)} prijsmetingen", delta_color="off", delta_arrow="off", border=True, height="stretch",
    )
    with st.container(border=True):
        st.subheader("Prijsontwikkeling vóór vertrek", anchor=False)
        chart(labels(values), LABELS[DAYS], [*models_to_show, ACTUAL], "Ticketprijs (€)",
              f"Verwachte en gemeten ticketprijzen voor {route} met een markering op {day} dagen vóór vertrek.",
              key="price_curve", selected_day=day)
        st.caption("De verticale lijn markeert het gekozen boekingsmoment. De stippen tonen gemeten gemiddelden per dag.")
    with st.expander("Prijzen per dag en export"):
        visible = [DAYS, *models_to_show, ACTUAL, "Metingen"]
        display = labels(values[visible]).round(2)
        st.caption(f"Gemiddelde over alle {number(len(subset))} prijsmetingen in de selectie · {euro(subset[PRICE].mean())}")
        show_table(display, "Voorspelde en gemeten ticketprijzen per boekingsdag.", [*models_to_show, ACTUAL])
        st.download_button("Download scenario als CSV", display.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                           file_name="ticketprijs_scenario.csv", mime="text/csv", icon=":material/download:",
                           on_click="ignore")


def show_model_details(models, view, additional):
    if view == LOGISTIC:
        with st.expander("Formule en parameters van de S-curve"):
            curve = models.logistic.curve
            st.latex(r"P(d)=P_{\min}+\frac{P_{\max}-P_{\min}}{1+e^{-6(d_0-d)/T}}")
            st.markdown(
                f"Het geschatte buigpunt $d_0$ ligt op **{curve.midpoint:.1f} dagen vóór vertrek**. "
                f"$T$ is **{curve.transition:.1f} dagen**, ongeveer de tijd tussen 5% en 95% van de "
                r"geschatte prijsstijging. Het vluchtprofiel bepaalt de prijsgrenzen $P_{\min}$ en $P_{\max}$."
            )
    elif view == FOREST:
        with st.expander("Instellingen van de Random Forest"):
            show_forest_parameters(models, additional)
    else:
        with st.expander("Belangrijkste modelparameters"):
            curve = models.logistic.curve
            st.markdown(f"**S-curve** · buigpunt {curve.midpoint:.1f} dagen vóór vertrek · overgang {curve.transition:.1f} dagen")
            show_forest_parameters(models, additional)


def show_forest_parameters(models, additional):
    forest = models.forest.named_steps["randomforestregressor"]
    st.markdown(
        f"**Random Forest** · {forest.n_estimators} bomen · maximale diepte {forest.max_depth} · "
        f"minimaal {forest.min_samples_leaf} metingen per blad · max_features {forest.max_features:.0%}"
    )
    if additional:
        st.caption("Toegevoegde invoervariabelen · " + ", ".join(LABELS[column].lower() for column in additional))


def show_model_page(data, subset, info, report, revision, view):
    route = subset["route"].iloc[0]
    name = info["route_names"].get(route)
    st.header(f"{route} · {name}" if name else route, anchor=False)
    flight_count = subset[FLIGHT].nunique()
    st.caption(f"{number(flight_count)} vluchten · {number(len(subset))} prijsmetingen")
    first, last = int(subset[DAYS].min()), int(subset[DAYS].max())
    day = booking_control(first, last)
    if flight_count < 10:
        st.warning("Dit profiel bevat minder dan tien vluchten. De gemeten prijzen zijn gevoelig voor uitschieters.")
    if report is None and view != LOGISTIC:
        st.info("Random Forest gebruikt de standaardinstellingen voor deze versie van de CSV.")
    additional = tuple(report["additional"]) if report else ("airline", "route_profile")
    parameters = report["parameters"] if report else {}
    models = dashboard_models(revision, additional, parameters, data)
    values = forecast(models, subset, np.arange(first, last + 1))
    show_forecast(values, subset, route, day, view)
    show_model_details(models, view, additional)
    if view == COMPARISON:
        show_evaluation(report, day)


def show_evaluation(report, day):
    st.header("Prestaties op ongeziene vluchten", anchor=False)
    if report is None:
        st.info("Voor deze versie van de CSV is nog geen validatierapport beschikbaar.")
        st.code(r".\.venv\Scripts\python.exe ticket_models.py", language="powershell")
        return
    results = pd.DataFrame(report["results"])
    scope = st.segmented_control("Toetsset", list(results["Toets"].unique()),
                                  default=results["Toets"].iloc[0], required=True, key="evaluation_scope")
    scores = results.loc[results["Toets"].eq(scope)].drop(columns="Toets")
    for card, (_, row) in zip(st.columns(len(scores)), scores.iterrows()):
        card.metric(row["Model"], euro(row["RMSE (€)"]), border=True, help="RMSE op deze toetsset.")
    st.caption("MAE is de gemiddelde absolute afwijking. RMSE straft grote afwijkingen zwaarder. Positieve bias betekent gemiddeld te hoge voorspellingen.")
    score_columns = ["MAE (€)", "RMSE (€)", "Bias (€)"]
    show_table(scores, "Foutmaten en toetsomvang per voorspelmodel.", score_columns)
    if scope == "Recente economyprijzen":
        st.caption("Deze extra toets combineert een andere meetperiode en andere prijsbronnen. De dataset laat hun afzonderlijke invloed niet zien.")

    horizons = pd.DataFrame(report["horizons"])
    horizon_scores = horizons.loc[horizons["Toets"].eq(scope)].drop(columns="Toets")
    booking_window = booking_windows(pd.Series([day])).iloc[0]
    selected_scores = horizon_scores.loc[horizon_scores["Boekingsvenster"].eq(booking_window)]
    comparison = horizon_scores.pivot(index="Boekingsvenster", columns="Model", values="RMSE (€)")
    comparison = comparison.reindex([group for group in HORIZONS if group in comparison.index]).reset_index()
    with st.container(border=True):
        st.subheader("Voorspelfout per boekingsvenster", anchor=False)
        st.caption(f"Het gekozen boekingsmoment valt in **{booking_window}**. De foutmaten komen uit de volledige toetsset voor dat venster.")
        if selected_scores.empty:
            st.info("De toetsset bevat geen metingen voor dit boekingsvenster.")
        else:
            show_table(selected_scores, "Voorspelfouten voor het boekingsvenster van de gekozen dag.", score_columns)
        chart(comparison.round(2), "Boekingsvenster", [LOGISTIC, FOREST, REFERENCE], "RMSE (€)",
              "Voorspelfouten van beide modellen en het routegemiddelde per boekingsvenster.",
              key="horizon_error", kind="bar")
        with st.expander("Foutmaten voor alle boekingsvensters"):
            show_table(horizon_scores, "Voorspelfouten en aantallen per model en boekingsvenster.", score_columns)

    st.subheader("Toegevoegde variabelen", anchor=False)
    st.caption(f"Gekozen op de chronologische validatieset · {report['feature_label']}. "
               "Alle varianten gebruiken dezelfde afgestemde instellingen en dezelfde validatieset.")
    show_table(pd.DataFrame(report["features"]).drop(columns="kolommen"),
               "Effect van maatschappij en routeprofiel op de Random Forest-validatiefout.", score_columns)

    with st.expander("Trainingsopzet, vijfvoudige cross-validatie en Grid Search"):
        st.markdown(
            f"Het archief is op vertrekdatum verdeeld in ongeveer 70% training, 15% validatie en 15% eindtest "
            f"op vluchtniveau. De validatieperiode begint op **{report['validation_start']}** en de eindtest "
            f"op **{report['test_start']}**. Voor elke toets tellen alleen prijzen mee die vanaf de start "
            "van die periode zijn waargenomen. Daardoor kunnen de aantallen na filtering afwijken van de verhouding. "
            "Het referentiemodel voorspelt het gemiddelde van de trainingsprijzen voor de route."
        )
        show_table(pd.DataFrame(report["splits"]), "Omvang van trainings-, validatie- en toetssets.")
        st.markdown(
            "Binnen de eerste trainingsperiode doorloopt elke hyperparametercombinatie vijf vouwen. "
            "Metingen voor dezelfde vlucht blijven in één vouw. De grid is gerangschikt op gemiddelde RMSE. "
            "De Random Forest-score per vouw gebruikt de beste gridcombinatie met beide extra variabelen."
        )
        grid = pd.DataFrame(report["grid"])
        show_table(grid, "Geteste hyperparameters met spreiding en RMSE per vouw.",
                   [column for column in grid if column.startswith(("RMSE", "Vouw"))])
        cv = pd.DataFrame(report["cv"]).pivot(index="Vouw", columns="Model", values="RMSE (€)").reset_index()
        show_table(cv, "Vijfvoudige validatie-RMSE per model en vouw.", [LOGISTIC, FOREST, REFERENCE])
        st.caption("Na selectie zijn beide modellen opnieuw getraind op de archiefvluchten vóór de eindtest. "
                   "De scenariovoorspellingen gebruiken daarna alle bruikbare dagmetingen.")


st.title("Europese ticketprijzen", anchor=False)
st.caption("Verwachte prijs van een enkele economyreis voor het gekozen boekingsmoment.")

try:
    data_stat = DATA_PATH.stat()
    revision = (data_stat.st_mtime_ns, data_stat.st_size)
    data, info = dataset(revision)
    report_revision = REPORT_PATH.stat().st_mtime_ns if REPORT_PATH.is_file() else None
    report = validation_report(revision, report_revision)
except (OSError, ValueError) as error:
    st.error(f"Het dashboard kon de gegevens niet laden. {error}")
    st.stop()

subset = select_flight_profile(data)
st.html("""<style>
    .st-key-model_navigation [role="tablist"] { justify-content: safe center; }
</style>""")
views = [LOGISTIC, FOREST, COMPARISON]
with st.container(key="model_navigation"):
    tabs = st.tabs(views, key="model_tab", on_change="rerun")
    for view, tab in zip(views, tabs):
        if tab.open:
            with tab:
                show_model_page(data, subset, info, report, revision, view)
