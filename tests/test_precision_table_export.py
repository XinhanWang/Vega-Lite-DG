"""Precision exports the same scientific tables as the Compact workflow."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from adapter import build_pair
from drawing_precision import precision_spec
from generation.core import sample_config
from test_adapter import fixture
from workflow.io import dump

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Requires Node for CSV and Markdown export")
class PrecisionTableExportTests(unittest.TestCase):
    def test_export_from_saved_precision_without_a_companion_file(self):
        line = fixture("line_n")
        line.update(x_mode="categorical", x_labels=["Jan", "Jan", "Mar"])
        cases = [
            ("grouped-bars", "barv_n", fixture("barv_n")),
            ("ordered-line", "line_n", line),
            ("scatter", "scatter_n", fixture("scatter_n")),
            ("percent-pie", "pie", sample_config("pie", 53, {"value_mode": "percent", "donut": True})),
            ("box-with-outliers", "boxplot", sample_config("boxplot", 53, {"outlier_mode": "injected"})),
            ("box-without-outliers", "boxplot", sample_config("boxplot", 53, {"outlier_mode": "none"})),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, kind, cfg in cases:
                with self.subTest(name=name):
                    full, compact, _ = build_pair(kind, cfg)
                    reference, actual = root / f"{name}-compact", root / name
                    dump(reference / "compact.vl.json", compact)
                    source = actual / "precision.vl.json"
                    precision = precision_spec(full)
                    dump(source, precision)
                    original = source.read_bytes()
                    subprocess.run(["node", "export_tables.mjs"], cwd=ROOT, input=json.dumps([str(reference)]),
                                   text=True, check=True, capture_output=True)
                    subprocess.run([sys.executable, "export_precision_tables.py", str(source)],
                                   cwd=ROOT, check=True, capture_output=True)
                    self.assertEqual(source.read_bytes(), original)
                    exported = actual / "precision-tables"
                    expected = {file.name: file.read_bytes() for file in reference.iterdir() if file.suffix != ".json"}
                    self.assertTrue(expected)
                    self.assertEqual({file.name: file.read_bytes() for file in exported.iterdir()}, expected)
                    if name == "box-without-outliers":
                        self.assertEqual([table["id"] for table in precision["usermeta"]["table_export"]["tables"]],
                                         ["box_plot_summaries"])
