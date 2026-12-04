"""A fake OpenAI-compatible model server's replies, shared by the API test
(tests/test_api_flow.py, in-process transport) and the browser test
(tests/fake_llm_server.py, real HTTP). Replies are picked from the system
prompt, so they stay deterministic: every rubric criterion scores 4, the
plain judge gives 7/10 and no answer triggers a follow-up."""
from __future__ import annotations

import hashlib
import json
import re

EMBED_DIM = 768   # must match config/models.yaml -> roles.embed.dimensions


def fake_embedding(text: str) -> list[float]:
    seed = hashlib.sha256(text.encode()).digest()
    return [seed[j % 32] / 255.0 for j in range(EMBED_DIM)]


def fake_model(url: str, body: dict) -> dict:
    """Reply to one /embeddings or /chat/completions request body."""
    if url.endswith("/embeddings"):
        inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
        return {"data": [{"index": i, "embedding": fake_embedding(text)} for i, text in enumerate(inputs)]}
    system = body["messages"][0]["content"]
    user = body["messages"][-1]["content"]
    if "needs a follow-up" in system:
        content = {"needs_followup": False, "reason": "", "followup_question": ""}
    elif "Write what you say next" in system:
        q = re.search(r"Next question to ask: (.*)", user).group(1)
        content = {"say": f"Thanks. {q}"}
    elif "1 (very poor) to 10" in system:   # plain baseline judge
        content = {"score": 7, "feedback": "Fine."}
    elif "assessor" in system:
        names = re.findall(r"^- (\w+):", user, flags=re.M)
        content = {"criteria": [{"name": n, "score": 4, "evidence": "", "reason": "ok"} for n in names],
                   "model_answer_hint": "Use an example.", "feedback": "Solid."}
    elif "coach" in system:
        content = {"summary": "Good session.", "strengths": ["Clear examples"],
                   "practice_next": [{"skill": "SQL", "why": "Lowest score", "how": "Practise joins"}]}
    else:
        content = {"question": "Tell me about SQL indexes."}
    return {"choices": [{"message": {"content": json.dumps(content)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
