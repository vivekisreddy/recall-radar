"""Rebuild evals/golden/extraction-v1.jsonl from the saved API samples + the labels below.

Labels are the identifiers a person would type or scan off the product: model/item/SKU/REF/
catalog numbers, UPC/GTIN barcodes (incl. device UDI-DIs), lot/batch/serial codes. Not NDCs
(no schema field yet), not phone or recall numbers.

    uv run python evals/build_golden.py

First draft labeled by Claude from the notice text on 2026-12-13; reviewed by: (nobody yet).
Review a few and put your name above. Excluded: device Z-0078 (200+ serial numbers; it would
dominate the lot score).
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "research/api-exploration/data/samples"
OUT = Path(__file__).parent / "golden/extraction-v1.jsonl"

D0036 = [f"AP-2026{n}" for n in [22, 23, 24, 25, *range(27, 45)]]
Z0088 = """FB00015839 FB00016511 FB00014455 FB00011553 FB00015700 FB00011357 FB00019307 FB00014766
FB00014822 FB00015828 FB00018580 FB00010465 FB00014472 FB00015793 FB00015794 FB00015796
FB00015799 FB00015801 FB00015977 FB00017271 FB00011770 FB00015162 FB00016429 FB00014760
FB00015797""".split()  # noqa: SIM905
E99986 = """00116265 00310265 00317261 00512264 00923252 00926251 01002251 01010252 01021251
01031254 01107253 01205254 01230254""".split()  # noqa: SIM905

# file: (models, upcs, lots)
LABELS: dict[str, tuple[list[str], list[str], list[str]]] = {
    "cpsc/19131.json": (
        ["700TDSTNPSCB-PAR", "700TDSTNPSKB-PAR", "700TDSTNPSCB-LED27", "700TDSTNPSKB-LED27",
         "700TDSTNPSCB-LED30", "700TDSTNPSKB-LED30", "700TDSTNPSCY-PAR", "700TDSTNPSKY-PAR",
         "700TDSTNPSCY-LED27", "700TDSTNPSKY-LED27", "700TDSTNPSCY-LED30", "700TDSTNPSKY-LED30",
         "700TDSTNPSCB", "700TDSTNPSCY", "700TDSTNPSKB", "700TDSTNPSKY"],
        ["884655362979", "884655362986", "884655362993", "884655363006", "884655363013",
         "884655363020", "884655363099", "884655363105", "884655363112", "884655363129",
         "884655363136", "884655363143", "191963077083", "191963077090", "191963077106",
         "191963077113"],
        [],
    ),
    "cpsc/19154.json": ([], ["047400315358", "047400300712"],
                        ["9003A17400", "9007A17400", "9009A17400"]),
    "cpsc/26789.json": (["YD-001"], [], ["YD-260320"]),
    "cpsc/26791.json": (["RWX-RBP02"], [], []),
    "cpsc/26792.json": (["ZHX-PB22"], [], []),
    "cpsc/26793.json": ([], [], []),
    "cpsc/26798.json": (["LTD-SM23"], [], ["7W15TN"]),
    "cpsc/27003.json": (["3655", "3984"], [], []),
    "cpsc/27005.json": (["EBR001"], [], []),
    "cpsc/27007.json": (["7927-OZ", "7927-OZ1", "190734", "211918", "192249", "208605",
                         "213058"], [], []),
    "cpsc/27009.json": (["UT3053"], [], []),
    "cpsc/27010.json": (["EX5607031616002", "EX5607031616003", "XG1310700206",
                         "XG1136178597003", "XG1410700124"], [], []),
    "cpsc/27011.json": (["H163650"], [], []),
    "cpsc/27018.json": (["MY002"], [], []),
    "cpsc/27020.json": ([], [], []),
    "cpsc/27022.json": ([], [], []),
    "cpsc/27024.json": (["TL1302Z"], [], []),
    "cpsc/27027.json": (["PAPA03001AI"], [], []),
    "cpsc/27028.json": (["2595301"], [], []),
    "cpsc/27029.json": ([], [], []),
    "openfda/device_Z-0074-2027.json": (["S3065"], ["10724995220300"],
                                        ["260810", "260810A", "261106", "270116"]),
    "openfda/device_Z-0085-2027.json": (["201007"], ["00885825003838"], ["5640704", "5097742"]),
    "openfda/device_Z-0087-2027.json": (["MDS86800XWBS"], [], ["05425080001", "05426040001"]),
    "openfda/device_Z-0088-2027.json": (["MMT-8062", "MMT-8072"],
                                        ["00763000848156", "00763000848149"], Z0088),
    "openfda/drug_D-0006-2027.json": (
        [],
        ["8 67166 00000 4", "0 93351 01156 6", "6 14299 05620 6", "0 41220 43741 2",
         "0 72036 71303 2", "0 36800 36100 3"],
        ["LT25B01", "LT25D01", "LT25D02", "LT25K01", "LT25M01", "LT25M02", "LT25N01", "LT25N02"],
    ),
    "openfda/drug_D-0014-2027.json": ([], [], ["5KA0405"]),
    "openfda/drug_D-0016-2027.json": ([], [], ["JNYJ1208"]),
    "openfda/drug_D-0021-2027.json": ([], [], ["08032026@24"]),
    "openfda/drug_D-0036-2027.json": ([], [], D0036),
    "openfda/food_H-0003-2027.json": ([], ["0 75465 11111 0"], []),
    "openfda/food_H-0007-2027.json": ([], ["073214003280"], ["720106"]),
    "openfda/food_H-0008-2027.json": ([], ["2 67173 510983"], []),
    "openfda/food_H-0011-2027.json": ([], ["850041392103"], ["26078"]),
    "openfda/food_H-0014-2027.json": ([], ["194346442706"], ["L6081A"]),
    "openfda/food_H-0015-2027.json": ([], ["094922980045"], ["PQ-1-0024", "PQ02"]),
    "openfda/food_H-0016-2027.json": ([], ["7708075247094"],
                                      ["F090824LN16", "F170325LN19", "300326LN28"]),
    "openfda/food_H-0021-2027.json": ([], ["6 66186 27762 1"], []),
    "openfda/food_H-0026-2027.json": ([], [], []),
    "openfda/food_event-99986.json": (["6516"], [], E99986),
}  # fmt: skip


def main() -> None:
    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w") as f:
        for rel, (models, upcs, lots) in LABELS.items():
            raw = json.loads((SAMPLES / rel).read_text())
            raw.pop("_sample_tag", None)
            source = "cpsc" if rel.startswith("cpsc/") else "fda"
            row = {"id": rel, "source": source, "models": models, "upcs": upcs, "lots": lots}
            f.write(json.dumps(row | {"raw": raw}) + "\n")
    print(f"wrote {len(LABELS)} labeled notices to {OUT}")


if __name__ == "__main__":
    main()
