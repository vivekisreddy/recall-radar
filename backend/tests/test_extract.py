"""Extraction: strict schema, grounding guard, regex baseline, writing products, the Claude
client (with fake API clients; no network, no key)."""

import json
from types import SimpleNamespace

import pytest
from anthropic import transform_schema
from conftest import load_fixture
from pydantic import ValidationError
from sqlalchemy import select

from recall_radar.extract import regex
from recall_radar.extract.apply import product_rows
from recall_radar.extract.grounding import ground
from recall_radar.extract.llm import (
    ClaudeExtractor,
    Usage,
    batch_requests,
    parse_batch_results,
)
from recall_radar.extract.run import RegexExtractor, collect_batch, count_pending, extract_pending
from recall_radar.extract.schema import DateRange, ExtractedProduct, Extraction, LotCode
from recall_radar.extract.text import source_text
from recall_radar.ingest.upsert import upsert_recalls
from recall_radar.models import Recall, RecallSource, Severity
from recall_radar.sources import cpsc, openfda


def product(**kw) -> ExtractedProduct:
    return ExtractedProduct(**{"product_name": "thing"} | kw)


# ---- schema -----------------------------------------------------------------------------


def test_schema_rejects_unknown_fields_and_bad_enums():
    with pytest.raises(ValidationError):
        Extraction.model_validate({"products": [], "surprise": 1})
    with pytest.raises(ValidationError):
        DateRange.model_validate({"kind": "someday"})


def test_api_schema_is_strict():
    """What actually goes to the API: every object closed, everything required listed."""
    schema = transform_schema(Extraction)
    objects = [schema, *schema.get("$defs", {}).values()]
    assert all(o.get("additionalProperties") is False for o in objects if o.get("type") == "object")
    assert "products" in schema["required"]


# ---- source text ------------------------------------------------------------------------


def test_cpsc_text_has_identifier_fields_and_is_capped():
    raw = load_fixture("cpsc_27024.json")
    text = source_text(RecallSource.cpsc, raw)
    assert "TL1302Z" in text and text.startswith("TITLE:")
    huge = raw | {"Description": "SKU-1 " * 10_000}
    assert len(source_text(RecallSource.cpsc, huge)) <= 12_000


def test_fda_text_includes_code_info():
    text = source_text(RecallSource.fda, load_fixture("fda_H-0016-2027.json"))
    assert "CODES:" in text and "F090824LN16" in text


def test_nhtsa_is_not_extracted():
    with pytest.raises(ValueError):
        source_text(RecallSource.nhtsa, {})


# ---- grounding --------------------------------------------------------------------------

TEXT = "Model No.: YD-001. UPC: 0 75465 11111 0. Lot PQ-1-0024. Call 800-555-0199 x 2."


def test_grounding_keeps_identifiers_in_the_text_in_any_formatting():
    ex = Extraction(
        products=[
            product(
                model_numbers=["yd 001"],
                upcs=["075465111110"],
                lot_codes=[LotCode(lot="PQ10024")],
            )
        ]
    )
    clean, dropped = ground(ex, TEXT)
    assert dropped.total == 0
    assert clean.products[0].model_numbers == ["yd 001"]


def test_grounding_drops_hallucinated_identifiers():
    ex = Extraction(
        products=[
            product(
                model_numbers=["YD-001", "YD-002"],  # 002 is invented
                upcs=["075465111111", "80055501992"],  # wrong check digit; digits glued together
                lot_codes=[LotCode(lot="PQ-9")],
            )
        ]
    )
    clean, dropped = ground(ex, TEXT)
    p = clean.products[0]
    assert p.model_numbers == ["YD-001"]
    assert p.upcs == [] and p.lot_codes == []
    assert dropped.model_numbers == ["YD-002"] and len(dropped.upcs) == 2
    assert ex.products[0].model_numbers == ["YD-001", "YD-002"]  # input untouched


# ---- regex baseline ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "models", "upcs", "lots"),
    [
        ("Model No.: YD-001 and Lot/Ref: YD-260320", ["YD-001"], [], ["YD-260320"]),
        ("UPC: 8 67166 00000 4; Lot#: 5KA0405, Exp 12/31/2026",
         [], ["8 67166 00000 4"], ["5KA0405"]),
        ("model numbers 7927-OZ and 7927-OZ1", ["7927-OZ", "7927-OZ1"], [], []),
        ("Lot Numbers: 05425080001 05426040001", [], [], ["05425080001"]),
        ("The model number is located on the base.", [], [], []),
    ],
)  # fmt: skip
def test_regex_baseline(text, models, upcs, lots):
    ex = regex.extract(text)
    got = ex.products[0] if ex.products else product()
    assert got.model_numbers == models
    assert got.upcs == upcs
    assert [lot.lot for lot in got.lot_codes] == lots


# ---- writing products -------------------------------------------------------------------


def test_product_rows_one_per_identifier_sharing_lots():
    ex = Extraction(
        products=[
            product(
                brand="Acme",
                model_numbers=["A-1", "A-2"],
                upcs=["0 12345 67890 5"],
                lot_codes=[LotCode(lot="L1", expires="2027-01")],
            ),
            product(product_name="no ids"),
        ]
    )
    rows = product_rows(ex)
    assert [(r.model_norm, r.upc) for r in rows] == [
        ("A1", None),
        ("A2", None),
        (None, "012345678905"),
        (None, None),
    ]
    assert rows[0].lot_codes == [{"lot": "L1", "expires": "2027-01"}]
    assert rows[3].product_name == "no ids"


class FakeExtractor:
    name = "fake-model"

    def __init__(self, result: Extraction | Exception):
        self.result = result
        self.seen: list[str] = []

    def extract(self, text):
        self.seen.append(text)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result, Usage(input_tokens=100, output_tokens=20)


def seed(db):
    upsert_recalls(
        db,
        [
            cpsc.normalize(load_fixture("cpsc_27024.json")),
            openfda.normalize(load_fixture("fda_H-0016-2027.json")),
        ],
    )


def test_extract_pending_writes_products_and_stamps(db):
    seed(db)
    assert count_pending(db) == 2
    fake = FakeExtractor(
        Extraction(products=[product(model_numbers=["TL1302Z", "MADE-UP-9"])], severity="critical")
    )
    res = extract_pending(db, fake, sources=(RecallSource.cpsc,))
    assert (res.recalls, res.products, res.dropped_identifiers) == (1, 1, 1)
    assert res.usage.input_tokens == 100
    recall = db.scalars(select(Recall).where(Recall.source == RecallSource.cpsc)).one()
    assert recall.extraction_model == "fake-model" and recall.extracted_at is not None
    assert [p.model_norm for p in recall.products] == ["TL1302Z"]
    assert recall.severity is Severity.critical
    assert count_pending(db) == 1  # the FDA one


def test_one_failing_notice_does_not_stop_the_run(db):
    seed(db)
    res = extract_pending(db, FakeExtractor(RuntimeError("overloaded")))
    assert res.recalls == 0 and len(res.errors) == 2
    assert count_pending(db) == 2  # left for the next run


def test_regex_extractor_end_to_end_on_fda(db):
    seed(db)
    res = extract_pending(db, RegexExtractor(), sources=(RecallSource.fda,))
    recall = db.scalars(select(Recall).where(Recall.source == RecallSource.fda)).one()
    assert res.recalls == 1
    assert recall.extraction_model == "regex-v1"
    assert any(p.upc == "7708075247094" for p in recall.products)
    assert recall.severity is Severity.critical  # FDA class wins over extraction


def test_changed_payload_is_re_extracted(db):
    seed(db)
    extract_pending(db, RegexExtractor())
    assert count_pending(db) == 0
    changed = cpsc.normalize(load_fixture("cpsc_27024.json") | {"Title": "Updated title"})
    upsert_recalls(db, [changed])
    assert count_pending(db) == 1


# ---- the Claude client, with fake SDK objects -------------------------------------------


def fake_usage(i=1200, o=150):
    return SimpleNamespace(
        input_tokens=i, output_tokens=o, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )


class FakeMessages:
    def __init__(self, parsed, stop_reason="end_turn"):
        self.parsed, self.stop_reason, self.calls = parsed, stop_reason, []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            parsed_output=self.parsed, stop_reason=self.stop_reason, usage=fake_usage()
        )


def test_claude_extractor_sends_schema_and_cached_system_prompt():
    msgs = FakeMessages(Extraction(products=[product(model_numbers=["X1"])]))
    ex = ClaudeExtractor("claude-haiku-5-5", client=SimpleNamespace(messages=msgs))
    result, usage = ex.extract("Model X1")
    assert result.products[0].model_numbers == ["X1"]
    assert usage.input_tokens == 1200
    call = msgs.calls[0]
    assert call["output_format"] is Extraction
    assert call["model"] == "claude-haiku-5-5"
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "<notice>\nModel X1\n</notice>" in call["messages"][0]["content"]


def test_claude_extractor_refuses_truncated_output():
    msgs = FakeMessages(None, stop_reason="max_tokens")
    ex = ClaudeExtractor("m", client=SimpleNamespace(messages=msgs))
    with pytest.raises(ValueError, match="max_tokens"):
        ex.extract("x")


def test_batch_requests_carry_the_strict_schema():
    [req] = batch_requests("claude-haiku-5-5", [("id-1", "Model X1")])
    assert req["custom_id"] == "id-1"
    fmt = req["params"]["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["additionalProperties"] is False


def batch_line(custom_id, payload=None, kind="succeeded"):
    if kind != "succeeded":
        return SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(type=kind))
    msg = SimpleNamespace(
        usage=fake_usage(),
        content=[SimpleNamespace(type="text", text=json.dumps(payload))],
    )
    return SimpleNamespace(
        custom_id=custom_id, result=SimpleNamespace(type="succeeded", message=msg)
    )


def test_parse_batch_results_handles_success_errors_and_bad_json():
    good = {"products": [{"product_name": "a", "model_numbers": ["X1"]}], "severity": None}
    results = list(
        parse_batch_results(
            [
                batch_line("1", good),
                batch_line("2", kind="errored"),
                batch_line("3", {"products": "nope"}),
            ]
        )
    )
    assert results[0].extraction.products[0].model_numbers == ["X1"]
    assert results[1].error == "errored"
    assert results[2].extraction is None and results[2].error.startswith("invalid json")


def test_collect_batch_applies_grounded_results(db):
    seed(db)
    recall = db.scalars(select(Recall).where(Recall.source == RecallSource.cpsc)).one()
    payload = {"products": [{"product_name": "Laminator", "model_numbers": ["TL1302Z", "NOPE1"]}]}

    class Batches:
        def retrieve(self, batch_id):
            return SimpleNamespace(processing_status="ended")

        def results(self, batch_id):
            return [batch_line(str(recall.id), payload)]

    client = SimpleNamespace(messages=SimpleNamespace(batches=Batches()))
    res = collect_batch(db, client, "msgbatch_1", "claude-haiku-5-5")
    assert (res.recalls, res.products, res.dropped_identifiers) == (1, 1, 1)
    db.refresh(recall)
    assert recall.extraction_model == "claude-haiku-5-5"


def test_collect_batch_not_finished_yet(db):
    batches = SimpleNamespace(retrieve=lambda _: SimpleNamespace(processing_status="in_progress"))
    client = SimpleNamespace(messages=SimpleNamespace(batches=batches))
    assert collect_batch(db, client, "msgbatch_1", "m") == "in_progress"


def test_submit_batches_chunks_pending_recalls(db, monkeypatch):
    seed(db)
    monkeypatch.setattr("recall_radar.extract.run.BATCH_SIZE", 1)
    sent = []

    def create(requests):
        sent.append(requests)
        return SimpleNamespace(id=f"msgbatch_{len(sent)}")

    from recall_radar.extract.run import submit_batches

    client = SimpleNamespace(messages=SimpleNamespace(batches=SimpleNamespace(create=create)))
    ids = submit_batches(db, client, "claude-haiku-5-5")
    assert ids == ["msgbatch_1", "msgbatch_2"]
    assert all(len(r) == 1 for r in sent)


def test_daily_extract_task_falls_back_to_regex_without_key(db, monkeypatch):
    from recall_radar.config import get_settings
    from recall_radar.workers import tasks

    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    seed(db)
    out = tasks.extract_pending_recalls.run(limit=10)
    assert out["extractor"] == "regex-v1" and out["recalls"] == 2
