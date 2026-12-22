"""Reading a web page a user names, safely, as Markdown (SCR-04 to SCR-07).

Every request goes through ``app.kernel.infrastructure.public_http``, or, with the ``firecrawl`` provider, through
Firecrawl after the address passed the same checks. Other modules use ``api.py``.
"""
