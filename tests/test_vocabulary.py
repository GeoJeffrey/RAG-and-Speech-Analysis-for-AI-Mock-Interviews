"""Domain hotwords for faster-whisper (core/speech/vocabulary.py)."""
from core.speech.vocabulary import MAX_CHARS, MAX_TERMS, build_hotwords, hotword_string

RESUME = """# Asha Kumar
## Skills
Python, FastAPI, PostgreSQL, Docker, React, Kubernetes
## Experience
Built a REST API in FastAPI serving 5,000 users; added Redis caching that cut latency by 40%.
"""
JD = """Backend Engineer
Requirements: Python, REST APIs, SQL, system design, GitHub Actions.
Nice to have: AWS.
Good communication."""


def test_hotwords_come_from_the_resume_and_jd_as_written():
    terms = build_hotwords(RESUME, JD)
    for term in ("FastAPI", "PostgreSQL", "Kubernetes", "GitHub Actions", "AWS", "Python"):
        assert term in terms, term
    assert terms.index("REST APIs") < terms.index("Kubernetes")       # job description first
    assert len({t.lower() for t in terms}) == len(terms)              # no duplicates
    assert all(len(t) >= 3 for t in terms)                            # "py", "ts" left out
    assert "Asha" not in terms and "communication" not in [t.lower() for t in terms]


def test_hotwords_are_capped():
    big_jd = "\n".join(["Python, Java, JavaScript, TypeScript, C++, golang, SQL, PostgreSQL, MySQL",
                        "Docker, Kubernetes, Terraform, Jenkins, GitHub Actions, AWS, Azure, GCP",
                        "React, Next.js, Angular, Vue, Django, Flask, FastAPI, Spring Boot, Node.js",
                        "pytest, JUnit, Jest, Selenium, MongoDB, microservices, load balancing"])
    terms = build_hotwords(RESUME, big_jd)
    assert len(terms) <= MAX_TERMS and len(hotword_string(terms)) <= MAX_CHARS
    assert len(build_hotwords(RESUME, big_jd, max_terms=5)) == 5
    assert len(hotword_string(build_hotwords(RESUME, big_jd, max_chars=40))) <= 40


def test_no_documents_no_hotwords():
    assert build_hotwords(None, None) == [] and hotword_string([]) is None
