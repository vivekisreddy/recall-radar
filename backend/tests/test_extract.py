"""LLM extraction, tested with a fake extractor so no API key or network is needed."""

import httpx
from conftest import load_fixture

from recall_radar.extract import llm
from recall_radar.extract.run import extract_pending, recall_text
from recall_radar.extract.schema import ExtractedProduct, Extraction
from recall_radar.ingest.upsert import upsert_recalls
from recall_radar.models import Recall
from recall_radar.sources import cpsc, openfda


def _fake(text: str) -> Extraction:
    return Extraction(
        products=[
            ExtractedProduct(
                brand="Acme",
                model_number="TL-1302z",
                upc="0 75465 11111 0",
                lot_codes=[{"lot": "F090824LN16", "exp": "2026-08-31"}],
                date_ranges=[{"kind": "best_by", "from": "2026-08-14", "to": "2026-09-25"}],
            )
        ]
    )


def test_recall_text_includes_source_prose():
    cpsc_recall = Recall(**vars(cpsc.normalize(load_fixture("cpsc_27024.json"))))
    assert "thermal laminator" in recall_text(cpsc_recall).lower()
    fda_recall = Recall(**vars(openfda.normalize(load_fixture("fda_H-0016-2027.json"))))
    assert "Codes:" in recall_text(fda_recall)


def test_extract_pending_fills_products_and_is_idempotent(db):
    upsert_recalls(
        db,
        [
            cpsc.normalize(load_fixture("cpsc_27024.json")),
            openfda.normalize(load_fixture("fda_H-0016-2027.json")),
        ],
    )
    assert extract_pending(db, extractor=_fake) == (2, 0)

    recall = db.query(Recall).first()
    product = recall.products[0]
    assert recall.extracted_at is not None
    assert product.model_norm == "TL1302Z"
    assert product.upc == "075465111110"
    assert product.lot_codes == [{"lot": "F090824LN16", "exp": "2026-08-31"}]
    assert product.date_ranges[0]["from"] == "2026-08-14"

    assert extract_pending(db, extractor=_fake) == (0, 0)


def test_one_failing_recall_does_not_stop_the_batch(db):
    upsert_recalls(
        db,
        [
            cpsc.normalize(load_fixture("cpsc_27024.json")),
            openfda.normalize(load_fixture("fda_H-0016-2027.json")),
        ],
    )
    calls = []

    def flaky(text: str) -> Extraction:
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("model unavailable")
        return _fake(text)

    assert extract_pending(db, extractor=flaky) == (1, 1)


def test_llm_call_forces_the_tool_and_parses_its_input():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.read().decode()
        seen["key"] = request.headers["x-api-key"]
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "tool_use",
                        "name": llm.TOOL,
                        "input": {"products": [{"model_number": "TL1302Z"}]},
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = llm.extract_products("notice text", api_key="k", model="m", client=client)
    assert result.products[0].model_number == "TL1302Z"
    assert seen["key"] == "k"
    assert llm.TOOL in seen["body"] and "tool_choice" in seen["body"]
