# RQ3, harder setting: the policy has to choose

30 runs per policy. Each candidate: 10 technical skills, 3 truly weak (ability 0.15-0.35), the rest strong (0.7-0.9); a budget of 8 questions. The resume claims 2-3 of the weak skills and about half of the strong ones (claimed skills start at 0.60 in the skill model, others at 0.45). A weak skill counts as found when it was asked about and its estimate is below 0.5. Answers by groq/openai/gpt-oss-20b, scored by the app's judge on groq/openai/gpt-oss-20b (technical rubric, 1 sample). Brackets: 95% bootstrap intervals over runs; the same candidates for both policies.

| Policy | Weak skills found (share) | Claimed-but-weak found (share) | All weak found (runs) | Questions to find all (when found) | Final estimate error |
|---|---|---|---|---|---|
| adaptive | 0.578 [0.511, 0.644] | 0.539 [0.456, 0.622] | 0.067 [0.0, 0.167] | 7.0 [7.0, 7.0] | 0.132 [0.125, 0.14] |
| fixed | 0.633 [0.544, 0.722] | 0.639 [0.561, 0.728] | 0.2 [0.067, 0.367] | 6.667 [5.167, 7.667] | 0.141 [0.133, 0.149] |

Adaptive minus fixed, paired by candidate:

- weak skills found (share): -0.056 [-0.122, 0.0]
- claimed-but-weak skills found (share): -0.1 [-0.194, -0.033]
- all weak found (rate): -0.133 [-0.267, -0.033]
- questions to find all, runs where both found them (2): 0.0 [0.0, 0.0]
- final estimate error: -0.009 [-0.014, -0.005]

Chart: `eval/results/simulate_hard.png` (share of weak skills found and estimate error after each question, mean and 95% interval).

## Reading (8 December 2026)

When the budget forces a choice and the resume overclaims, the app's adaptive policy finds
fewer of the truly weak skills than the fixed baseline: 0.58 vs 0.63 of them (paired
difference -0.056 [-0.122, 0.0]), and clearly fewer of the claimed-but-weak ones (0.54 vs 0.64,
-0.10 [-0.19, -0.03]); it finds all three weak skills in 7% of runs against 20% (-0.13
[-0.27, -0.03]). The reason is in the policy, not the noise: a skill shown on the resume
starts at 0.60 and the weakness bonus favours the lower 0.45 priors, so the adaptive policy
asks the unclaimed skills first and the claimed-but-weak skills are the ones most often left
unasked when the 8 questions run out. The fixed policy's JD order is unrelated to the claims.
The adaptive policy still ends with a lower overall estimate error (0.132 vs 0.141, -0.009
[-0.014, -0.005]): it spends its questions where the estimates are uncertain, but it trusts
the resume. A policy that treats resume claims as something to verify (for example a bonus
for claimed skills that have not been asked about yet) would be the next thing to test.

Caveat: the simulated candidate's answer depends only on the question and one of three
ability levels, so two candidates at the same level give the same answer to the same
question (most calls came from the cache of the first setting). Run-to-run variation comes
from the skills, the claims and the question order, not from answer wording.
