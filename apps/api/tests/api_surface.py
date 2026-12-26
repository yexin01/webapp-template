"""What the API serves, as the floors of the checks that read its document or its routes count it: the core's share,
then what each integration pack adds, on lines of its own, so that an app made without a pack counts none of its share.

A floor keeps a check from passing on nothing: "every operation declares ..." also holds for a document that came out
empty. Each check asks for its count here less the margin its floor had in the complete template, so the complete
template keeps the floors the checks were written with, and an app made without a pack asks only for what it serves.
Counted on 2026-12-22 in the complete template and in each selection of ``pnpm test:compose`` as ``pnpm init-template``
delivers it (no generated module), with the settings the tests run the app with. A pack that adds to none of these
counts has no lines here. A module made by ``pnpm new:module`` only adds to them.
"""

from __future__ import annotations

from collections import Counter

SURFACE = Counter(
    operations=16,  # the operations of the document (a method on a path)
    secured=12,  # the operations that ask for the bearer token
    declares_401=12,  # the operations that declare a 401
    pairs=85,  # the (operation, status) pairs the document declares
    declares_422=8,  # the operations that declare the validation problem
    permissions=3,  # the distinct permissions that the routes declare, as startup reads them
    served=17,  # the routes the app serves, one per method
    organization_routes=4,  # the routes that call for an organization context
    personal_routes=6,  # the routes that call for a personal context
)
# pack:notifications:start
SURFACE += Counter(operations=5, secured=5, declares_401=5, pairs=33, declares_422=4, served=5)
# pack:notifications:end
# pack:audit:start
SURFACE += Counter(
    operations=4,
    secured=4,
    declares_401=4,
    pairs=28,
    declares_422=4,
    permissions=2,
    served=4,
    organization_routes=2,
    personal_routes=2,
)
# pack:audit:end
# pack:stripe:start
SURFACE += Counter(
    operations=9,
    secured=8,
    declares_401=8,
    pairs=47,
    declares_422=3,
    permissions=2,
    served=9,
    organization_routes=2,
    personal_routes=5,
)
# pack:stripe:end
# pack:files:start
SURFACE += Counter(
    operations=14,
    secured=14,
    declares_401=14,
    pairs=102,
    declares_422=14,
    permissions=3,
    served=16,  # with the two of the local store, which mock mode alone mounts
    organization_routes=7,
    personal_routes=7,
)
# pack:files:end
# pack:websearch:start
SURFACE += Counter(
    operations=2,
    secured=2,
    declares_401=2,
    pairs=15,
    declares_422=2,
    permissions=1,
    served=2,
    organization_routes=1,
    personal_routes=1,
)
# pack:websearch:end
# pack:llm:start
SURFACE += Counter(operations=2, secured=2, declares_401=2, pairs=10, permissions=1, served=2, personal_routes=2)
# pack:llm:end
# pack:backoffice:start
SURFACE += Counter(operations=4, secured=4, declares_401=4, pairs=22, declares_422=1, served=4, personal_routes=4)
# pack:backoffice:end
# pack:scrape:start
SURFACE += Counter(
    operations=4,
    secured=4,
    declares_401=4,
    pairs=30,
    declares_422=4,
    permissions=1,
    served=4,
    organization_routes=2,
    personal_routes=2,
)
# pack:scrape:end
# pack:rag:start
SURFACE += Counter(
    operations=14,
    secured=14,
    declares_401=14,
    pairs=103,
    declares_422=14,
    permissions=3,
    served=14,
    organization_routes=7,
    personal_routes=7,
)
# pack:scrape:start
# A knowledge base takes a page by its address.
SURFACE += Counter(
    operations=2,
    secured=2,
    declares_401=2,
    pairs=17,
    declares_422=2,
    served=2,
    organization_routes=1,
    personal_routes=1,
)
# pack:scrape:end
# pack:rag:end
# pack:assistant:start
SURFACE += Counter(
    operations=12,
    secured=12,
    declares_401=12,
    pairs=88,
    declares_422=12,
    permissions=1,
    served=12,
    organization_routes=6,
    personal_routes=6,
)
# pack:assistant:end
# pack:outgoing-webhooks:start
SURFACE += Counter(
    operations=18,
    secured=18,
    declares_401=18,
    pairs=129,
    declares_422=17,
    permissions=1,
    served=18,
    organization_routes=9,
    personal_routes=9,
)
# pack:outgoing-webhooks:end
# pack:rerank:start
SURFACE += Counter(
    operations=2,
    secured=2,
    declares_401=2,
    pairs=15,
    declares_422=2,
    permissions=1,
    served=2,
    organization_routes=1,
    personal_routes=1,
)
# pack:rerank:end
# pack:scholar:start
SURFACE += Counter(
    operations=6,
    secured=6,
    declares_401=6,
    pairs=46,
    declares_422=6,
    permissions=1,
    served=6,
    organization_routes=3,
    personal_routes=3,
)
# pack:scholar:end
# pack:app-search:start
SURFACE += Counter(
    operations=2,
    secured=2,
    declares_401=2,
    pairs=15,
    declares_422=2,
    permissions=1,
    served=2,
    organization_routes=1,
    personal_routes=1,
)
# pack:app-search:end
# pack:nlp:start
SURFACE += Counter(
    operations=11,
    secured=11,
    declares_401=11,
    pairs=77,
    declares_422=10,
    permissions=1,
    served=11,
    organization_routes=5,
    personal_routes=6,
)
# pack:nlp:end
# pack:feature-flags:start
SURFACE += Counter(
    operations=2,
    secured=2,
    declares_401=2,
    pairs=10,
    declares_422=1,
    permissions=1,
    served=2,
    organization_routes=1,
    personal_routes=1,
)
# pack:feature-flags:end
# pack:first-steps:start
SURFACE += Counter(
    operations=4,
    secured=4,
    declares_401=4,
    pairs=25,
    declares_422=3,
    permissions=1,
    served=4,
    organization_routes=2,
    personal_routes=2,
)
# pack:first-steps:end
# pack:import-export:start
SURFACE += Counter(
    operations=8,
    secured=8,
    declares_401=8,
    pairs=60,
    declares_422=7,
    permissions=2,
    served=8,
    organization_routes=4,
    personal_routes=4,
)
# pack:import-export:end
# pack:api-keys:start
# Besides its own six operations, the pack adds a 429 to the two project lists, which take a key (two more pairs).
SURFACE += Counter(
    operations=6,
    secured=6,
    declares_401=6,
    pairs=43,
    declares_422=5,
    permissions=3,
    served=6,
    organization_routes=3,
    personal_routes=3,
)
# pack:api-keys:end
# pack:ocr:start
SURFACE += Counter(
    operations=2,
    secured=2,
    declares_401=2,
    pairs=10,
    declares_422=1,
    permissions=1,
    served=2,
    organization_routes=1,
    personal_routes=1,
)
# pack:ocr:end
