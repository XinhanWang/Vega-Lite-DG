"""Export the scientific tables from a standalone precision.vl.json."""
from __future__ import annotations

from generation import extended_specs

import argparse
from copy import deepcopy
from pathlib import Path
import subprocess

from axis_units import normalize_percent_axes
from generation.controls import KINDS
from precision_tables import restore_table_input, table_owner
from workflow.io import read, serialize

ROOT = Path(__file__).resolve().parent
WRITE_TABLES = """
import fs from 'node:fs';
import {writeTables} from './export_tables.mjs';

writeTables(process.argv[1], JSON.parse(fs.readFileSync(0, 'utf8')));
"""


def table_export_spec(precision):
    """Apply the existing semantic rules to Precision in memory."""
    if extended_specs.family(precision):
        return extended_specs.project(precision)
    precision = restore_table_input(precision)
    meta = precision.get("usermeta", {})
    if meta.get("semantic", {}).get("kind") in KINDS:
        from compact import normalize
        return normalize(precision)
    precision = normalize_percent_axes(precision)
    tables = meta.get("table_export", {}).get("tables", ())
    if not tables:
        raise ValueError("Precision table metadata is missing. Regenerate precision.vl.json from Full.")
    if {table["id"] for table in tables} != {"bars", "lines"}:
        return precision
    projection = deepcopy(precision)
    bars = next(table for table in tables if table["id"] == "bars")
    owner = table_owner(projection, bars["path"])
    if "layer" in owner:
        # Interval endpoints and text can reuse the bar axis title. Resolve
        # headers from the bar encoding while retaining all observation columns.
        owner["layer"] = [layer for layer in owner["layer"] if layer.get("name") == "combination_bars"]
        if not owner["layer"]:
            raise ValueError("Precision combination table has no primary bar layer.")
    return projection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("precision", type=Path)
    parser.add_argument("--out", type=Path, help="Defaults to precision-tables beside the input file.")
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    source = args.precision.resolve()
    destination = (args.out or source.parent / "precision-tables").resolve()
    if destination == source.parent:
        parser.error("Choose a separate output directory for Precision tables.")
    projection = table_export_spec(read(source))
    destination.mkdir(parents=True, exist_ok=True)
    subprocess.run([args.node, "--input-type=module", "-e", WRITE_TABLES, str(destination)],
                   cwd=ROOT, input=serialize(projection), text=True, check=True)


if __name__ == "__main__":
    main()
