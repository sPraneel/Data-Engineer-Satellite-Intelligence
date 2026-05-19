# Data Engineer Assignment - Satellite Intelligence

This repository contains a small, reproducible data pipeline for cleaning parcel-level satellite and field readings, joining them with parcel metadata, and calculating crop-level NDVI movement around sowing.

The main output is `cleaned_parcel_timeseries.csv`, with one row per `parcel_id` and `date` after cleaning and metadata enrichment.

## Repository contents

| File | Purpose |
| --- | --- |
| `pipeline.py` | End-to-end cleaning, audit, join, and analysis pipeline |
| `parcel_readings.csv` | Raw daily parcel readings |
| `parcel_metadata.csv` | Raw parcel metadata |
| `cleaned_parcel_timeseries.csv` | Cleaned joined time-series output |
| `analysis_by_crop.csv` | Crop-level NDVI before/after sowing summary |
| `data_quality_audit.csv` | Machine-readable version of the audit table |
| `requirements.txt` | Python dependency list |

## How to run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python pipeline.py
```

By default, the script reads `parcel_readings.csv` and `parcel_metadata.csv` from the current directory and writes outputs back to the same directory.

Optional custom paths:

```bash
python pipeline.py \
  --readings parcel_readings.csv \
  --metadata parcel_metadata.csv \
  --output-dir .
```

## Data quality audit

| Area | Issue | Count | Prevalence | Decision | Brief justification |
| --- | --- | ---: | ---: | --- | --- |
| `parcel_readings` | Mixed date formats | 1,016 | 29.5% | Repair | All dates are parseable, so standardizing to ISO keeps the time series complete. |
| `parcel_readings` | Sensor status case, spacing, and sentinel values | 477 | 13.8% | Repair/flag | Normalize trusted states to `OK`/`ERROR`; keep missing-like values as `UNKNOWN` for monitoring. |
| `parcel_readings` | Unknown sensor status | 137 | 4.0% | Flag | Unknown health should not be silently trusted, but the weather context can still be useful. |
| `parcel_readings` | Bad sensor status | 246 | 7.1% | Flag | Retain for traceability, but exclude from NDVI analysis. |
| `parcel_readings` | NDVI outside valid range `[-1, 1]` | 104 | 3.0% | Flag/null | Out-of-range NDVI is physically invalid, so it is nulled rather than clipped into a false value. |
| `parcel_readings` | Duplicate `parcel_id`/`date` readings | 8 | 0.2% | Repair | Collapse to one row per parcel-date using mean measurements and the worst sensor status. |
| `join` | Reading rows without parcel metadata | 40 | 1.2% | Drop | Rows without crop, mill, sowing date, and area cannot support the requested crop-level analysis. |
| `parcel_metadata` | Metadata parcels without readings | 3 | 10.7% | Flag | This is a telemetry coverage issue, not a row-level cleaning failure. |
| `parcel_metadata` | Duplicate parcel metadata keys | 0 | 0.0% | Validate | No duplicate metadata keys were found, so the join can remain many-readings-to-one-parcel. |
| `parcel_metadata` | Invalid area or sowing date | 0 | 0.0% | Validate | Area and sowing dates are still validated before joining. |

## Cleaning approach

The pipeline keeps the cleaning logic intentionally simple and auditable:

| Step | Rule |
| --- | --- |
| Date parsing | Parse observed formats such as `YYYY-MM-DD`, `DD/MM/YYYY`, and `DD-Mon-YYYY`; output ISO `YYYY-MM-DD`. |
| Sensor status | Strip whitespace and normalize case into `OK`, `ERROR`, or `UNKNOWN`. |
| NDVI validation | Convert NDVI to numeric, flag values outside `[-1, 1]`, and set those NDVI values to null. |
| Duplicate parcel-date readings | Aggregate to one row using mean numeric readings and worst status priority: `ERROR > UNKNOWN > OK`. |
| Join logic | Keep readings only when metadata exists, because crop and sowing date are required for the requested analysis. |
| Output flags | Preserve `ndvi_out_of_range_flag`, `sensor_status_unknown_flag`, and `duplicate_reading_count` for review and monitoring. |

This gives a clean analytical dataset without hiding operational issues that would matter in production.

## Analysis output

For each crop type, I calculated mean NDVI in the 30 days before sowing and the 30 days after sowing. The windows are days `-30` to `-1` and days `1` to `30`, so the sowing date itself is not double-counted. Rows were included only when `sensor_status == OK` and NDVI was valid.

| crop_type | mean_ndvi_before | mean_ndvi_after | n_parcels |
| --- | ---: | ---: | ---: |
| soybean | 0.171 | 0.313 | 4 |
| sugarcane | 0.177 | 0.336 | 19 |
| wheat | 0.176 | 0.310 | 2 |

All three crops show a clear NDVI lift after sowing, which is directionally sensible as vegetation cover increases after crop establishment. Sugarcane has the strongest sample base, so I would trust its trend more than the soybean or wheat comparison. Wheat has only two contributing parcels, so its result is useful as a smoke check but not enough for a business-level crop recommendation.

## Production-readiness reflection

If this pipeline ran daily and the data became 100x larger, I would change three things:

| Change | Why it matters |
| --- | --- |
| Move from local CSV processing to partitioned storage such as Parquet by `date` and `mill_id` | Daily incremental loads should not reprocess the full historical dataset. |
| Add formal data quality checks with thresholds | Counts for bad statuses, invalid NDVI, unmatched parcels, and duplicate keys should fail or warn before reports are trusted. |
| Maintain a slowly changing parcel metadata table | Crop type, area, mill assignment, and sowing date can change, and historical joins need the correct version. |

I would monitor:

| Monitor | Reason |
| --- | --- |
| Daily row counts by parcel and mill | Detect missing feeds or sudden duplicates. |
| Percentage of `ERROR` and `UNKNOWN` sensor statuses | Catch sensor degradation before it pollutes agronomy analysis. |
| NDVI out-of-range rate | Detect upstream satellite processing or scaling issues. |
| Metadata join coverage | Ensure new parcels are onboarded before readings arrive. |
| Freshness by data source | Make sure weather, sensor, and metadata feeds are current. |

The most likely silent break is metadata drift: readings can continue arriving for valid-looking parcel IDs while crop type or sowing date is stale or missing. That would produce clean-looking output but wrong crop-window analysis, so join coverage and metadata freshness deserve production alerts.

## Business decision notes

I treated sensor health as a trust boundary. Bad or unknown sensors are kept in the cleaned dataset for operational visibility, but only `OK` readings are used for NDVI insight generation.

I did not clip invalid NDVI values because clipping would turn a data error into a believable agronomic signal. Nulling the value and preserving a flag gives analysts a cleaner metric while still leaving a trail for debugging.

I dropped reading rows without metadata because the requested business question depends on `crop_type` and `sowing_date`. In production, I would route those rows to a quarantine table and alert the metadata owner.

## AI usage

I used Codex as a coding assistant to inspect the PDF brief, profile the CSVs, draft the pipeline, and structure the README. The cleaning decisions and final outputs are based on the generated audit counts from the provided data.

## Submission reminder

The assignment requires both a public GitHub repository and a 5-10 minute Loom walkthrough. The Loom should show the code, explain the main cleaning decisions, and verbally cover the production-readiness reflection.
