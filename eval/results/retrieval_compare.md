# Retrieval comparison

Corpus: 140 resume lines from the held-out profiles. Queries: held-out profiles 16, held-out generated 289. Vector = dense only; hybrid = with BM25 (RRF).

| Model | Query set | Retrieval | recall@5 | MRR |
|---|---|---|---|---|
| base | held-out profiles | vector | 0.75 | 0.647 |
| base | held-out profiles | hybrid | 0.812 | 0.649 |
| base | held-out generated | vector | 0.734 | 0.62 |
| base | held-out generated | hybrid | 0.727 | 0.612 |
| tuned | held-out profiles | vector | 0.625 | 0.619 |
| tuned | held-out profiles | hybrid | 0.625 | 0.627 |
| tuned | held-out generated | vector | 0.789 | 0.666 |
| tuned | held-out generated | hybrid | 0.747 | 0.63 |

Decision (recall@5, held-out profiles, hybrid as in the app): tuned 0.625 vs base 0.812 -> keep base
