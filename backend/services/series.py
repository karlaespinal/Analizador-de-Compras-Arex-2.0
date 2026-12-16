"""Series declarativas compartidas entre Dashboard y chat."""
import pandas as pd
from backend.services.arex_agent.selection import mask_for


def grouped_points(df, args):
    df = df.loc[mask_for(df, args.get("filters", []))]
    group = df[args["group"]]
    if args.get("monthly"):
        group = pd.to_datetime(group, errors="coerce", dayfirst=True).dt.to_period("M").astype("string")
    metric = df[args["metric"]]
    agg = args.get("aggregate", "sum")
    if agg != "count":
        metric = pd.to_numeric(metric, errors="raise")
    values = metric.groupby(group, observed=True).agg(agg)
    values = values.tail(24) if args.get("monthly") else values.nlargest(24)
    rows = [{"label": str(k)[:100], "value": v} for k, v in values.items()]
    return rows
