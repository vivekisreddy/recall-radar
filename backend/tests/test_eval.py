"""The golden set and the scorer. The golden labels are themselves tested: every labeled
identifier must survive the grounding guard, or the label is a typo."""

import pytest

from recall_radar.evals import extraction as ev
from recall_radar.extract.grounding import ground
from recall_radar.extract.llm import Usage
from recall_radar.extract.run import RegexExtractor
from recall_radar.extract.schema import ExtractedProduct, Extraction, LotCode
from recall_radar.extract.text import source_text
from recall_radar.models import RecallSource

GOLDEN = ev.load_golden()


def as_extraction(row: dict) -> Extraction:
    return Extraction(
        products=[
            ExtractedProduct(
                product_name="gold",
                model_numbers=row["models"],
                upcs=row["upcs"],
                lot_codes=[LotCode(lot=lot) for lot in row["lots"]],
            )
        ]
    )


def test_golden_set_shape():
    assert len(GOLDEN) >= 39
    assert {r["source"] for r in GOLDEN} == {"cpsc", "fda"}
    assert len({r["id"] for r in GOLDEN}) == len(GOLDEN)


@pytest.mark.parametrize("row", GOLDEN, ids=lambda r: r["id"])
def test_every_golden_label_is_in_its_notice(row):
    text = source_text(RecallSource(row["source"]), row["raw"])
    _, dropped = ground(as_extraction(row), text)
    assert dropped.total == 0, f"labels not found in the notice text: {dropped}"


class Oracle:
    """Returns the golden answer: the scorer must give it a perfect score."""

    name = "oracle"

    def __init__(self):
        self.by_text = {source_text(RecallSource(r["source"]), r["raw"]): r for r in GOLDEN}

    def extract(self, text):
        return as_extraction(self.by_text[text]), Usage()


def test_oracle_scores_perfectly():
    report = ev.run(Oracle())
    total = report.totals()["all"]
    assert (total.fp, total.fn) == (0, 0)
    assert report.exact_match_rate == 1.0


def test_score_counts_after_normalization():
    counts, missed, extra = ev.score(
        {"models": ["mmt 8062", "X9"], "upcs": ["0 75465 11111 0"], "lots": []},
        {"models": ["MMT-8062", "MMT-8072"], "upcs": ["075465111110"], "lots": ["L1"]},
    )
    assert (counts["models"].tp, counts["models"].fp, counts["models"].fn) == (1, 1, 1)
    assert counts["upcs"].f1 == 1.0
    assert missed["lots"] == ["L1"] and extra["models"] == ["X9"]


def test_empty_sets_score_as_perfect_not_zero():
    c = ev.Counts()
    assert (c.precision, c.recall) == (1.0, 1.0)


def test_errors_count_as_misses():
    class Broken:
        name = "broken"

        def extract(self, text):
            raise TimeoutError("slow")

    report = ev.run(Broken(), GOLDEN[:3])
    assert all(i.error and i.error.startswith("TimeoutError") for i in report.items)
    assert report.as_dict()["errors"] == 3


def test_regex_baseline_does_not_regress():
    """Baseline as of 2026-12-13: precision 0.98, recall 0.5. A change that drops these is a
    regression; a change that raises them should raise the floor here too."""
    total = ev.run(RegexExtractor()).totals()["all"]
    assert total.precision >= 0.95
    assert total.recall >= 0.48
