#!/usr/bin/env python3

"""
create_master_report.py

Create the top-level influenza master report by combining:

1. nf-fluab summary_report.csv
2. Read-level QC report (reads.qcreport.csv)

Join keys:
    Read QC: sample, platform
    Summary uniqueness: sample, platform, seg_subtype

A sample can have multiple segment-subtype results (coinfection).
The read QC record is repeated for each matching seg_subtype result.

seg_subtype can be "unassigned" for segments whose subtype could not
be determined. In coinfection samples that group is kept as its own
row (seg_subtype = "unassigned"), distinct from the subtype rows.

Run-level columns
-----------------

nf_fluab_ver and flu_db_ver are run-level summary columns. For a
read-QC-only row (no consensus results, no matching summary row),
they are filled from the run-level value found in any summary row,
instead of being empty.

Pipeline versions:
    nf_qcflow_ver
    flu_analyzer_ver

Join behavior:
- Matching sample/platform: combine the two reports.
- Read QC without consensus results: retain the read QC record
      and fill influenza analysis columns with empty (run-level
      columns nf_fluab_ver, flu_db_ver are filled with the run-level
      value).
- Summary without a read QC record: retain the summary record
      and fill read QC columns with empty.

Recovered and missing segments
-------------------------------

recovered_segments and missing_segments are carried through from
the nf-fluab summary report.

recovered_segments lists the segment numbers that have a non-missing
consensus ID for that sample/platform/seg_subtype combination,
semicolon-separated (e.g. "1;2;3;4;5;6;7;8").

missing_segments lists the segment numbers without a consensus ID,
semicolon-separated (e.g. "2;3;5"), or empty when all eight segments
are recovered.

For read QC records with no matching summary row (no consensus
results), both recovered_segments and missing_segments are written
as empty, consistent with the other influenza analysis columns.

HA_NA_type
----------

HA_NA_type is carried through from the nf-fluab summary report. It is
derived from the HA (seg4) and NA (seg6) typing results as written in
the consensus FASTA header (type= fields), and is empty when neither
HA nor NA typing is available.

Delimiters
----------

Input files may be comma- or tab-separated. The delimiter is detected
per file from the header line (tab if a tab is present, else comma).
The output file is comma-separated.
"""

import argparse
import csv
from collections import defaultdict
from pathlib import Path


MISSING_VALUE = ""
MISSING_TOKENS = {"", "NA", "N/A", "NONE", "NULL", "NAN"}

JOIN_COLUMNS = [
    "sample",
    "platform",
]

UNIQUE_COLUMNS = [
    "sample",
    "platform",
    "seg_subtype",
]

VERSION_COLUMNS = [
    "nf_qcflow_ver",
    "flu_analyzer_ver",
]

# Run-level summary columns: filled from any summary row for
# read-QC-only rows (no consensus results).
RUN_LEVEL_COLUMNS = [
    "nf_fluab_ver",
    "flu_db_ver",
]


def is_missing(value):
    """Return True when a value is empty or represents a missing placeholder."""

    if value is None:
        return True

    return str(value).strip().upper() in MISSING_TOKENS


def normalize_missing(value, default=MISSING_VALUE):
    """Normalize missing placeholders to MISSING_VALUE (empty)."""

    if is_missing(value):
        return default

    return str(value).strip()


def detect_delimiter(path):
    """Return '\t' if the first line contains a tab, else ','."""

    with open(path, "r", newline="", encoding="utf-8-sig") as in_f:
        first_line = in_f.readline()
    return "\t" if "\t" in first_line else ","


def read_csv(path):
    """Read a CSV/TSV file and return its rows and column names.

    The delimiter is auto-detected from the header line:
    tab if a tab is present, else comma.
    """

    delimiter = detect_delimiter(path)

    with open(path, "r", newline="", encoding="utf-8-sig") as in_f:
        reader = csv.DictReader(in_f, delimiter=delimiter)

        fieldnames = reader.fieldnames or []

        if not fieldnames:
            raise ValueError(
                f"Input file has no header: {path}"
            )

        rows = list(reader)

    return rows, fieldnames


def validate_columns(path, fieldnames, required_columns):
    """Check that required columns are present."""

    missing = [
        column
        for column in required_columns
        if column not in fieldnames
    ]

    if missing:
        raise ValueError(
            f"Missing required columns in {path}: "
            f"{', '.join(missing)}"
        )


def get_join_key(row, path, row_number):
    """Return the sample/platform join key."""

    sample = (row.get("sample") or "").strip()
    platform = (row.get("platform") or "").strip()

    if is_missing(sample) or is_missing(platform):
        raise ValueError(
            f"Missing sample or platform in {path}, "
            f"row {row_number}"
        )

    return sample, platform


def read_read_qc_report(path):
    """
    Read read QC records and index them by sample/platform.

    Each sample/platform combination must have exactly one read QC
    record.
    """

    rows, fieldnames = read_csv(path)

    validate_columns(
        path,
        fieldnames,
        JOIN_COLUMNS,
    )

    records = {}

    for row_number, row in enumerate(rows, start=2):
        key = get_join_key(
            row,
            path,
            row_number,
        )

        if key in records:
            raise ValueError(
                "Multiple read QC records found for the same "
                "sample/platform combination:\n"
                f"  sample: {key[0]}\n"
                f"  platform: {key[1]}\n"
                f"  file: {path}"
            )

        records[key] = row

    return records, fieldnames


def read_summary_report(path):
    """
    Read nf-fluab summary records and group them by sample/platform.

    Each sample/platform/seg_subtype combination must be unique.
    Multiple seg_subtype results for the same sample/platform are allowed,
    including seg_subtype = "unassigned" (the coinfection unassigned
    subtype group).

    Also returns run-level defaults for the RUN_LEVEL_COLUMNS (e.g.
    nf_fluab_ver, flu_db_ver), taken from the first summary row that
    has a non-missing value. These are used to fill read-QC-only rows.
    """

    rows, fieldnames = read_csv(path)

    validate_columns(
        path,
        fieldnames,
        UNIQUE_COLUMNS,
    )

    records = defaultdict(list)
    seen = set()

    run_defaults = {}

    for row in rows:
        for column in RUN_LEVEL_COLUMNS:
            if column not in run_defaults and not is_missing(row.get(column)):
                run_defaults[column] = normalize_missing(row.get(column))

    for row_number, row in enumerate(rows, start=2):
        sample, platform = get_join_key(
            row,
            path,
            row_number,
        )

        seg_subtype = normalize_missing(row.get("seg_subtype"))

        unique_key = (
            sample,
            platform,
            seg_subtype,
        )

        if unique_key in seen:
            raise ValueError(
                "Duplicate sample/platform/seg_subtype combination:\n"
                f"  sample: {sample}\n"
                f"  platform: {platform}\n"
                f"  seg_subtype: {seg_subtype}\n"
                f"  file: {path}\n"
                f"  row: {row_number}"
            )

        seen.add(unique_key)

        records[(sample, platform)].append(row)

    return records, fieldnames, run_defaults


def build_master_report(
    summary_records,
    summary_columns,
    read_qc_records,
    read_qc_columns,
    nf_qcflow_ver,
    flu_analyzer_ver,
    run_defaults=None,
):
    """
    Combine summary and read QC records using a full outer join.

    The output contains one row per unique
    sample/platform/seg_subtype combination.

    A read QC record without a matching summary record produces
    one row with seg_subtype and influenza analysis fields set to
    empty; run-level summary columns (RUN_LEVEL_COLUMNS) are filled
    from run_defaults.
    """

    excluded = set(JOIN_COLUMNS) | set(VERSION_COLUMNS)

    run_defaults = run_defaults or {}

    output_columns = (
        JOIN_COLUMNS
        + [
            column
            for column in read_qc_columns
            if column not in excluded
        ]
        + [
            column
            for column in summary_columns
            if column not in excluded
        ]
        + VERSION_COLUMNS
    )

    rows = []

    all_keys = list(read_qc_records)

    # Append summary-only sample/platform combinations.
    all_keys.extend(
        key
        for key in summary_records
        if key not in read_qc_records
    )

    qc_ver = normalize_missing(nf_qcflow_ver)
    flu_ver = normalize_missing(flu_analyzer_ver)

    for key in all_keys:
        sample, platform = key

        read_qc_record = read_qc_records.get(
            key,
            {},
        )

        summary_matches = summary_records.get(
            key,
            [],
        )

        # Retain read QC records without consensus results.
        if not summary_matches:
            summary_matches = [dict(run_defaults)]

        for summary_record in summary_matches:
            row = {
                "sample": sample,
                "platform": platform,
            }

            # Add read QC fields.
            for column in read_qc_columns:
                if column in excluded:
                    continue

                row[column] = normalize_missing(
                    read_qc_record.get(column)
                )

            # Add nf-fluab summary fields.
            for column in summary_columns:
                if column in excluded:
                    continue

                row[column] = normalize_missing(
                    summary_record.get(column)
                )

            # Add pipeline versions.
            row["nf_qcflow_ver"] = qc_ver
            row["flu_analyzer_ver"] = flu_ver

            rows.append(row)

    return rows, output_columns


def write_master_report(rows, columns, output):
    """Write the master report as a CSV file."""

    out_path = Path(output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with out_path.open("w", newline="", encoding="utf-8") as out_f:
        writer = csv.DictWriter(
            out_f,
            fieldnames=columns,
            lineterminator="\n",
            extrasaction="ignore",
        )

        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Create a master influenza report by combining "
            "the nf-fluab summary report and read QC report."
        )
    )

    parser.add_argument(
        "--summary-report",
        required=True,
        help="nf-fluab summary_report.csv.",
    )

    parser.add_argument(
        "--read-qc-report",
        required=True,
        help="Read QC report CSV.",
    )

    parser.add_argument(
        "--nf-qcflow-ver",
        required=True,
        help="nf-qcflow pipeline version.",
    )

    parser.add_argument(
        "--flu-analyzer-ver",
        required=True,
        help="flu-analyzer version.",
    )

    parser.add_argument(
        "-o",
        "--output",
        required=True,
        help="Output master report CSV.",
    )

    args = parser.parse_args()

    summary_records, summary_columns, summary_run_defaults = read_summary_report(
        args.summary_report
    )

    read_qc_records, read_qc_columns = read_read_qc_report(
        args.read_qc_report
    )

    rows, output_columns = build_master_report(
        summary_records=summary_records,
        summary_columns=summary_columns,
        read_qc_records=read_qc_records,
        read_qc_columns=read_qc_columns,
        nf_qcflow_ver=args.nf_qcflow_ver,
        flu_analyzer_ver=args.flu_analyzer_ver,
        run_defaults=summary_run_defaults,
    )

    write_master_report(
        rows=rows,
        columns=output_columns,
        output=args.output,
    )

    print(
        f"Created master report: {args.output}",
        flush=True,
    )

    print(
        f"  Read QC sample/platform combinations: "
        f"{len(read_qc_records)}",
        flush=True,
    )

    print(
        f"  Summary sample/platform combinations: "
        f"{len(summary_records)}",
        flush=True,
    )

    print(
        f"  Master report rows: {len(rows)}",
        flush=True,
    )

    print(
        f"  nf-qcflow version: {args.nf_qcflow_ver}",
        flush=True,
    )

    print(
        f"  flu-analyzer version: {args.flu_analyzer_ver}",
        flush=True,
    )


if __name__ == "__main__":
    main()
