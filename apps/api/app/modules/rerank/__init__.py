"""Reranking (RRK-01 to RRK-05): a port to a reranker (Cohere, Voyage, Jina, or a server of one's own that takes the
same request) and a mock, one call for a page and for other modules (``api.py``), the order it gives the knowledge
base's search, and the integration check.

A reranker reads a question and a text together and says how well the text answers it. What it is sent is the
caller's own text, and the provider receives it: see ``domain.py`` for what is sent and ``service.py`` for the limits.
"""
