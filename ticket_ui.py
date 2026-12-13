import pandas as pd
import streamlit as st

from ticket_data import DAYS, LABELS, load_data
from ticket_models import DATA_PATH, FOREST, LOGISTIC, REFERENCE


ACTUAL = "Gemeten gemiddelde"
COLORS = ["#16827c", "#466fd8", "#8b687b", "#bb7931"]
SERIES_COLORS = {LOGISTIC: COLORS[0], FOREST: COLORS[1], ACTUAL: COLORS[2], REFERENCE: COLORS[3]}


@st.cache_data(max_entries=2, show_spinner="Prijsgegevens inlezen en opschonen…")
def dataset(revision):
    return load_data(DATA_PATH)


def number(value):
    return f"{value:,}".replace(",", ".")


def euro(value):
    if pd.isna(value):
        return "—"
    return f"€ {value:,.2f}".translate(str.maketrans(",.", ".,"))


def labels(frame):
    return frame.rename(columns=LABELS)


def show_table(frame, alt, euro_columns=()):
    st.dataframe(
        frame, hide_index=True, alt=alt,
        column_config={c: st.column_config.NumberColumn(format="%.2f") for c in euro_columns},
    )


def chart(frame, x, series, y_title, alt, *, key, kind="line", selected_day=None):
    booking_days = x == LABELS[DAYS]
    x_axis = {
        "type": "value" if booking_days else "category", "axisLabel": {"hideOverlap": True},
    }
    if booking_days:
        first, last = int(frame[x].min()), int(frame[x].max())
        x_axis.update({
            "inverse": selected_day is None, "min": first, "max": last if first < last else last + 1,
            "minInterval": 1, "name": x, "nameLocation": "middle", "nameGap": 30,
        })
    curves = []
    for i, label in enumerate(series):
        observed = label == ACTUAL
        curve = {
            "name": label, "type": "scatter" if observed else kind,
            "encode": {"x": x, "y": label, "tooltip": [label, "Metingen"] if observed else [label]},
            "itemStyle": {"color": SERIES_COLORS.get(label, COLORS[i % len(COLORS)])},
        }
        if kind == "line" and not observed:
            curve.update({"showSymbol": not booking_days or len(frame) == 1, "lineStyle": {"width": 3}})
        if selected_day is not None and i == 0:
            curve["markLine"] = {
                "silent": True, "symbol": "none",
                "label": {"show": True, "position": "insideEndTop", "formatter": f"{selected_day} dagen"},
                "data": [{"xAxis": selected_day}],
            }
        curves.append(curve)
    options = {
        "color": COLORS, "animation": False,
        "dataset": {"source": frame.reset_index(drop=True)},
        "grid": {"left": 56, "right": 22, "top": 62, "bottom": 65},
        "legend": {"top": 5, "type": "scroll"},
        "tooltip": {"trigger": "axis", "confine": True},
        "xAxis": x_axis,
        "yAxis": {"type": "value", "name": y_title, "axisLabel": {"hideOverlap": True}},
        "series": curves,
    }
    st.echarts_chart(options, height=375, key=key, alt=alt)
