"""Deduplication: the same order filed on BSE and NSE, re-filed, revised or copied into XBRL → one event.

``features`` compares two order items (value, awarder, references, stage, text); ``engine`` turns the
comparisons into merges with an explainable rule ladder and cannot-link constraints; ``stage`` reads the
items from the database and writes ``order_events``.
"""
