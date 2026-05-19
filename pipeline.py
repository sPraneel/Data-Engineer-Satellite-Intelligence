"""Clean parcel satellite intelligence data and produce crop-level NDVI analysis."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import pandas as pd


DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d-%B-%Y")
UNKNOWN_STATUS_VALUES = {"", "NA", "NAN", "NULL", "NONE"}
STATUS_PRIORITY = {"OK": 0, "UNKNOWN": 1, "ERROR": 2}


def parse_date(value: object) -> pd.Timestamp:
    """Parse the date formats observed in the starter data."""
    text = "" if pd.isna(value) else str(value).strip()
    if not text:
        return pd.NaT

    for fmt in DATE_FORMATS:
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return pd.NaT


def normalize_sensor_status(value: object) -> str:
    text = "" if pd.isna(value) else str(value).strip().upper()
    if text == "OK":
        return "OK"
    if text == "ERROR":
        return "ERROR"
    if text in UNKNOWN_STATUS_VALUES:
        return "UNKNOWN"
    return "UNKNOWN"


def worst_status(values: pd.Series) -> str:
    return max(values, key=lambda item: STATUS_PRIORITY.get(item, 1))


def format_percent(count: int, denominator: int) -> str:
    if denominator == 0:
        return "0.0%"
    return f"{count / denominator:.1%}"


def audit_raw_data(readings: pd.DataFrame, metadata: pd.DataFrame) -> pd.DataFrame:
    readings = readings.copy()
    metadata = metadata.copy()

    readings["parcel_id_clean"] = readings["parcel_id"].astype(str).str.strip()
    readings["date_parsed"] = readings["date"].map(parse_date)
    readings["sensor_status_clean"] = readings["sensor_status"].map(normalize_sensor_status)
    readings["ndvi_numeric"] = pd.to_numeric(readings["ndvi_value"], errors="coerce")
    readings["temperature_numeric"] = pd.to_numeric(readings["temperature_c"], errors="coerce")
    readings["rainfall_numeric"] = pd.to_numeric(readings["rainfall_mm"], errors="coerce")

    metadata["parcel_id_clean"] = metadata["parcel_id"].astype(str).str.strip()
    metadata["sowing_date_parsed"] = metadata["sowing_date"].map(parse_date)
    metadata["area_numeric"] = pd.to_numeric(metadata["area_hectares"], errors="coerce")

    reading_count = len(readings)
    metadata_count = len(metadata)
    metadata_ids = set(metadata["parcel_id_clean"])
    reading_ids = set(readings["parcel_id_clean"])

    status_raw_text = readings["sensor_status"].fillna("").astype(str)
    status_unknown = readings["sensor_status_clean"].eq("UNKNOWN")
    ndvi_out_of_range = readings["ndvi_numeric"].lt(-1) | readings["ndvi_numeric"].gt(1)
    non_iso_dates = ~readings["date"].astype(str).str.match(r"^\d{4}-\d{2}-\d{2}$")

    duplicate_rows = readings.duplicated(["parcel_id_clean", "date_parsed"]).sum()
    rows_without_metadata = ~readings["parcel_id_clean"].isin(metadata_ids)
    parcels_without_readings = ~metadata["parcel_id_clean"].isin(reading_ids)

    rows = [
        {
            "area": "parcel_readings",
            "issue": "Mixed date formats",
            "count": int(non_iso_dates.sum()),
            "prevalence": format_percent(int(non_iso_dates.sum()), reading_count),
            "decision": "repair",
            "justification": "All dates are parseable, so standardizing to ISO keeps the time series complete.",
        },
        {
            "area": "parcel_readings",
            "issue": "Sensor status case, spacing, and sentinel values",
            "count": int((status_raw_text != readings["sensor_status_clean"]).sum()),
            "prevalence": format_percent(int((status_raw_text != readings["sensor_status_clean"]).sum()), reading_count),
            "decision": "repair/flag",
            "justification": "Normalize trusted states to OK/ERROR and keep missing-like values as UNKNOWN for monitoring.",
        },
        {
            "area": "parcel_readings",
            "issue": "Unknown sensor status",
            "count": int(status_unknown.sum()),
            "prevalence": format_percent(int(status_unknown.sum()), reading_count),
            "decision": "flag",
            "justification": "Unknown health should not be silently trusted, but the weather context can still be useful.",
        },
        {
            "area": "parcel_readings",
            "issue": "Bad sensor status",
            "count": int(readings["sensor_status_clean"].eq("ERROR").sum()),
            "prevalence": format_percent(int(readings["sensor_status_clean"].eq("ERROR").sum()), reading_count),
            "decision": "flag",
            "justification": "Error rows are retained for traceability but excluded from NDVI analysis.",
        },
        {
            "area": "parcel_readings",
            "issue": "NDVI outside valid range [-1, 1]",
            "count": int(ndvi_out_of_range.sum()),
            "prevalence": format_percent(int(ndvi_out_of_range.sum()), reading_count),
            "decision": "flag/null",
            "justification": "Out-of-range NDVI is physically invalid, so it is nulled rather than clipped into a false value.",
        },
        {
            "area": "parcel_readings",
            "issue": "Duplicate parcel_id/date readings",
            "count": int(duplicate_rows),
            "prevalence": format_percent(int(duplicate_rows), reading_count),
            "decision": "repair",
            "justification": "Collapse to one row per parcel-date using mean measurements and the worst sensor status.",
        },
        {
            "area": "join",
            "issue": "Reading rows without parcel metadata",
            "count": int(rows_without_metadata.sum()),
            "prevalence": format_percent(int(rows_without_metadata.sum()), reading_count),
            "decision": "drop",
            "justification": "Rows without crop, mill, sowing date, and area cannot support the requested crop-level analysis.",
        },
        {
            "area": "parcel_metadata",
            "issue": "Metadata parcels without readings",
            "count": int(parcels_without_readings.sum()),
            "prevalence": format_percent(int(parcels_without_readings.sum()), metadata_count),
            "decision": "flag",
            "justification": "Keep visible in the audit because missing telemetry is an operational coverage issue.",
        },
        {
            "area": "parcel_metadata",
            "issue": "Duplicate parcel metadata keys",
            "count": int(metadata.duplicated(["parcel_id_clean"]).sum()),
            "prevalence": format_percent(int(metadata.duplicated(["parcel_id_clean"]).sum()), metadata_count),
            "decision": "validate",
            "justification": "No duplicate metadata keys were found, so the join can remain many-readings-to-one-parcel.",
        },
        {
            "area": "parcel_metadata",
            "issue": "Invalid area or sowing date",
            "count": int(metadata["area_numeric"].isna().sum() + metadata["area_numeric"].le(0).sum() + metadata["sowing_date_parsed"].isna().sum()),
            "prevalence": format_percent(int(metadata["area_numeric"].isna().sum() + metadata["area_numeric"].le(0).sum() + metadata["sowing_date_parsed"].isna().sum()), metadata_count),
            "decision": "validate",
            "justification": "No invalid area or sowing dates were found; these fields are still checked before joining.",
        },
    ]
    return pd.DataFrame(rows)


def clean_readings(readings: pd.DataFrame, metadata: pd.DataFrame) -> pd.DataFrame:
    readings = readings.copy()
    metadata = metadata.copy()

    readings["parcel_id"] = readings["parcel_id"].astype(str).str.strip()
    readings["date"] = readings["date"].map(parse_date)
    readings["sensor_status_raw"] = readings["sensor_status"]
    readings["sensor_status"] = readings["sensor_status_raw"].map(normalize_sensor_status)
    readings["ndvi_value"] = pd.to_numeric(readings["ndvi_value"], errors="coerce")
    readings["temperature_c"] = pd.to_numeric(readings["temperature_c"], errors="coerce")
    readings["rainfall_mm"] = pd.to_numeric(readings["rainfall_mm"], errors="coerce")
    readings["ndvi_out_of_range_flag"] = readings["ndvi_value"].lt(-1) | readings["ndvi_value"].gt(1)
    readings["sensor_status_unknown_flag"] = readings["sensor_status"].eq("UNKNOWN")
    readings["ndvi_value"] = readings["ndvi_value"].mask(readings["ndvi_out_of_range_flag"])

    metadata["parcel_id"] = metadata["parcel_id"].astype(str).str.strip()
    metadata_ids = set(metadata["parcel_id"])

    readings = readings.loc[readings["date"].notna()]
    readings = readings.loc[readings["parcel_id"].isin(metadata_ids)]

    aggregated = (
        readings.groupby(["parcel_id", "date"], as_index=False)
        .agg(
            ndvi_value=("ndvi_value", "mean"),
            temperature_c=("temperature_c", "mean"),
            rainfall_mm=("rainfall_mm", "mean"),
            sensor_status=("sensor_status", worst_status),
            ndvi_out_of_range_flag=("ndvi_out_of_range_flag", "max"),
            sensor_status_unknown_flag=("sensor_status_unknown_flag", "max"),
            duplicate_reading_count=("parcel_id", "size"),
        )
    )

    metadata["sowing_date"] = metadata["sowing_date"].map(parse_date)
    metadata["area_hectares"] = pd.to_numeric(metadata["area_hectares"], errors="coerce")

    joined = aggregated.merge(
        metadata[["parcel_id", "mill_id", "crop_type", "sowing_date", "area_hectares"]],
        on="parcel_id",
        how="left",
        validate="many_to_one",
    )

    joined = joined[
        [
            "parcel_id",
            "date",
            "mill_id",
            "crop_type",
            "sowing_date",
            "area_hectares",
            "ndvi_value",
            "temperature_c",
            "rainfall_mm",
            "sensor_status",
            "ndvi_out_of_range_flag",
            "sensor_status_unknown_flag",
            "duplicate_reading_count",
        ]
    ].sort_values(["parcel_id", "date"])

    joined["date"] = joined["date"].dt.strftime("%Y-%m-%d")
    joined["sowing_date"] = joined["sowing_date"].dt.strftime("%Y-%m-%d")
    return joined.reset_index(drop=True)


def analyze_by_crop(cleaned: pd.DataFrame) -> pd.DataFrame:
    analysis = cleaned.copy()
    analysis["date"] = pd.to_datetime(analysis["date"])
    analysis["sowing_date"] = pd.to_datetime(analysis["sowing_date"])
    analysis["days_from_sowing"] = (analysis["date"] - analysis["sowing_date"]).dt.days
    analysis = analysis.loc[analysis["sensor_status"].eq("OK") & analysis["ndvi_value"].notna()]

    rows = []
    for crop_type, crop_rows in analysis.groupby("crop_type", sort=True):
        before_window = crop_rows["days_from_sowing"].between(-30, -1)
        after_window = crop_rows["days_from_sowing"].between(1, 30)
        before = crop_rows.loc[before_window, "ndvi_value"]
        after = crop_rows.loc[after_window, "ndvi_value"]
        contributing = crop_rows.loc[before_window | after_window, "parcel_id"].nunique()
        rows.append(
            {
                "crop_type": crop_type,
                "mean_ndvi_before": round(float(before.mean()), 3) if not before.empty else pd.NA,
                "mean_ndvi_after": round(float(after.mean()), 3) if not after.empty else pd.NA,
                "n_parcels": int(contributing),
            }
        )
    return pd.DataFrame(rows)


def run_pipeline(readings_path: Path, metadata_path: Path, output_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    output_dir.mkdir(parents=True, exist_ok=True)

    readings = pd.read_csv(readings_path, dtype=str, keep_default_na=False)
    metadata = pd.read_csv(metadata_path, dtype=str, keep_default_na=False)

    audit = audit_raw_data(readings, metadata)
    cleaned = clean_readings(readings, metadata)
    analysis = analyze_by_crop(cleaned)

    audit.to_csv(output_dir / "data_quality_audit.csv", index=False)
    cleaned.to_csv(output_dir / "cleaned_parcel_timeseries.csv", index=False)
    analysis.to_csv(output_dir / "analysis_by_crop.csv", index=False, float_format="%.3f")
    return audit, cleaned, analysis


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean satellite parcel data and calculate crop-level NDVI windows.")
    parser.add_argument("--readings", default="parcel_readings.csv", type=Path)
    parser.add_argument("--metadata", default="parcel_metadata.csv", type=Path)
    parser.add_argument("--output-dir", default=".", type=Path)
    args = parser.parse_args()

    audit, cleaned, analysis = run_pipeline(args.readings, args.metadata, args.output_dir)

    print(f"Wrote {len(cleaned):,} cleaned parcel-date rows.")
    print("\nAnalysis by crop:")
    print(analysis.to_string(index=False))
    print("\nTop audit findings:")
    print(audit.loc[audit["count"].gt(0), ["area", "issue", "count", "prevalence", "decision"]].to_string(index=False))


if __name__ == "__main__":
    main()
