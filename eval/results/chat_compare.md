# Interviewer comparison

20 held-out sessions (qa-automation-fresher, data-analyst-fresher), up to 4 questions each; relevance rated by groq/openai/gpt-oss-20b; follow-up agreement with the same teacher on 60 held-out answers.

| | base | tuned |
|---|---|---|
| model | ollama/interview-chat-base | ollama/interview-chat |
| questions | 69 | 80 |
| writer_failures | 11 | 0 |
| mean_words | 19.0 | 19.2 |
| single_part_rate | 1.0 | 1.0 |
| grounding_rate | 0.043 | 0.95 |
| mean_relevance | 3.49 | 4.21 |
| followup_agreement | 0.717 | 0.683 |
| first_token_s | 0.379 | 0.35 |
| tokens_per_s | 80.2 | 70.8 |
| gpu_gb | 1.27 | 1.27 |

Decision: keep ollama/interview-chat-base (relevance higher, single-part rate not higher, first token within 20% of the base).
