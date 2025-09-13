#!/usr/bin/env python3

import argparse
import csv
import sys
from pathlib import Path
import unicodedata
import re


def normalize_name_piece(s: str) -> str:
    if s is None:
        return ""
    # Lowercase, strip accents, remove non-letters
    s = s.strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z]", "", s)
    return s


def parse_edube_student_name(raw: str) -> tuple[str, str]:
    # Edube format: "First Middle Last (email)"
    if not raw:
        return ("", "")
    name_part = raw.split("(")[0].strip().strip('"')
    if not name_part:
        return ("", "")
    parts = [p for p in name_part.split() if p]
    if len(parts) == 1:
        first, last = parts[0], ""
    else:
        first, last = parts[0], parts[-1]
    return first, last


def parse_canvas_student_name(raw: str) -> tuple[str, str]:
    # Canvas format: "Last, First Middle"
    if not raw:
        return ("", "")
    name_part = raw.strip().strip('"')
    if "," in name_part:
        last, rest = name_part.split(",", 1)
        first = rest.strip().split()[0] if rest.strip() else ""
    else:
        # Fallback to first last if malformed
        parts = name_part.split()
        first = parts[0] if parts else ""
        last = parts[-1] if len(parts) > 1 else ""
    return first, last


def build_key(first: str, last: str) -> str:
    return f"{normalize_name_piece(last)},{normalize_name_piece(first)}"


EDUBE_COLS = {
    "m1_quiz": "PE1:M1 Quiz",
    "m1_test": "PE1:M1 Test",
    "m2_quiz": "PE1:M2 Quiz",
    "m2_test": "PE1:M2 Test",
    "m3_quiz": "PE1:M3 Quiz",
    "m3_test": "PE1:M3 Test",
    "m4_quiz": "PE1:M4 Quiz",
    "m4_test": "PE1:M4 Test",
}


def find_canvas_cols(header: list[str]) -> dict[str, str]:
    # Return mapping from logical key to actual header name
    desired = {
        "m1_quiz": "PE1 Module 1 Quiz",
        "m1_test": "PE1 Module 1 Test",
        "m2_quiz": "PE1 Module 2 Quiz",
        "m2_test": "PE1 Module 2 Test",
        "m3_quiz": "PE1 Module 3 Quiz",
        "m3_test": "PE1 Module 3 Test",
        "m4_quiz": "PE1 Module 4 Quiz",
        "m4_test": "PE1 Module 4 Test",
    }
    out: dict[str, str] = {}
    for key, label in desired.items():
        match = next((h for h in header if label in h), None)
        if match:
            out[key] = match
    return out


def read_edube(path: Path) -> tuple[list[dict], dict[str, list[dict]], list[str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    index: dict[str, list[dict]] = {}
    errors: list[str] = []
    for r in rows:
        raw_student = r.get("Student", "")
        first, last = parse_edube_student_name(raw_student)
        key = build_key(first, last)
        if not key.strip(","):
            errors.append(f"Could not parse Edube name: {raw_student!r}")
            continue
        index.setdefault(key, []).append(r)
    return rows, index, errors


def last_tokens(s: str) -> set[str]:
    # Split last names on spaces and hyphens, normalize pieces
    if not s:
        return set()
    parts = re.split(r"[\s\-]+", s.strip())
    return {normalize_name_piece(p) for p in parts if p}


def find_fuzzy_edube_match(
    canvas_first: str, canvas_last: str, edube_rows: list[dict]
) -> list[dict]:
    cf = normalize_name_piece(canvas_first)
    cl_tokens = last_tokens(canvas_last)
    candidates: list[dict] = []
    for r in edube_rows:
        ef, el = parse_edube_student_name(r.get("Student", ""))
        ef_n = normalize_name_piece(ef)
        el_tokens = last_tokens(el)
        if ef_n and ef_n == cf and el_tokens and (el_tokens & cl_tokens):
            candidates.append(r)
    return candidates


def write_report(report_path: Path, lines: list[str]):
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def coerce_score(v: str) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    if s == "" or s.lower() == "nan":
        return ""
    # Ensure it is a number Canvas accepts; leave as-is if already numeric
    try:
        num = float(s)
        # Keep as integer if whole number
        if num.is_integer():
            return str(int(num))
        return f"{num:.2f}"
    except ValueError:
        return ""


def main():
    parser = argparse.ArgumentParser(
        description="Populate Canvas template from Edube grades (PE1 modules 1–4)."
    )
    parser.add_argument(
        "--edube", default="edube_grades.csv", help="Path to Edube grades CSV"
    )
    parser.add_argument(
        "--canvas-template",
        default="canvas_template.csv",
        help="Path to Canvas gradebook template CSV",
    )
    parser.add_argument(
        "--out",
        default="assets/canvas_populated.csv",
        help="Output path for populated Canvas CSV",
    )
    parser.add_argument(
        "--report",
        default="assets/populate_report.txt",
        help="Output path for name match report",
    )

    args = parser.parse_args()

    edube_path = Path(args.edube)
    canvas_path = Path(args.canvas_template)
    out_path = Path(args.out)
    report_path = Path(args.report)

    if not edube_path.exists():
        print(f"Edube file not found: {edube_path}", file=sys.stderr)
        sys.exit(1)
    if not canvas_path.exists():
        print(f"Canvas template file not found: {canvas_path}", file=sys.stderr)
        sys.exit(1)

    edube_rows, edube_index, edube_errors = read_edube(edube_path)

    with canvas_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        all_rows = list(reader)

    if not all_rows:
        print("Canvas template appears empty.", file=sys.stderr)
        sys.exit(1)

    header = all_rows[0]
    canvas_col_map = find_canvas_cols(header)
    if not canvas_col_map:
        print(
            "No supported Canvas assignment columns found (Modules 1–4 quizzes/tests).",
            file=sys.stderr,
        )
        sys.exit(1)

    # Prepare DictWriter for output preserving header
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as out_f:
        writer = csv.writer(out_f)
        writer.writerow(header)

        # Keep the second line (Points Possible) unchanged if present
        start_idx = 1
        if len(all_rows) > 1 and "Points Possible" in (
            all_rows[1][0] if all_rows[1] else ""
        ):
            writer.writerow(all_rows[1])
            start_idx = 2

        # Build maps between header index and logical keys for quick writes
        header_index = {name: i for i, name in enumerate(header)}
        col_positions = {k: header_index[v] for k, v in canvas_col_map.items()}

        matched = 0
        unmatched_canvas: list[str] = []
        ambiguous_canvas: list[str] = []
        matched_edube_students: set[str] = set()

        for row in all_rows[start_idx:]:
            if not row or len(row) == 0:
                writer.writerow(row)
                continue

            # Ensure row length equals header length
            if len(row) < len(header):
                row = row + [""] * (len(header) - len(row))

            student_raw = row[0]
            first, last = parse_canvas_student_name(student_raw)
            key = build_key(first, last)
            edube_candidates = edube_index.get(key, [])
            if len(edube_candidates) == 0:
                # Try fuzzy match for multi-part last names
                fuzzy = find_fuzzy_edube_match(first, last, edube_rows)
                if len(fuzzy) == 1:
                    edube_candidates = fuzzy
                elif len(fuzzy) == 0:
                    unmatched_canvas.append(student_raw)
                    writer.writerow(row)
                    continue
                else:
                    ambiguous_canvas.append(student_raw)
                    writer.writerow(row)
                    continue
            if len(edube_candidates) > 1:
                ambiguous_canvas.append(student_raw)
                writer.writerow(row)
                continue

            edube_row = edube_candidates[0]

            # Update available columns
            for lk, edube_col in EDUBE_COLS.items():
                if lk not in col_positions:
                    continue
                pos = col_positions[lk]
                val = coerce_score(edube_row.get(edube_col, ""))
                if val != "":
                    row[pos] = val
            writer.writerow(row)
            matched += 1
            matched_edube_students.add(edube_row.get("Student", ""))

    # Collect Edube students without a Canvas match
    edube_only: list[str] = []
    for records in edube_index.values():
        for r in records:
            student = r.get("Student", "")
            if student not in matched_edube_students:
                edube_only.append(student)

    report_lines = [
        "Populate Canvas from Edube - Report",
        f"Canvas file: {canvas_path}",
        f"Edube file: {edube_path}",
        f"Output file: {out_path}",
        "",
        f"Matched Canvas rows: {matched}",
        f"Unmatched Canvas rows: {len(unmatched_canvas)}",
    ]
    if unmatched_canvas:
        report_lines.append("Unmatched Canvas students:")
        report_lines.extend(f"  - {s}" for s in unmatched_canvas)
    if ambiguous_canvas:
        report_lines.append("")
        report_lines.append(f"Ambiguous Canvas matches: {len(ambiguous_canvas)}")
        report_lines.extend(f"  - {s}" for s in ambiguous_canvas)
    report_lines.append("")
    report_lines.append(f"Edube names not in Canvas: {len(edube_only)}")
    if edube_only:
        report_lines.extend(f"  - {s}" for s in edube_only)
    if edube_errors:
        report_lines.append("")
        report_lines.append("Edube name parse errors:")
        report_lines.extend(f"  - {e}" for e in edube_errors)

    write_report(Path(args.report), report_lines)
    print(f"Wrote: {out_path}")
    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
