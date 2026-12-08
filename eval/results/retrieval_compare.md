# Retrieval comparison

Corpus: 140 resume lines from the held-out profiles. Queries: held-out profiles 16, held-out generated 289. Vector = dense only; hybrid = with BM25 (RRF). Brackets: 95% bootstrap interval over queries (2,000 resamples).

| Model | Query set | Retrieval | recall@5 | MRR |
|---|---|---|---|---|
| base | held-out profiles | vector | 0.75 [0.562, 0.938] | 0.647 [0.441, 0.836] |
| base | held-out profiles | hybrid | 0.812 [0.625, 1.0] | 0.649 [0.443, 0.839] |
| base | held-out generated | vector | 0.734 [0.678, 0.785] | 0.62 [0.572, 0.667] |
| base | held-out generated | hybrid | 0.727 [0.671, 0.779] | 0.612 [0.564, 0.661] |
| tuned | held-out profiles | vector | 0.625 [0.375, 0.875] | 0.619 [0.397, 0.829] |
| tuned | held-out profiles | hybrid | 0.625 [0.375, 0.875] | 0.627 [0.409, 0.829] |
| tuned | held-out generated | vector | 0.789 [0.74, 0.834] | 0.666 [0.619, 0.711] |
| tuned | held-out generated | hybrid | 0.747 [0.696, 0.796] | 0.63 [0.586, 0.679] |

Difference tuned - base (paired bootstrap, same resampled queries):

| Query set | Retrieval | recall@5 | MRR |
|---|---|---|---|
| held-out profiles | vector | -0.125 [-0.312, +0.0] | -0.028 [-0.089, +0.019] |
| held-out profiles | hybrid | -0.187 [-0.375, +0.0] | -0.022 [-0.09, +0.041] |
| held-out generated | vector | +0.055 [+0.028, +0.087] | +0.046 [+0.025, +0.066] |
| held-out generated | hybrid | +0.02 [+0.003, +0.042] | +0.018 [-0.001, +0.037] |

Decision (hybrid, as in the app; recall@5 and MRR must both be higher on both query sets): keep base (not higher: recall@5 on held-out profiles, mrr on held-out profiles).
