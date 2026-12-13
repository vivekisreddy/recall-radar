"""Turn free-text recall notices into structured products (models, UPCs, lots, dates).

text.py      what we send: the identifier-bearing fields of a raw payload, as plain text
schema.py    what we get back: the strict JSON schema (Pydantic) the model must follow
regex.py     a free, deterministic baseline extractor (and the FDA first pass)
llm.py       Claude with structured outputs, one call or a Message Batch
grounding.py the guard: drop any identifier that isn't literally in the source text
apply.py     write the result to recall_products and stamp the recall
"""
