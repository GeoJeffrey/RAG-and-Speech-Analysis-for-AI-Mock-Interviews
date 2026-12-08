# RQ3: adaptive vs fixed questioning (simulated candidates)

30 runs per policy. Each candidate: 5 technical skills, 2 weak (ability 0.15-0.35), the rest strong (0.7-0.9); the same candidates for both policies. Answers by groq/openai/gpt-oss-20b, scored by the app's judge on groq/openai/gpt-oss-20b (technical rubric, 1 sample). At most 8 questions. Brackets: 95% bootstrap intervals over runs.

| Policy | Questions asked | Weak skills found | Questions needed (when found) | Final estimate error | Error after 5 questions |
|---|---|---|---|---|---|
| adaptive | 8.0 [8.0, 8.0] | 1.0 [1.0, 1.0] | 3.767 [3.433, 4.1] | 0.089 [0.077, 0.1] | 0.102 [0.09, 0.115] |
| fixed | 5.0 [5.0, 5.0] | 1.0 [1.0, 1.0] | 3.767 [3.433, 4.1] | 0.102 [0.09, 0.115] | 0.102 [0.09, 0.115] |

Adaptive minus fixed, paired by candidate:

- final estimate error: -0.013 [-0.021, -0.006]
- error after 5 questions (same number of questions): 0.0 [0.0, 0.0]
- weak skills found (rate): 0.0 [0.0, 0.0]

Chart: `eval/results/simulate.png` (estimate error after each question, mean and 95% interval).

## Reading (8 December 2026)

With 5 skills, equal priors and room for 8 questions, the adaptive policy asks the same first
5 questions as the fixed one: every unasked skill is equally uncertain, so it covers each
skill once at medium difficulty, as the fixed policy does. That is why both find the weak
skills after the same number of questions (3.77 [3.43, 4.10], always found by question 5).
The difference is what happens next: the fixed policy stops, while the adaptive one spends
its 3 extra questions on the uncertain and weak skills and lowers the final estimate error
from 0.102 to 0.089 (paired difference -0.013 [-0.021, -0.006]). A setting where the
adaptive policy has to choose from the start (more skills than questions, or resume priors
that differ from the true ability) would test the targeting itself; not run yet.
