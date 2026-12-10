"""A fake OpenAI-compatible model server's replies, shared by the API test
(tests/test_api_flow.py, in-process transport) and the browser test
(tests/fake_llm_server.py, real HTTP). Replies are picked from the system
prompt, so they stay deterministic: every rubric criterion scores 4, the
plain judge gives 7/10 and no answer triggers a follow-up.

Streamed requests ("stream": true) get the same reply as server-sent events,
in small chunks; the live-mode acknowledgement prompt gets ACK_REPLY.

Question generation (qgen) writes a different question per turn, grounded in
the first resume (else JD) line it was given. When the role title contains
"junk" it returns an invalid question, so callers fall back to the bank."""
from __future__ import annotations

import hashlib
import json
import re

EMBED_DIM = 768   # must match config/models.yaml -> roles.embed.dimensions


def fake_embedding(text: str) -> list[float]:
    seed = hashlib.sha256(text.encode()).digest()
    return [seed[j % 32] / 255.0 for j in range(EMBED_DIM)]


QGEN_TEMPLATES = [
    "Your background mentions {g}. Walk me through how you would use {skill} to build that again today?",
    "Thinking about {g}, which {skill} decision there was hardest, and why did you choose it?",
    "Suppose a teammate questioned your {skill} approach in {g}; how would you defend it with evidence?",
    "If {g} had to handle ten times the load, what {skill} changes would matter most?",
    "Describe a bug or setback related to {skill} you could plausibly hit in {g}, and how you would trace it?",
    "What would you measure first to know whether the {skill} work in {g} actually succeeded?",
]


def _section(text: str, title: str) -> list[str]:
    match = re.search(re.escape(title) + r":\n(.*?)(?:\n\n|$)", text, flags=re.S)
    lines = [ln.strip() for ln in (match.group(1) if match else "").splitlines()]
    return [ln for ln in lines if ln and ln != "none"]


def fake_qgen(prompt: str) -> dict:
    role = re.search(r"^Role: (.*)$", prompt, flags=re.M).group(1)
    if "junk" in role.lower():
        return {"question": "ok", "type": "technical", "grounding": ""}
    skill = re.search(r"^Target skill: (.*)$", prompt, flags=re.M).group(1)
    source = _section(prompt, "Resume lines about this skill") or _section(prompt, "Job description lines about this skill")
    grounding = ""
    if source:   # first few words of the first line, without "- " and a "[section]" prefix
        line = re.sub(r"^(- )?(\[[^\]]*\] )?", "", source[0])
        grounding = " ".join(line.split()[:6])
    asked = _section(prompt, "Questions already asked (do not repeat or paraphrase)")
    question = QGEN_TEMPLATES[len(asked) % len(QGEN_TEMPLATES)].format(g=grounding or "your recent work", skill=skill)
    first = "(this is the first question)" in prompt
    return {"ack": "" if first else "Thanks for walking me through that.", "question": question,
            "type": "technical", "grounding": grounding}


CODING_SAY = "The input is a list of integers and you return one number."
ACK_REPLY = "Thanks, the detail about the caching layer is clear."


def sse_lines(text: str, size: int = 8, usage: dict | None = None) -> list[str]:
    """`text` as an OpenAI-compatible SSE stream: delta chunks, usage, [DONE]."""
    lines = []
    for i in range(0, len(text), size):
        lines += ["data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": text[i:i + size]}}]}), ""]
    lines += ["data: " + json.dumps({"choices": [], "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5}}),
              "", "data: [DONE]", ""]
    return lines


def fake_stream(url: str, body: dict) -> list[str]:
    system = body["messages"][0]["content"]
    if "acknowledges what they said" in system:
        return sse_lines(ACK_REPLY)
    if "mock coding interview" in system:   # clarifying answers and hints are plain spoken text
        return sse_lines(CODING_SAY)
    return sse_lines(fake_model(url, body)["choices"][0]["message"]["content"])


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
    elif "You write interview questions" in system:   # qgen; the original prompt is the first user message
        content = fake_qgen(body["messages"][1]["content"])
    elif "reviewing a candidate's solution" in system:   # coding round review (core/coding/review.py)
        content = {"approach": "A direct approach with a `stack` and **one** pass.", "time_complexity": "O(n), one pass.",
                   "space_complexity": "O(n) for the lookup.", "edge_cases": ["Empty input"],
                   "follow_up": "How would you handle a very large input that does not fit in memory?",
                   "scores": {"approach": 3, "complexity": 3, "clarity": 4}}
    elif "coach" in system:
        content = {"summary": "Good session.", "strengths": ["Clear examples"],
                   "practice_next": [{"skill": "SQL", "why": "Lowest score", "how": "Practise joins"}]}
    else:
        content = {"question": "Tell me about SQL indexes."}
    return {"choices": [{"message": {"content": json.dumps(content)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
