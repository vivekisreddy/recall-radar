"""Build the text the extractor reads. Only fields that can carry product identifiers go in:
less text is cheaper and leaves the model less room to wander."""

from recall_radar.models import RecallSource

MAX_CHARS = 12_000  # a handful of CPSC notices list hundreds of SKUs; cap the bill


def _names(items: list[dict] | None, key: str = "Name") -> str:
    return "; ".join(str(i.get(key, "")).strip() for i in items or [] if i.get(key))


def source_text(source: RecallSource, raw: dict) -> str:
    if source is RecallSource.cpsc:
        products = "\n".join(
            f"- {p.get('Name', '')}"
            + (f" | model: {p['Model']}" if p.get("Model") else "")
            + (f" | type: {p['Type']}" if p.get("Type") else "")
            for p in raw.get("Products") or []
        )
        parts = [
            f"TITLE: {raw.get('Title', '')}",
            f"DESCRIPTION: {raw.get('Description', '')}",
            f"PRODUCTS:\n{products}" if products else "",
            f"UPCS: {_names(raw.get('ProductUPCs'), 'UPC')}" if raw.get("ProductUPCs") else "",
            f"MANUFACTURERS: {_names(raw.get('Manufacturers'))}",
            f"IMPORTERS: {_names(raw.get('Importers'))}",
            f"SOLD AT: {_names(raw.get('Retailers'))}",
            f"HAZARD: {_names(raw.get('Hazards'))}",
        ]
    elif source is RecallSource.fda:
        parts = [
            f"FIRM: {raw.get('recalling_firm', '')}",
            f"PRODUCT: {raw.get('product_description', '')}",
            f"CODES: {raw.get('code_info', '')}",
            f"QUANTITY: {raw.get('product_quantity', '')}",
            f"REASON: {raw.get('reason_for_recall', '')}",
            f"CLASSIFICATION: {raw.get('classification', '')}",
        ]
    else:
        raise ValueError(f"{source} is structured at the source; nothing to extract")
    text = "\n".join(p for p in parts if p and not p.endswith(": "))
    return text[:MAX_CHARS]
