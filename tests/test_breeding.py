import csv
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/genomic-breeding/scripts"))
import breeding
from heritability_gate import trait_decision


def test_fold_isolation_and_seed():
    families = ["A", "B", "A", "B", "C", "D", "C"]
    a = breeding.folds_for(families, 3, 123)
    assert np.array_equal(a, breeding.folds_for(families, 3, 123))
    assert len(set(zip(families, a))) == len(set(families))
    with pytest.raises(ValueError):
        breeding.folds_for(families, 5, 42)


def test_kernel_does_not_learn_from_validation():
    x = np.array([[0., 1, 0], [1, 1, 0], [2, 0, 0], [2, np.nan, 1]])
    train, test = np.arange(3), np.array([3])
    def blocks():
        yield x
    k, cross, used = breeding.kernel(blocks, train, test, False)
    x[3] = [0, 2, 2]
    new, other, _ = breeding.kernel(blocks, train, test, False)
    assert used == 2 and np.allclose(k, new) and not np.allclose(cross, other)


def test_bed_decoding(tmp_path):
    from argparse import Namespace
    prefix = tmp_path / "markers"
    prefix.with_suffix(".fam").write_text("".join(f"A s{i} 0 0 0 -9\n" for i in range(4)))
    prefix.with_suffix(".bim").write_text("1 disabled 0 -9 G T\n1 a 0 2 G T\n")
    prefix.with_suffix(".bed").write_bytes(bytes([108, 27, 1, 255, 228]))
    _, _, blocks = breeding.load_markers(Namespace(bfile=prefix, binary=False))
    np.testing.assert_equal(next(blocks()).ravel(), [2., np.nan, 1., 0.])


def test_predictions_joined_by_id_and_missing_labels_held_out(tmp_path):
    markers, pheno = tmp_path / "geno.tsv", tmp_path / "pheno.tsv"
    rng = np.random.default_rng(17)
    x = rng.integers(0, 3, size=(31, 80))
    with markers.open("w") as stream:
        print("FID", "IID", *range(80), sep="\t", file=stream)
        for i, row in enumerate(x):
            print("F", i, *row, sep="\t", file=stream)
    pheno.write_text("FID\tIID\ty\tfamily\n" + "".join(
        f"F\t{i}\t{i/10}\t{i//3}\n" for i in reversed(range(30))))
    subprocess.run([sys.executable, breeding.__file__, "--markers", markers, "--pheno", pheno, "--trait", "y",
                    "--group", "family", "--out-dir", tmp_path], check=True)
    summary = json.loads((tmp_path / "breeding.json").read_text())
    assert summary["new"] == 1 and summary["full_training_reml"]["n"] == 30
    with (tmp_path / "predictions.tsv").open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    assert rows[-1]["fold"] == "new" and rows[12]["observed"] == "1.2"
    assert all(rows[i]["fold"] == rows[i//3*3]["fold"] for i in range(30))


def test_heritability_uncertainty_is_not_automatic_exclusion():
    assert trait_decision(.04, .22, .10) == "uncertain"
    assert trait_decision(.04, .08, .10) == "skip"
    assert trait_decision(.20, .32, .10) == "continue"
