import importlib.util
import json
from pathlib import Path

GEN = Path(__file__).resolve().parents[1] / "eval" / "generate.py"


def load():
    spec = importlib.util.spec_from_file_location("generate", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_same_seed_same_files(tmp_path):
    gen = load()
    gen.generate(tmp_path / "a", seed=3, n_files=5, hand=True)
    gen.generate(tmp_path / "b", seed=3, n_files=5, hand=True)
    for f in sorted((tmp_path / "a").iterdir()):
        if f.suffix in (".csv", ".json"):
            assert f.read_bytes() == (tmp_path / "b" / f.name).read_bytes(), f.name


def test_gold_columns_match_what_the_reader_sees(tmp_path):
    from sheetmapper.reader import read_sheet

    gen = load()
    gen.generate(tmp_path, seed=5, n_files=10, hand=True)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    for entry in manifest["files"]:
        gold = json.loads((tmp_path / entry["gold"]).read_text())
        sheet = read_sheet(tmp_path / entry["file"])
        assert [c["source"] for c in gold["columns"]] == sheet.headers, entry["file"]
        assert len(gold["records"]) == len(sheet.rows), entry["file"]
