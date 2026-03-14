from __future__ import annotations

import math
import sqlite3

import pandas as pd
import streamlit as st
from sqlite3 import IntegrityError

from database import (
    add_qualification,
    bulk_upsert_stage_dates,
    delete_qualification,
    init_db,
    read_qualifications,
    read_stages,
    read_stages_for_qualification,
    seed_missing_stages,
    update_qualification,
)
from utils import (
    STAGES,
    STATUS_COLORS,
    add_business_days,
    build_average_duration_chart,
    build_delayed_stages_chart,
    build_high_risk_table,
    build_kpi_summary,
    build_stage_duration_summary,
    build_stage_summary_table,
    build_status_distribution_chart,
    enrich_stage_data,
    export_dataframe_to_excel,
    format_display_date,
    next_business_day,
)

DEVELOPER_NAME = "Rose Hasan"
DEVELOPER_ROLE = "Qualification Developer"
CACHE_TTL_SECONDS = 60

st.set_page_config(page_title="Qualification Development Dashboard", layout="wide")


def main() -> None:
    init_db()
    st.markdown(get_app_styles(), unsafe_allow_html=True)
    st.title("Qualification Development Dashboard")
    st.caption("Track qualification development projects across all 10 lifecycle stages.")

    page = st.sidebar.radio(
        "Navigation",
        [
            "Dashboard",
            "Qualification Register",
            "Planned Dates Entry",
            "Actual Progress Entry",
            "Stage Analysis",
            "Summary Analysis",
        ],
    )
    render_sheet_header(page)

    try:
        qualifications_df = load_qualifications()
        seed_missing_stages(qualifications_df["qualification_id"].tolist(), STAGES)
        clear_stage_caches_after_seed()
    except sqlite3.Error as exc:
        st.error(f"Database error: {exc}")
        st.stop()
    except Exception as exc:
        st.error(f"Unexpected application error: {exc}")
        st.stop()

    if page == "Dashboard":
        stage_df = load_enriched_stage_data(qualifications_df)
        render_dashboard(qualifications_df, stage_df)
    elif page == "Qualification Register":
        render_qualification_register(qualifications_df)
    elif page == "Planned Dates Entry":
        render_stage_entry_page(qualifications_df, entry_type="planned")
    elif page == "Actual Progress Entry":
        render_stage_entry_page(qualifications_df, entry_type="actual")
    elif page == "Stage Analysis":
        render_stage_analysis(qualifications_df)
    elif page == "Summary Analysis":
        stage_df = load_enriched_stage_data(qualifications_df)
        render_summary_analysis(stage_df)


@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS, max_entries=10)
def load_qualifications() -> pd.DataFrame:
    return read_qualifications()


@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS, max_entries=10)
def load_enriched_stage_data(qualifications_df: pd.DataFrame) -> pd.DataFrame:
    return enrich_stage_data(read_stages(), qualifications_df)


@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS, max_entries=50)
def load_stage_data_for_qualification(qualification_id: str, qualification_snapshot: tuple) -> pd.DataFrame:
    del qualification_snapshot
    return read_stages_for_qualification(qualification_id)


def clear_cached_data() -> None:
    load_qualifications.clear()
    load_enriched_stage_data.clear()
    load_stage_data_for_qualification.clear()


def clear_stage_caches_after_seed() -> None:
    load_enriched_stage_data.clear()
    load_stage_data_for_qualification.clear()


def render_sheet_header(page_name: str) -> None:
    st.markdown(
        f"""
        <div class="sheet-banner">
            <div class="sheet-label">Sheet Name</div>
            <div class="sheet-title">{page_name}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_dashboard(qualifications_df: pd.DataFrame, stage_df: pd.DataFrame) -> None:
    st.markdown(
        f"""
        <div class="dashboard-credit">
            <div class="credit-name">Developed by {DEVELOPER_NAME}</div>
            <div class="credit-role">{DEVELOPER_ROLE}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    filtered_stage_df = apply_dashboard_filters(stage_df)
    kpis = build_kpi_summary(filtered_stage_df, qualifications_df)
    status_pct = kpis["status_percentages"]

    metric_columns = st.columns(4)
    render_metric_card(metric_columns[0], "Total Active Qualifications", kpis["total_active_qualifications"])
    render_metric_card(metric_columns[1], "Qualifications Delayed", f'{kpis["delayed_qualification_pct"]}%')
    render_metric_card(metric_columns[2], "High-Risk Qualifications", kpis["high_risk_qualifications"])
    render_metric_card(metric_columns[3], "Leading Stages", kpis["leading_stages"])

    metric_columns = st.columns(4)
    render_metric_card(metric_columns[0], "Completed Stages", kpis["completed_stages"])
    render_metric_card(metric_columns[1], "In Progress Stages", kpis["in_progress_stages"])
    render_metric_card(metric_columns[2], "Delayed Stage %", f'{status_pct.get("Delayed", 0)}%')
    render_metric_card(metric_columns[3], "Completed Stage %", f'{status_pct.get("Completed", 0)}%')

    col1, col2 = st.columns(2)
    with col1:
        st.plotly_chart(build_average_duration_chart(filtered_stage_df), use_container_width=True)
    with col2:
        st.plotly_chart(build_status_distribution_chart(filtered_stage_df), use_container_width=True)

    st.plotly_chart(build_delayed_stages_chart(filtered_stage_df), use_container_width=True)

    detail_col1, detail_col2 = st.columns([1, 2])
    with detail_col1:
        st.subheader("Status Percentages")
        status_table = pd.DataFrame(
            {
                "Status": ["Leading", "Completed", "In Progress", "Delayed", "Not Started"],
                "Percentage": [
                    status_pct.get("Leading", 0.0),
                    status_pct.get("Completed", 0.0),
                    status_pct.get("In Progress", 0.0),
                    status_pct.get("Delayed", 0.0),
                    status_pct.get("Not Started", 0.0),
                ],
            }
        )
        st.dataframe(style_status_table(status_table), use_container_width=True, hide_index=True)

    with detail_col2:
        st.subheader("High-Risk Qualifications")
        st.dataframe(build_high_risk_table(filtered_stage_df), use_container_width=True, hide_index=True)

    st.subheader("Full Stage Summary")
    summary_df = build_stage_summary_table(filtered_stage_df)
    render_paginated_table(summary_df, "dashboard_stage_summary", page_size_default=25, styled=True)


def apply_dashboard_filters(stage_df: pd.DataFrame) -> pd.DataFrame:
    if stage_df.empty:
        return stage_df

    filter_col1, filter_col2 = st.columns(2)
    qualification_options = ["All"] + sorted(stage_df["qualification_title"].dropna().unique().tolist())
    status_options = ["All", "Leading", "Completed", "In Progress", "Delayed", "Not Started"]

    selected_qualification = filter_col1.selectbox("Filter by Qualification", qualification_options, key="dashboard_filter_qualification")
    selected_status = filter_col2.selectbox("Filter by Status", status_options, key="dashboard_filter_status")

    filtered_df = stage_df
    if selected_qualification != "All":
        filtered_df = filtered_df.loc[filtered_df["qualification_title"] == selected_qualification]
    if selected_status != "All":
        filtered_df = filtered_df.loc[filtered_df["status"] == selected_status]
    return filtered_df


def render_qualification_register(qualifications_df: pd.DataFrame) -> None:
    register_df = qualifications_df.rename(
        columns={
            "qualification_id": "Qualification ID",
            "qualification_title": "Qualification Title",
            "qualification_type": "Qualification Type",
            "size": "Size",
            "level": "Level",
            "credits": "Credits",
            "number_of_units": "Number of Units",
            "qualification_developer": "Qualification Developer",
            "project_manager": "Project Manager",
        }
    )[
        [
            "Qualification ID",
            "Qualification Title",
            "Qualification Type",
            "Size",
            "Level",
            "Credits",
            "Number of Units",
            "Qualification Developer",
            "Project Manager",
        ]
    ]

    render_paginated_table(register_df, "qualification_register", page_size_default=20, styled=False)
    st.download_button(
        "Export Qualification Register to Excel",
        data=export_dataframe_to_excel(register_df, sheet_name="Qualification Register"),
        file_name="qualification_register.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("### Add Qualification")
        record = qualification_form_fields(form_prefix="add")
        if st.button("Add Qualification", key="add_qualification_btn"):
            errors = validate_qualification_record(record)
            if errors:
                for error in errors:
                    st.error(error)
            else:
                try:
                    add_qualification(record)
                    clear_cached_data()
                    st.success("Qualification added successfully.")
                    st.rerun()
                except IntegrityError:
                    st.error("Qualification ID already exists. Please use a unique ID.")
                except sqlite3.Error as exc:
                    st.error(f"Could not save qualification: {exc}")

    with col2:
        st.markdown("### Edit or Delete Qualification")
        if qualifications_df.empty:
            st.info("Add a qualification to enable editing.")
            return

        selected_id = st.selectbox("Select Qualification", qualifications_df["qualification_id"].tolist())
        selected_row = qualifications_df.loc[qualifications_df["qualification_id"] == selected_id].iloc[0]
        updated_record = qualification_form_fields(selected_row.to_dict(), form_prefix="edit")

        action_col1, action_col2 = st.columns(2)
        if action_col1.button("Save Changes", key="save_qualification_btn"):
            errors = validate_qualification_record(updated_record)
            if errors:
                for error in errors:
                    st.error(error)
            else:
                try:
                    update_qualification(selected_id, updated_record)
                    clear_cached_data()
                    st.success("Qualification updated successfully.")
                    st.rerun()
                except IntegrityError:
                    st.error("The updated Qualification ID already exists. Please choose another.")
                except sqlite3.Error as exc:
                    st.error(f"Could not update qualification: {exc}")
        if action_col2.button("Delete Qualification", key="delete_qualification_btn"):
            try:
                delete_qualification(selected_id)
                clear_cached_data()
                st.success("Qualification deleted successfully.")
                st.rerun()
            except sqlite3.Error as exc:
                st.error(f"Could not delete qualification: {exc}")


def render_stage_entry_page(qualifications_df: pd.DataFrame, entry_type: str) -> None:
    if qualifications_df.empty:
        st.info("Add qualifications in the Qualification Register before entering stage dates.")
        return

    qualification_id = st.selectbox(
        "Select Qualification",
        qualifications_df["qualification_id"].tolist(),
        key=f"{entry_type}_qualification_selector",
    )
    qualification_row = qualifications_df.loc[qualifications_df["qualification_id"] == qualification_id].iloc[0]
    st.caption(
        f"Qualification: {safe_text(qualification_row.get('qualification_title'))} | Developer: {safe_text(qualification_row.get('qualification_developer')) or 'Not set'}"
    )

    qualification_snapshot = tuple(qualifications_df["qualification_id"].tolist())
    stage_df = load_stage_data_for_qualification(qualification_id, qualification_snapshot)
    stage_df = stage_df.set_index("stage_name").reindex(STAGES).reset_index()

    records = []
    previous_end_for_suggestion = None

    for stage_name in STAGES:
        row = stage_df.loc[stage_df["stage_name"] == stage_name].iloc[0]
        st.markdown(f"### {stage_name}")

        if entry_type == "planned":
            record, previous_end_for_suggestion = render_planned_stage_row(
                qualification_id,
                stage_name,
                row,
                previous_end_for_suggestion,
            )
        else:
            record = render_actual_stage_row(qualification_id, stage_name, row)
        records.append(record)
        st.divider()

    submit_label = "Save Planned Dates" if entry_type == "planned" else "Save Actual Progress"
    if st.button(submit_label, key=f"save_stage_page_{entry_type}_{qualification_id}"):
        validation_errors = validate_stage_records(records)
        if validation_errors:
            for error in validation_errors:
                st.error(error)
            return
        try:
            bulk_upsert_stage_dates(records)
            clear_cached_data()
            st.success("Stage updates saved successfully.")
            st.rerun()
        except sqlite3.Error as exc:
            st.error(f"Could not save stage updates: {exc}")


def render_planned_stage_row(qualification_id: str, stage_name: str, row: pd.Series, previous_end_for_suggestion):
    cols = st.columns([1.1, 1.2, 1.2, 1.2])
    duration_default = int(row.get("planned_duration_days") or 0) if pd.notna(row.get("planned_duration_days")) else 0
    saved_start = to_date_or_none(row.get("planned_start_date"))
    saved_end = to_date_or_none(row.get("planned_end_date"))

    suggested_start = saved_start or next_business_day(previous_end_for_suggestion)
    planned_start = cols[1].date_input(
        "Planned Start Date",
        value=suggested_start,
        key=f"planned_start_{qualification_id}_{stage_name}",
    )
    duration_value = cols[0].number_input(
        "Duration (Workdays)",
        min_value=0,
        value=duration_default,
        step=1,
        key=f"planned_duration_{qualification_id}_{stage_name}",
    )
    suggested_end = add_business_days(planned_start, duration_value)
    planned_end_default = saved_end or suggested_end
    planned_end = cols[2].date_input(
        "Planned End Date",
        value=planned_end_default,
        key=f"planned_end_{qualification_id}_{stage_name}",
    )
    cols[3].markdown(build_date_preview(planned_start, planned_end, suggested_end), unsafe_allow_html=True)

    record = {
        "qualification_id": qualification_id,
        "stage_name": stage_name,
        "planned_duration_days": duration_value or None,
        "planned_start_date": planned_start,
        "planned_end_date": planned_end,
        "actual_start_date": row.get("actual_start_date"),
        "actual_end_date": row.get("actual_end_date"),
    }
    return record, planned_end or suggested_end


def render_actual_stage_row(qualification_id: str, stage_name: str, row: pd.Series) -> dict:
    cols = st.columns([1.4, 1.4, 1.2])
    actual_start = cols[0].date_input(
        "Actual Start Date",
        value=to_date_or_none(row.get("actual_start_date")),
        key=f"actual_start_{qualification_id}_{stage_name}",
    )
    actual_end = cols[1].date_input(
        "Actual End Date",
        value=to_date_or_none(row.get("actual_end_date")),
        key=f"actual_end_{qualification_id}_{stage_name}",
    )
    cols[2].markdown(build_date_preview(actual_start, actual_end, None), unsafe_allow_html=True)
    return {
        "qualification_id": qualification_id,
        "stage_name": stage_name,
        "planned_duration_days": row.get("planned_duration_days"),
        "planned_start_date": row.get("planned_start_date"),
        "planned_end_date": row.get("planned_end_date"),
        "actual_start_date": actual_start,
        "actual_end_date": actual_end,
    }


def build_date_preview(start_value, end_value, suggested_end) -> str:
    preview_lines = [f"<div class='date-preview'><strong>Start:</strong> {format_display_date(start_value) or 'Not set'}</div>"]
    preview_lines.append(f"<div class='date-preview'><strong>End:</strong> {format_display_date(end_value) or 'Not set'}</div>")
    if suggested_end is not None:
        preview_lines.append(
            f"<div class='date-preview muted'><strong>Suggested End:</strong> {format_display_date(suggested_end)}</div>"
        )
    return "".join(preview_lines)


def render_stage_analysis(qualifications_df: pd.DataFrame) -> None:
    if qualifications_df.empty:
        st.info("No qualifications available yet.")
        return

    qualification_id = st.selectbox(
        "Select Qualification for Analysis",
        qualifications_df["qualification_id"].tolist(),
        key="analysis_selector",
    )
    qualification_snapshot = tuple(qualifications_df["qualification_id"].tolist())
    filtered_df = load_stage_data_for_qualification(qualification_id, qualification_snapshot)
    analysis_df = enrich_stage_data(filtered_df, qualifications_df)
    analysis_table = build_stage_summary_table(analysis_df)
    st.dataframe(style_status_table(analysis_table), use_container_width=True, hide_index=True)
    st.download_button(
        "Export Stage Analysis to Excel",
        data=export_dataframe_to_excel(analysis_table, sheet_name="Stage Analysis"),
        file_name=f"stage_analysis_{qualification_id}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def render_summary_analysis(stage_df: pd.DataFrame) -> None:
    overall_df, per_qualification_df = build_stage_duration_summary(stage_df)
    st.markdown("### Average Duration for Each Stage")
    st.dataframe(overall_df, use_container_width=True, hide_index=True)
    st.markdown("### Average Duration per Stage for Each Qualification")
    render_paginated_table(per_qualification_df, "summary_duration_table", page_size_default=20, styled=False)


def qualification_form_fields(existing_record: dict | None = None, form_prefix: str = "qualification") -> dict:
    existing_record = existing_record or {}
    return {
        "qualification_id": safe_text(st.text_input("Qualification ID", value=safe_text(existing_record.get("qualification_id")), key=f"{form_prefix}_qualification_id")).strip(),
        "qualification_title": safe_text(st.text_input("Qualification Title", value=safe_text(existing_record.get("qualification_title")), key=f"{form_prefix}_qualification_title")).strip(),
        "qualification_type": safe_text(st.text_input("Qualification Type", value=safe_text(existing_record.get("qualification_type")), key=f"{form_prefix}_qualification_type")).strip(),
        "size": safe_text(st.text_input("Size", value=safe_text(existing_record.get("size")), key=f"{form_prefix}_size")).strip(),
        "level": safe_text(st.text_input("Level", value=safe_text(existing_record.get("level")), key=f"{form_prefix}_level")).strip(),
        "credits": st.number_input("Credits", min_value=0.0, value=float(existing_record.get("credits") or 0.0), step=1.0, key=f"{form_prefix}_credits"),
        "number_of_units": st.number_input("Number of Units", min_value=0, value=int(existing_record.get("number_of_units") or 0), step=1, key=f"{form_prefix}_number_of_units"),
        "qualification_developer": safe_text(st.text_input("Qualification Developer", value=safe_text(existing_record.get("qualification_developer")), key=f"{form_prefix}_qualification_developer")).strip(),
        "project_manager": safe_text(st.text_input("Project Manager", value=safe_text(existing_record.get("project_manager")), key=f"{form_prefix}_project_manager")).strip(),
    }


def validate_qualification_record(record: dict) -> list[str]:
    errors = []
    if not record.get("qualification_id"):
        errors.append("Qualification ID is required.")
    if not record.get("qualification_title"):
        errors.append("Qualification Title is required.")
    if float(record.get("credits") or 0) < 0:
        errors.append("Credits cannot be negative.")
    if int(record.get("number_of_units") or 0) < 0:
        errors.append("Number of Units cannot be negative.")
    return errors


def validate_stage_records(records: list[dict]) -> list[str]:
    errors = []
    for record in records:
        stage_name = record["stage_name"]
        planned_duration = record.get("planned_duration_days")
        planned_start = pd.to_datetime(record.get("planned_start_date"), errors="coerce")
        planned_end = pd.to_datetime(record.get("planned_end_date"), errors="coerce")
        actual_start = pd.to_datetime(record.get("actual_start_date"), errors="coerce")
        actual_end = pd.to_datetime(record.get("actual_end_date"), errors="coerce")

        if planned_duration is not None and planned_duration < 0:
            errors.append(f"{stage_name}: duration cannot be negative.")
        if pd.notna(planned_start) and pd.notna(planned_end) and planned_end < planned_start:
            errors.append(f"{stage_name}: planned end date cannot be earlier than planned start date.")
        if pd.notna(actual_start) and pd.notna(actual_end) and actual_end < actual_start:
            errors.append(f"{stage_name}: actual end date cannot be earlier than actual start date.")
        if pd.isna(actual_start) and pd.notna(actual_end):
            errors.append(f"{stage_name}: actual end date cannot be entered without an actual start date.")
    return errors


def render_paginated_table(df: pd.DataFrame, key_prefix: str, page_size_default: int = 25, styled: bool = False) -> None:
    if df.empty:
        st.info("No records to display.")
        return

    control_col1, control_col2 = st.columns([1, 1])
    page_size = control_col1.selectbox("Rows per page", [10, 20, 25, 50, 100], index=[10, 20, 25, 50, 100].index(page_size_default), key=f"{key_prefix}_page_size")
    total_pages = max(1, math.ceil(len(df) / page_size))
    page_number = control_col2.number_input("Page", min_value=1, max_value=total_pages, value=1, step=1, key=f"{key_prefix}_page_number")

    start_idx = (page_number - 1) * page_size
    end_idx = start_idx + page_size
    page_df = df.iloc[start_idx:end_idx]

    if styled:
        st.dataframe(style_status_table(page_df), use_container_width=True, hide_index=True)
    else:
        st.dataframe(page_df, use_container_width=True, hide_index=True)

    st.caption(f"Showing {start_idx + 1}-{min(end_idx, len(df))} of {len(df)} rows")


def render_metric_card(container, label: str, value) -> None:
    container.markdown(
        f"""
        <div class="metric-card">
            <div class="metric-label">{label}</div>
            <div class="metric-value">{value}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def style_status_table(df: pd.DataFrame):
    if "Status" not in df.columns:
        return df

    def apply_row_style(row: pd.Series):
        color = STATUS_COLORS.get(row["Status"], "#ffffff")
        return [f"background-color: {color}22" if column == "Status" else "" for column in row.index]

    return df.style.apply(apply_row_style, axis=1)


def to_date_or_none(value):
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def safe_text(value) -> str:
    if value is None:
        return ""
    if pd.isna(value):
        return ""
    return str(value)


def get_app_styles() -> str:
    return """
    <style>
        .metric-card {
            background: linear-gradient(135deg, #ffffff 0%, #eef4ff 100%);
            border: 1px solid #d6e4ff;
            border-radius: 16px;
            padding: 1rem 1.2rem;
            box-shadow: 0 10px 24px rgba(15, 23, 42, 0.05);
            min-height: 110px;
            margin-bottom: 1rem;
        }
        .metric-label {
            color: #475569;
            font-size: 0.95rem;
            margin-bottom: 0.5rem;
        }
        .metric-value {
            color: #0f172a;
            font-size: 1.8rem;
            font-weight: 700;
        }
        .sheet-banner {
            background: linear-gradient(135deg, #f8fafc 0%, #e0f2fe 100%);
            border: 1px solid #cbd5e1;
            border-radius: 18px;
            padding: 0.9rem 1.1rem;
            margin: 0.5rem 0 1.2rem 0;
        }
        .sheet-label {
            color: #64748b;
            font-size: 0.85rem;
            text-transform: uppercase;
            letter-spacing: 0.08em;
        }
        .sheet-title {
            color: #0f172a;
            font-size: 1.45rem;
            font-weight: 700;
        }
        .dashboard-credit {
            background: linear-gradient(135deg, #fef3c7 0%, #fffbeb 100%);
            border: 1px solid #f5d38a;
            border-radius: 18px;
            padding: 1rem 1.2rem;
            margin-bottom: 1rem;
        }
        .credit-name {
            color: #92400e;
            font-size: 1.15rem;
            font-weight: 700;
        }
        .credit-role {
            color: #78350f;
            font-size: 0.95rem;
            margin-top: 0.2rem;
        }
        .date-preview {
            padding-top: 0.35rem;
            color: #1e293b;
            font-size: 0.95rem;
        }
        .date-preview.muted {
            color: #475569;
        }
        section[data-testid="stSidebar"] {
            background: linear-gradient(180deg, #eff6ff 0%, #dbeafe 100%);
        }
    </style>
    """


if __name__ == "__main__":
    main()
