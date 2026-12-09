"""Demo replies for the fake model server, used only to make the screenshots and README GIFs
(FAKE_LLM_DEMO=1, set by `npm run screenshots` and `npm run media`). The tests keep the fixed
replies in tests/fakes.py.

The content is the demo interview in data/demo/example_interview.yaml (a fictional candidate):
the question writer asks its questions, the judge gives each of its answers the scores, quotes
and feedback written there, and the coach summarises whichever of them were asked. The capture
specs type those same answers, which they get from GET /demo/answer?q=<question shown>.
Anything not in the file gets a plain, varied reply, so an unexpected turn still looks real.
"""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

# Said before the next question; the interviewer acknowledges without praising or scoring.
ACKS = ["Thanks.", "Okay, that's useful context.", "Got it, thanks.", "Right, thanks for walking me through that.",
        "Okay."]

# Questions for skills the demo file does not cover, written like its turns: the answer the capture
# specs type, and the scores, quotes and feedback the judge gives it.
EXTRA = {
    "devops": {
        "skill": "devops", "question_type": "technical",
        "question": "Your projects run in Docker. How do you keep an image small and the build fast?",
        "grounding": "Python, FastAPI, PostgreSQL, Redis, Docker, Git",
        "answer": "I start from python slim, copy requirements.txt first and install it before copying the code, so "
                  "the dependency layer is cached unless requirements change. A .dockerignore keeps tests and the "
                  "git folder out, and the image for the expense tracker ended up around 180 MB.",
        "scores": {
            "relevance": [5, "copy requirements.txt first and install it before copying the code", "Answers both halves: size and build speed."],
            "correctness": [4, "the dependency layer is cached unless requirements change", "Correct reasoning about layer caching."],
            "depth": [3, "A .dockerignore keeps tests and the git folder out", "No multi-stage builds or non-root user."],
            "application": [4, "the image for the expense tracker ended up around 180 MB", "A measured size from a real project."],
            "clarity": [4, "", "Clear and in order."]},
        "feedback": "Correct reasoning about layer caching, with a real image size.",
        "model_answer_hint": "Mention a multi-stage build when a dependency needs a compiler, and running the container as a non-root user.",
        "signals": {"eye_contact_pct": 68, "posture_score": 80, "fidget_index": 22}},
    "cloud": {
        "skill": "cloud", "question_type": "technical",
        "question": "If you deployed the expense tracker on AWS, which services would you pick and why?",
        "grounding": "AWS, experience calling LLM or embedding APIs", "grounding_source": "jd",
        "answer": "Probably ECS with Fargate for the API so I don't manage servers, RDS for PostgreSQL with automated "
                  "backups, and ElastiCache for Redis. I haven't used ECS myself yet, only EC2 in a course, so I would "
                  "need to check how the networking is set up.",
        "scores": {
            "relevance": [4, "ECS with Fargate for the API so I don't manage servers", "Picks services and gives a reason for the first."],
            "correctness": [3, "RDS for PostgreSQL with automated backups", "Sensible choices, but nothing on how they connect or what they cost."],
            "depth": [2, "I would need to check how the networking is set up", "No VPC, security groups or scaling."],
            "application": [3, "only EC2 in a course", "Honest about experience; not tied to the app's load."],
            "clarity": [4, "", "Easy to follow."]},
        "feedback": "Sensible service choices and honest about what you haven't used; add a sentence on networking and cost.",
        "model_answer_hint": "Put the API in private subnets behind a load balancer, let the database accept connections only from the API's security group, and estimate the monthly cost of the smallest setup.",
        "signals": {"eye_contact_pct": 44, "posture_score": 70, "fidget_index": 40}},
    "teamwork": {
        "skill": "teamwork", "question_type": "behavioural",
        "question": "Can you tell me about working with someone whose code style was very different from yours?",
        "answer": "On the expense tracker my friend wrote long functions with no tests, and I kept rewriting them, "
                  "which annoyed him. We agreed on a short checklist for pull requests, tests for anything touching "
                  "money and functions under fifty lines, and reviewed each other's code against it.",
        "scores": {
            "relevance": [5, "my friend wrote long functions with no tests", "A clear example of a different style."],
            "structure": [4, "", "Problem, friction, agreement."],
            "specificity": [4, "functions under fifty lines", "Concrete rules, not just 'we talked'."],
            "ownership": [4, "We agreed on a short checklist for pull requests", "Moved the argument to a shared rule."],
            "reflection": [3, "which annoyed him", "Sees the cost of rewriting his code, but not what you would do first next time."]},
        "feedback": "You turned a personal friction into a shared checklist; say what you would do earlier next time.",
        "model_answer_hint": "Start with the agreement, then the friction that led to it, and end with what you would raise sooner.",
        "signals": {"eye_contact_pct": 62, "posture_score": 78, "fidget_index": 27}},
}
GENERIC = {"question": "What is a recent piece of work you are proud of, and what would you change about it?",
           "answer": "The expense tracker API. Three hundred students used it, and it taught me to measure before "
                     "optimising. I would add tests for the report endpoints earlier, because most of our bugs "
                     "were there.",
           "question_type": "behavioural", "level": 3}

# One sentence per skill for the report's summary, and one strength; what the coach says about
# whichever of these answers were asked.
COACH = {
    "sql": ("The FinNest query answer was the strongest: you measured first, explained the cause and checked what the index cost.",
            "Measured before changing anything, then checked what the fix cost"),
    "llm": ("The search evaluation had a clear method, a before-and-after number and an honest limit.",
            "Checked the search with recall at five and named the bias in your own test set"),
    "communication": ("The story about the finance team worked, but the point came late, after fillers and a hedge.",
                      "A concrete story for a non-technical audience, with a reflection"),
    "backend": ("On the webhook question the part about duplicates came only at the end; lead with it.",
                "Real operational detail: retries, a dead-letter table and alerts"),
    "system_design": ("Scaling was the weak point: the answer listed tools without estimating the load.",
                      "In the follow-up, chose one metric and said what each result would mean"),
    "python": ("The FastAPI answer had the right idea but the wrong status code.",
               "Knew that FastAPI parses the body through Pydantic models"),
    "teamwork": ("The teamwork answer said how the disagreement ended but not the reasons on either side.",
                 "Turned a disagreement into a shared rule"),
    "ownership": ("The weekly email story was your own idea, built end to end, with a measured result.",
                  "Saw a problem nobody assigned and fixed it, with a number"),
    "adaptability": ("The learn-a-tool answer was generic and did not say what was hard.",
                     "Asked for help when the build failed"),
    "dbms": ("The denormalising answer named the right trade-off but not how to keep the copies in sync.",
             "Named the real cost of denormalising"),
    "cloud": ("The AWS answer picked sensible services and was honest about what you have not used.",
              "Honest about experience with AWS"),
    "devops": ("The Docker answer explained layer caching correctly, with a real image size.",
               "Explained layer caching and gave a measured image size"),
}

CODING = {   # reviews for the easy problems the coding clip solves
    "Two Sum": ("One pass with a dictionary from value to index, checking for the complement before storing.",
                "O(n): each number is looked at once.", "O(n) for the dictionary.",
                ["The same number used twice, such as [3, 3]", "Negative numbers"],
                "What would you change if the list were sorted and memory were tight?"),
    "Binary Search": ("Classic binary search on a closed interval, moving lo or hi past mid.",
                      "O(log n): the range halves each step.", "O(1).",
                      ["Empty list", "Target smaller or larger than every element"],
                      "How would you return the insertion point instead of -1?"),
    "Best Day to Sell": ("Tracks the lowest price so far and the best profit in one pass.",
                         "O(n): one pass over the prices.", "O(1).", ["Prices that only fall", "A single day"],
                         "How would you handle at most two trades?"),
    "Reverse Words": ("Splits on whitespace, reverses the list and joins with single spaces.",
                      "O(n) in the length of the string.", "O(n) for the list of words.",
                      ["Only spaces", "Leading and trailing spaces"],
                      "Could you do it in place if the string were a mutable array of characters?"),
    "Valid Brackets": ("A stack of open brackets, popping and comparing on each closing bracket.",
                       "O(n): each character is pushed and popped at most once.", "O(n) in the worst case.",
                       ["Empty string", "Only closing brackets", "Unclosed brackets at the end"],
                       "How would you report the position of the first mismatched bracket?"),
}


@lru_cache(maxsize=1)
def demo() -> dict:
    data = yaml.safe_load((ROOT / "data" / "demo" / "example_interview.yaml").read_text(encoding="utf-8"))
    turns = [*data["turns"], *(t for h in data.get("history", []) for t in h["turns"])]
    for i, t in enumerate(turns):
        t["answer"] = " ".join(t["answer"].split())
        nxt = turns[i + 1] if i + 1 < len(turns) else None
        t["followup_turn"] = nxt if nxt and nxt.get("followup") else None
    skills = yaml.safe_load((ROOT / "data" / "skills.yaml").read_text(encoding="utf-8"))
    listed = [s for group in skills.values() if isinstance(group, list) for s in group if isinstance(s, dict) and "id" in s]
    return {"data": data, "turns": turns, "skill_ids": {s["name"].lower(): s["id"] for s in listed},
            "skill_names": {s["id"]: s["name"] for s in listed}}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _pick(seed: str, options: list[str]) -> str:
    return options[int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(options)]


def turn_for_answer(answer_text: str) -> dict | None:
    norm = _norm(answer_text)
    for t in [*demo()["turns"], *EXTRA.values(), GENERIC]:
        if _norm(t["answer"])[:80] in norm:
            return t
    return None


def answer_for(question_shown: str) -> dict:
    """The answer the capture specs type for the question on screen, and camera numbers for it."""
    shown = _norm(question_shown)
    for t in [*demo()["turns"], *EXTRA.values()]:
        if _norm(t["question"]) in shown:
            return {"answer": " ".join(t["answer"].split()), "signals": _signals(t)}
    return {"answer": GENERIC["answer"], "signals": _signals(GENERIC)}


def _signals(t: dict) -> dict:
    s = t.get("signals") or {}
    if s:
        return {k: s[k] for k in ("eye_contact_pct", "posture_score", "fidget_index") if k in s}
    level = t.get("level", 3)
    return {"eye_contact_pct": 40 + level * 8, "posture_score": 66 + level * 4, "fidget_index": 50 - level * 7}


def qgen(prompt: str) -> dict:
    skill_name = re.search(r"^Target skill: (.*)$", prompt, flags=re.M).group(1).strip()
    skill = demo()["skill_ids"].get(skill_name.lower(), skill_name.lower())
    asked = _norm(prompt.split("Questions already asked", 1)[-1].split("Example questions", 1)[0])
    first = "(this is the first question)" in prompt
    candidates = [t for t in demo()["turns"] if t["skill"] == skill and not t.get("followup")]
    if skill in EXTRA:
        candidates.append(EXTRA[skill])
    candidates.append(GENERIC)
    t = next((c for c in candidates if _norm(c["question"]) not in asked), GENERIC)
    resume = prompt.split("Resume lines about this skill:", 1)[-1].split("Questions already asked", 1)[0]
    grounding = t.get("grounding", "") if _norm(t.get("grounding", "")) in _norm(prompt) else ""
    if not grounding and "grounding" not in t and t.get("question_type") == "technical":
        # A technical question quotes the first few words of a line the app gave, as the real model does;
        # a behavioural one is not tied to a resume line.
        lines = [re.sub(r"^(- )?(\[[^\]]*\] )?", "", ln.strip()) for ln in resume.splitlines() if ln.strip()]
        lines = [ln for ln in lines if ln != "none"]
        grounding = " ".join(lines[0].split()[:6]) if lines else ""
    return {"ack": "" if first else _pick(t["question"], ACKS), "question": t["question"],
            "type": t.get("question_type", "technical"), "grounding": grounding}


def phrase(user: str) -> dict:
    q = re.search(r"Next question to ask: (.*)", user).group(1)
    prev = re.search(r"Previous answer \(may be empty\): (.*)", user)
    if not prev or not prev.group(1).strip():
        return {"say": q}
    return {"say": f"{_pick(q, ACKS)} {q}"}


def ack(user: str) -> str:
    return _pick(user, ACKS)


def quick_check(user: str) -> dict:
    t = turn_for_answer(user)
    if t and t.get("followup_turn"):
        return {"needs_followup": True, "reason": "The answer lists tools without a measurement.",
                "followup_question": t["followup_turn"]["question"]}
    return {"needs_followup": False, "reason": "", "followup_question": ""}


def judge(user: str) -> dict:
    names = re.findall(r"^- (\w+):", user, flags=re.M)
    answer = user.split("Candidate answer (transcript):", 1)[-1]
    t = turn_for_answer(answer)
    if t and "scores" in t:
        crit = []
        for n in names:
            score, evidence, reason = t["scores"].get(n, [3, "", "Adequate."])
            crit.append({"name": n, "score": score, "evidence": evidence, "reason": reason})
        return {"criteria": crit, "model_answer_hint": t["model_answer_hint"], "feedback": t["feedback"]}
    level = (t or GENERIC).get("level", 3)
    offsets = [1, 0, -1, 0, 0]
    crit = [{"name": n, "score": max(1, min(5, level + offsets[i % 5])), "evidence": "", "reason": "Adequate, with one concrete detail."}
            for i, n in enumerate(names)]
    return {"criteria": crit, "feedback": "A reasonable answer; give one number that shows the result.",
            "model_answer_hint": "State the situation in one sentence, then what you did, a measured result and what you would change."}


def coach(user: str) -> dict:
    asked = _norm(user)
    pool = [t for t in [*demo()["turns"], *EXTRA.values()] if not t.get("followup") and _norm(t["question"]) in asked]
    if not pool:
        r = demo()["data"]["report"]
        return {"summary": " ".join(r["summary"].split()), "strengths": r["strengths"][:2], "practice_next": r["practice_next"][:2]}

    def overall(t: dict) -> float:
        return sum(v[0] for v in t["scores"].values()) / len(t["scores"])

    ranked = sorted(pool, key=overall, reverse=True)
    best, worst = ranked[0], ranked[-1]
    summary = COACH.get(best["skill"], ("", ""))[0]
    if worst is not best:
        summary = f"{summary} {COACH.get(worst['skill'], ('', ''))[0]}".strip()
    strengths = [COACH[t["skill"]][1] for t in ranked[:2] if t["skill"] in COACH]
    practice = []
    for t in sorted(pool, key=overall)[:2]:
        low = min(t["scores"].items(), key=lambda kv: kv[1][0])[1]
        name = demo()["skill_names"].get(t["skill"], t["skill"])
        practice.append({"skill": name, "why": low[2], "how": t["model_answer_hint"].split(". ")[0].rstrip(".") + "."})
    return {"summary": summary, "strengths": strengths, "practice_next": practice}


def coding_review(user: str) -> dict:
    m = re.search(r"^Problem: (.*?) \(", user, flags=re.M)
    approach, time_c, space_c, edges, follow = CODING.get(m.group(1) if m else "", (
        "A direct approach that handles the examples.", "O(n), one pass.", "O(n).", ["Empty input"],
        "How would you test this on very large input?"))
    return {"approach": approach, "time_complexity": time_c, "space_complexity": space_c, "edge_cases": edges,
            "follow_up": follow, "scores": {"approach": 4, "complexity": 4, "clarity": 4}}


def reply(system: str, user: str, first_user: str) -> dict | None:
    """The demo reply for one chat request, or None to use the test reply."""
    if "needs a follow-up" in system:
        return quick_check(user)
    if "Write what you say next" in system:
        return phrase(user)
    if "assessor" in system:
        return judge(user)
    if "You write interview questions" in system:
        return qgen(first_user)
    if "reviewing a candidate's solution" in system:
        return coding_review(user)
    if "coach" in system:
        return coach(user)
    return None
