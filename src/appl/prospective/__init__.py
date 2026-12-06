"""Prospective scheduled-snapshot research system (draft, gated).

Reuses the existing paper engine (appl.em1_paper.engine / genuine.Replay), the frozen strategies, TARGET50 accounting,
settlement verification (appl.multi_strategy.settlement) and ledger. Adds only: a universe selector, a persistent
observation queue, a collector loop and the glue between them. Deterministic: no model of any kind sits in the loop.
Nothing here collects data unless the provider-permission gate AND the frozen-registration gate are both open.
"""
