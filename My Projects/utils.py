from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO

import pandas as pd
import plotly.express as px

STAGES = [
    "Pre-Analysis",
    "Occupational Profile (OP)",
    "Functional Analysis (FA)",
    "Qualification Design",
    "Internal SME Review",
    "Industrial SME Review",
    "Submission Documentation Preparation",
    "Internal QA Review",
    "AWB Validation",
    "NQC Endorsement",
]

STATUS_COLORS = {
    "Leading": "#1d4ed8",
    "Completed": "#16a34a",
    "In Progress": "#f59e0b",
    "Delayed": "#dc2626",
    "Not Started": "#6b7280",
    "Unknown": "#94a3b8",
}

DATE_DISPLAY_FORMAT = "%a. - %d-%b-%Y"


def normalize_datetime_columns(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    clean_df = df.copy()
    for column in columns:
        if column in clean_df.columns:
            clean_df[column] = pd.to_datetime(clean_df[column], errors="coerce")
    return clean_df


def calculate_stage_status(row: pd.Series, today: pd.Timestamp | None = None) -> str:
    today = (today or pd.Timestamp.today()).normalize()
    planned_end = _normalize_date(row.get("planned_end_date"))
    actual_start = _normalize_date(row.get("actual_start_date"))
    actual_end = _normalize_date(row.get("actual_end_date"))

    if pd.notna(actual_end) and pd.notna(planned_end):
        if actual_end < planned_end:
            return "Leading"
        if actual_end == planned_end:
            return "Completed"
        return "Delayed"

    if pd.notna(actual_start) and pd.isna(actual_end) and pd.notna(planned_end) and today <= planned_end:
        return "In Progress"

    if pd.isna(actual_start) and pd.isna(actual_end) and pd.notna(planned_end) and today <= planned_end:
        return "Not Started"

    if pd.isna(actual_end) and pd.notna(planned_end) and today > planned_end:
        return "Delayed"

    if pd.notna(actual_end) and pd.isna(planned_end):
        return "Completed"

    if pd.notna(actual_start) and pd.isna(actual_end):
        return "In Progress"

    return "Not Started"


def calculate_delay_days(row: pd.Series, today: pd.Timestamp | None = None) -> int:
    today = (today or pd.Timestamp.today()).normalize()
    planned_end = _normalize_date(row.get("planned_end_date"))
    actual_end = _normalize_date(row.get("actual_end_date"))
    status = row.get("status")

    if status != "Delayed" or pd.isna(planned_end):
        return 0

    if pd.notna(actual_end):
        return max((actual_end - planned_end).days, 0)
    return max((today - planned_end).days, 0)


def calculate_risk_flag(row: pd.Series) -> str:
    return "At Risk" if row.get("status") == "Delayed" else "On Track"


def calculate_stage_duration(row: pd.Series) -> float | None:
    actual_start = _normalize_date(row.get("actual_start_date"))
    actual_end = _normalize_date(row.get("actual_end_date"))
    if pd.notna(actual_start) and pd.notna(actual_end):
        return float((actual_end - actual_start).days)
    return None


def enrich_stage_data(stages_df: pd.DataFrame, qualifications_df: pd.DataFrame) -> pd.DataFrame:
    stage_df = stages_df.copy()
    stage_df = normalize_datetime_columns(
        stage_df,
        ["planned_start_date", "planned_end_date", "actual_start_date", "actual_end_date"],
    )
    if stage_df.empty:
        base_columns = list(stage_df.columns) + ["status", "delay_days", "risk_flag", "duration_days"]
        return pd.DataFrame(columns=base_columns)

    stage_df["status"] = stage_df.apply(calculate_stage_status, axis=1)
    stage_df["delay_days"] = stage_df.apply(calculate_delay_days, axis=1)
    stage_df["risk_flag"] = stage_df.apply(calculate_risk_flag, axis=1)
    stage_df["duration_days"] = stage_df.apply(calculate_stage_duration, axis=1)
    merged = stage_df.merge(qualifications_df, on="qualification_id", how="left")
    return merged


def add_business_days(start_value, duration_days: int) -> date | None:
    if start_value is None or duration_days is None or duration_days <= 0:
        return None

    current = pd.to_datetime(start_value, errors="coerce")
    if pd.isna(current):
        return None

    current_date = current.date()
    remaining_days = duration_days - 1
    while remaining_days > 0:
        current_date += timedelta(days=1)
        if current_date.weekday() < 5:
            remaining_days -= 1
    return current_date


def next_business_day(value) -> date | None:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None

    current_date = parsed.date() + timedelta(days=1)
    while current_date.weekday() >= 5:
        current_date += timedelta(days=1)
    return current_date


def format_display_date(value) -> str:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return ""
    return parsed.strftime(DATE_DISPLAY_FORMAT)


def build_kpi_summary(stage_df: pd.DataFrame, qualifications_df: pd.DataFrame) -> dict:
    total_active = int(qualifications_df["qualification_id"].nunique()) if not qualifications_df.empty else 0
    delayed_qualification_ids = (
        stage_df.loc[stage_df["status"] == "Delayed", "qualification_id"].dropna().unique().tolist()
        if not stage_df.empty
        else []
    )
    delayed_pct = round((len(delayed_qualification_ids) / total_active) * 100, 1) if total_active else 0.0
    status_counts = stage_df["status"].value_counts().to_dict() if not stage_df.empty else {}
    status_pct = {
        status: round((count / len(stage_df)) * 100, 1) if len(stage_df) else 0.0
        for status, count in status_counts.items()
    }
    stage_avg = (
        stage_df.groupby("stage_name", dropna=False)["duration_days"].mean().reindex(STAGES).round(1)
        if not stage_df.empty
        else pd.Series(index=STAGES, dtype="float64")
    )

    high_risk_qualifications = (
        stage_df.loc[stage_df["risk_flag"] == "At Risk", "qualification_id"].dropna().nunique()
        if not stage_df.empty
        else 0
    )

    return {
        "total_active_qualifications": total_active,
        "delayed_qualification_pct": delayed_pct,
        "status_percentages": status_pct,
        "average_duration_by_stage": stage_avg.fillna(0),
        "high_risk_qualifications": int(high_risk_qualifications),
        "leading_stages": int(status_counts.get("Leading", 0)),
        "completed_stages": int(status_counts.get("Completed", 0)),
        "in_progress_stages": int(status_counts.get("In Progress", 0)),
    }


def build_average_duration_chart(stage_df: pd.DataFrame):
    chart_df = (
        stage_df.groupby("stage_name", dropna=False)["duration_days"].mean().reindex(STAGES).reset_index()
        if not stage_df.empty
        else pd.DataFrame({"stage_name": STAGES, "duration_days": [0] * len(STAGES)})
    )
    chart_df["duration_days"] = chart_df["duration_days"].fillna(0)
    return px.bar(
        chart_df,
        x="stage_name",
        y="duration_days",
        title="Average Duration by Stage",
        labels={"stage_name": "Stage", "duration_days": "Average Duration (Days)"},
        color="duration_days",
        color_continuous_scale="Blues",
    )


def build_status_distribution_chart(stage_df: pd.DataFrame):
    chart_df = (
        stage_df["status"].value_counts().rename_axis("status").reset_index(name="count")
        if not stage_df.empty
        else pd.DataFrame({"status": list(STATUS_COLORS.keys())[:-1], "count": [0, 0, 0, 0, 0]})
    )
    return px.pie(
        chart_df,
        names="status",
        values="count",
        hole=0.5,
        title="Stage Status Distribution",
        color="status",
        color_discrete_map=STATUS_COLORS,
    )


def build_delayed_stages_chart(stage_df: pd.DataFrame):
    delayed_df = (
        stage_df.loc[stage_df["status"] == "Delayed"]
        .groupby("qualification_title", dropna=False)
        .size()
        .reset_index(name="delayed_stage_count")
        .sort_values("delayed_stage_count", ascending=False)
        if not stage_df.empty
        else pd.DataFrame({"qualification_title": [], "delayed_stage_count": []})
    )
    if delayed_df.empty:
        delayed_df = pd.DataFrame({"qualification_title": ["No Delays"], "delayed_stage_count": [0]})
    return px.bar(
        delayed_df,
        x="qualification_title",
        y="delayed_stage_count",
        title="Delayed Stages by Qualification",
        labels={
            "qualification_title": "Qualification",
            "delayed_stage_count": "Delayed Stages",
        },
        color_discrete_sequence=["#dc2626"],
    )


def build_stage_summary_table(stage_df: pd.DataFrame) -> pd.DataFrame:
    if stage_df.empty:
        return pd.DataFrame(
            columns=[
                "Qualification ID",
                "Qualification Title",
                "Qualification Developer",
                "Stage",
                "Planned Duration (Workdays)",
                "Planned Start",
                "Planned End",
                "Actual Start",
                "Actual End",
                "Status",
                "Delay Days",
                "Risk Flag",
                "Duration (Days)",
            ]
        )

    summary_df = stage_df[
        [
            "qualification_id",
            "qualification_title",
            "qualification_developer",
            "stage_name",
            "planned_duration_days",
            "planned_start_date",
            "planned_end_date",
            "actual_start_date",
            "actual_end_date",
            "status",
            "delay_days",
            "risk_flag",
            "duration_days",
        ]
    ].copy()
    summary_df.columns = [
        "Qualification ID",
        "Qualification Title",
        "Qualification Developer",
        "Stage",
        "Planned Duration (Workdays)",
        "Planned Start",
        "Planned End",
        "Actual Start",
        "Actual End",
        "Status",
        "Delay Days",
        "Risk Flag",
        "Duration (Days)",
    ]
    return _format_date_columns(summary_df)


def build_high_risk_table(stage_df: pd.DataFrame) -> pd.DataFrame:
    if stage_df.empty:
        return pd.DataFrame(columns=["Qualification ID", "Qualification Title", "Qualification Developer", "Project Manager", "Delayed Stages"])

    risk_df = (
        stage_df.loc[stage_df["risk_flag"] == "At Risk"]
        .groupby(["qualification_id", "qualification_title", "qualification_developer", "project_manager"], dropna=False)
        .size()
        .reset_index(name="Delayed Stages")
        .sort_values("Delayed Stages", ascending=False)
    )
    risk_df.columns = ["Qualification ID", "Qualification Title", "Qualification Developer", "Project Manager", "Delayed Stages"]
    return risk_df


def build_stage_duration_summary(stage_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    overall_df = (
        stage_df.groupby("stage_name", dropna=False)["duration_days"]
        .mean()
        .reindex(STAGES)
        .reset_index(name="average_duration_days")
        if not stage_df.empty
        else pd.DataFrame({"stage_name": STAGES, "average_duration_days": [None] * len(STAGES)})
    )
    overall_df.columns = ["Stage", "Average Duration (Days)"]

    per_qualification_df = (
        stage_df.pivot_table(
            index=["qualification_id", "qualification_title"],
            columns="stage_name",
            values="duration_days",
            aggfunc="mean",
        )
        .reindex(columns=STAGES)
        .reset_index()
        if not stage_df.empty
        else pd.DataFrame(columns=["qualification_id", "qualification_title", *STAGES])
    )
    per_qualification_df = per_qualification_df.rename(
        columns={
            "qualification_id": "Qualification ID",
            "qualification_title": "Qualification Title",
        }
    )
    return overall_df.round(1), per_qualification_df.round(1)


def export_dataframe_to_excel(df: pd.DataFrame, sheet_name: str = "Data") -> bytes:
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
    output.seek(0)
    return output.getvalue()


def _normalize_date(value):
    normalized = pd.to_datetime(value, errors="coerce")
    if pd.isna(normalized):
        return pd.NaT
    return normalized.normalize()


def _format_date_columns(df: pd.DataFrame) -> pd.DataFrame:
    formatted = df.copy()
    for column in formatted.columns:
        if pd.api.types.is_datetime64_any_dtype(formatted[column]):
            formatted[column] = formatted[column].apply(format_display_date)
    return formatted
