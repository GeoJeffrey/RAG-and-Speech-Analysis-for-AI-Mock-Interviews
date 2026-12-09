"""The coding question inside a live interview: the pure, testable parts.

Nothing here touches the database, the network or a model. It decides which problem to ask, how long the
candidate gets, what the interviewer says at each moment (all scripted, so it is instant and always
the same shape), whether a message is a clarifying question, and whether the interviewer's reply gives
the solution away (it must not).
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any, Sequence

MAX_HINTS = 2
LEVEL_DIFFICULTIES = {"fresher": ("easy", "easy", "medium"), "junior": ("easy", "medium"),
                      "mid": ("medium",), "senior": ("medium", "hard")}
DEFAULT_MINUTES = {"easy": 15, "medium": 20, "hard": 25}


# ── which problem, and for how long ─────────────────────────────────────────
def level_for(user_level: str | None, resume_text: str = "") -> str:
    """fresher | junior | mid | senior, from the profile and from years of experience in the resume."""
    level = (user_level or "fresher").strip().lower()
    years = [int(m) for m in re.findall(r"(\d{1,2})\+?\s*(?:years|yrs)", resume_text or "", re.I)]
    top = max(years, default=0)
    if top >= 6:
        return "senior"
    if top >= 3:
        return "mid"
    if top >= 1 and level == "fresher":
        return "junior"
    return level if level in LEVEL_DIFFICULTIES else "fresher"


def pick_problem(problems: dict[str, dict[str, Any]], *, level: str, skill_text: str, recent_ids: Sequence[str],
                 seed: str) -> dict[str, Any]:
    """Fresher: easy (sometimes easy-medium). 3+ years: medium. Never one the user had in their last sessions
    (unless the pool is too small). Problems whose topic is named in the resume/JD come first."""
    wanted = LEVEL_DIFFICULTIES.get(level, LEVEL_DIFFICULTIES["fresher"])
    rng = random.Random(seed)
    difficulty = rng.choice(wanted)
    pool = [p for p in problems.values() if p["difficulty"] == difficulty] or list(problems.values())
    fresh = [p for p in pool if p["id"] not in set(recent_ids)] or \
            [p for p in problems.values() if p["id"] not in set(recent_ids)] or pool
    text = (skill_text or "").lower()
    matching = [p for p in fresh if p.get("topic", "").lower() in text]
    return rng.choice(matching or sorted(fresh, key=lambda p: p["id"]))


def time_limit_s(difficulty: str, minutes: dict[str, int] | None = None, override_s: int = 0) -> int:
    """Seconds allowed: by difficulty (settings), or a global override used to try the flow quickly."""
    if override_s and override_s > 0:
        return int(override_s)
    return int((minutes or DEFAULT_MINUTES).get(difficulty, 20)) * 60


def coding_after(round_type: str, max_questions: int) -> int:
    """After how many spoken main questions the coding problem comes in (at least one question first, at least
    one left after it): technical after 2, mixed mid-interview, panel after 2 (the technical lead asks it)."""
    if round_type == "mixed":
        n = max_questions // 2
    else:
        n = 2
    return max(1, min(n, max_questions - 1))


# ── what the interviewer says ───────────────────────────────────────────────
def duration_words(seconds: int) -> str:
    if seconds >= 90:
        return f"{round(seconds / 60)} minutes"
    if seconds >= 55:
        return "1 minute"
    return f"{seconds} seconds"


def intro_text(seconds: int) -> str:
    return (f"Let's do a short coding problem. You have {duration_words(seconds)}. I'll put it on the screen. "
            "Feel free to talk me through your approach, and ask me if anything is unclear.")


def time_checks(limit_s: int) -> list[tuple[str, int]]:
    """(name, seconds from the start) for the spoken time checks: halfway, and two minutes before the end.
    A check that would land too close to another one (or to the start) is left out."""
    checks: list[tuple[str, int]] = []
    if limit_s >= 40:
        checks.append(("half", limit_s // 2))
    if limit_s - 120 > limit_s // 2 + 20:
        checks.append(("two_minutes", limit_s - 120))
    return checks


def time_check_text(name: str, limit_s: int) -> str:
    if name == "two_minutes":
        return "Two minutes left; start wrapping up."
    left = limit_s - limit_s // 2
    if left >= 90:
        return f"About {round(left / 60)} minutes left."
    if left >= 55:
        return "About a minute left."
    return f"About {max(5, round(left / 5) * 5)} seconds left."


SILENCE_PROMPT = "Want to talk me through what you're thinking?"
TIMES_UP = "Time's up, let's look at what you have."
SUBMITTED = "Thanks, let's look at what you have."
LEFT_ROOM = "Looks like you stepped away; I've saved what you had."
MOVE_ON = "Thanks. Let's move on."
HINT_LIMIT_TEXT = "I've already given you two hints, so I can't give another. Talk me through what you have so far."


def silent_for(now_s: float, last_activity_s: float, prompted_s: float | None, threshold_s: float = 180.0) -> bool:
    """True when the candidate has neither typed, run, spoken nor asked anything for threshold_s and has not
    been prompted since (one gentle prompt per quiet stretch)."""
    quiet = now_s - last_activity_s
    if quiet < threshold_s:
        return False
    return prompted_s is None or prompted_s < last_activity_s


# ── is this a question for the interviewer, or thinking aloud? ──────────────
_QUESTION_START = re.compile(
    r"^(can|could|may|do|does|did|is|are|am|will|would|should|what|what's|whats|which|how|why|when|where|who|"
    r"can i|do i|should i|is it|are there|what if|any|so can|and can)\b", re.I)


def is_clarifying_question(text: str) -> bool:
    """A spoken or typed line addressed to the interviewer (a question), as opposed to thinking aloud."""
    t = " ".join((text or "").split())
    if not t:
        return False
    if t.endswith("?"):
        return True
    return bool(_QUESTION_START.match(t)) and len(t.split()) <= 25


# ── an interviewer reply must never hand over the solution ──────────────────
_CODE = re.compile(r"```|`[^`]{2,}`|\bdef \w+\(|\bfunction \w+\(|=>|\breturn\b[^.\n]{0,40};|(?m:^\s*return\b\s+\S)|\bfor \w+ in\b|\bwhile \(|\w+\[\w*\]\s*=|[{};]{2,}")
_GIVES_AWAY = re.compile(
    r"\b(the (solution|answer) is|you (should|could|can|need to|have to|must) (use|try|store|keep|build|sort|loop|iterate|"
    r"maintain|create|apply|do)|try using|use a (hash|dict|stack|queue|heap|set|map|two|sliding|binary|dynamic|dp|bfs|dfs)|"
    r"(hash ?map|dictionary|two pointers?|sliding window|dynamic programming|memoi[sz]ation|binary search|"
    r"breadth-first|depth-first|bfs|dfs)\b.{0,30}\b(will|would|works|is the way|is best)|time complexity of o\()", re.I)


def leaks_solution(reply: str, problem: dict[str, Any] | None = None) -> str | None:
    """Why this reply gives away code or the algorithm, or None. Used on clarifications; hints are checked for code
    only (a hint may point in a direction, but never with code)."""
    text = reply or ""
    if _CODE.search(text):
        return "it contains code"
    if _GIVES_AWAY.search(text):
        return "it names the algorithm or tells the candidate what to do"
    topic = (problem or {}).get("topic", "")
    if topic and re.search(rf"\b{re.escape(topic)}\b", text, re.I):
        return "it names the problem's technique"
    return None


def hint_has_code(reply: str) -> str | None:
    return "it contains code" if _CODE.search(reply or "") else None


def clean_reply(text: str, max_words: int = 70) -> str:
    """A short plain spoken reply: no markdown, no quotes around it, trimmed to whole sentences."""
    t = re.sub(r"[*_#>`]+", "", text or "")
    t = " ".join(t.split()).strip(' "')
    words = t.split()
    if len(words) > max_words:
        t = " ".join(words[:max_words])
        cut = max(t.rfind(". "), t.rfind("? "), t.rfind("! "))
        t = t[: cut + 1] if cut > 20 else t.rstrip(",;:") + "."
    return t


# ── the spoken review ───────────────────────────────────────────────────────
def spoken_review(review: dict[str, Any], *, passed: int | None, total: int | None, run_status: str) -> str:
    """What the interviewer says after the code is run: what works, the approach, complexity, one thing to improve."""
    parts: list[str] = []
    if total:
        if run_status == "compile_error":
            parts.append("Your code did not run, so none of the tests passed.")
        elif passed == total:
            parts.append(f"All {total} tests pass.")
        else:
            parts.append(f"{passed} of {total} tests pass.")
    for key in ("works", "approach"):
        if review.get(key):
            parts.append(str(review[key]).strip())
    time_c, space_c = review.get("time_complexity"), review.get("space_complexity")
    if time_c and space_c:
        parts.append(f"Time complexity: {str(time_c).strip().rstrip('.')}. Space: {str(space_c).strip().rstrip('.')}.")
    if review.get("improve"):
        parts.append(f"One thing to improve: {str(review['improve']).strip()}")
    return " ".join(p if p.endswith((".", "?", "!")) else p + "." for p in parts)


@dataclass(frozen=True)
class Timing:
    """Where an attempt stands against its server-side deadline."""
    limit_s: int
    elapsed_s: float

    @property
    def remaining_s(self) -> int:
        return max(0, int(round(self.limit_s - self.elapsed_s)))

    @property
    def expired(self) -> bool:
        return self.elapsed_s >= self.limit_s


__all__ = ["DEFAULT_MINUTES", "HINT_LIMIT_TEXT", "LEFT_ROOM", "MAX_HINTS", "MOVE_ON", "SILENCE_PROMPT", "SUBMITTED",
           "TIMES_UP", "Timing", "clean_reply", "coding_after", "hint_has_code", "intro_text",
           "is_clarifying_question", "leaks_solution", "level_for", "pick_problem", "silent_for", "spoken_review",
           "time_check_text", "time_checks", "time_limit_s"]
