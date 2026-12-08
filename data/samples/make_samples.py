"""Build the sample resumes and job descriptions in data/samples/ as PDFs.

Every person, company and detail here is FICTIONAL, written for trying the app; each PDF
says so in its first line. Regenerate with:

    python data/samples/make_samples.py
"""
from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

HERE = Path(__file__).resolve().parent
NOTICE = "FICTIONAL SAMPLE for trying the AI Mock Interview app. Not a real person or company."

RESUMES = {
    "resume_backend_engineer": ("Priya Raman (fictional)", "Backend Engineer, 3 years", [
        ("Contact", ["priya.raman@example.com | Bengaluru (fictional)"]),
        ("Summary", ["Backend engineer who builds Python APIs and data pipelines. Likes measuring "
                     "before optimising and writing the runbook before the incident."]),
        ("Skills", ["Python, FastAPI, Django, PostgreSQL, Redis, Docker, AWS (EC2, S3, RDS), "
                    "REST API design, pytest, GitHub Actions, basic Kubernetes"]),
        ("Experience", [
            "Software Engineer, Lumen Freight (fictional), 2023 - present",
            "- Built a FastAPI service for shipment tracking used by 40 internal teams.",
            "- Cut p95 latency of the quotes API from 900 ms to 250 ms with query tuning and Redis caching.",
            "- Moved nightly batch jobs to a queue (Celery) so a failed job retries instead of paging on-call.",
            "Junior Developer, Kettle Labs (fictional), 2022 - 2023",
            "- Wrote Django admin tools and the first automated test suite (from 0 to 70% coverage).",
        ]),
        ("Education", ["B.Tech Computer Science, 2022"]),
    ]),
    "resume_data_analyst": ("Daniel Okafor (fictional)", "Data Analyst, fresher", [
        ("Contact", ["daniel.okafor@example.com | Lagos (fictional)"]),
        ("Summary", ["Recent statistics graduate who enjoys turning messy spreadsheets into clear "
                     "dashboards and decisions."]),
        ("Skills", ["SQL (joins, window functions), Python (pandas, matplotlib), Excel, Power BI, "
                    "A/B test basics, data cleaning"]),
        ("Projects", [
            "Bus delay dashboard: cleaned 2 years of open transit data and built a Power BI report "
            "showing the 10 worst routes; presented it to a student council.",
            "Survey analysis: compared satisfaction between two campus canteens with a t-test and "
            "explained the limits of a small sample.",
        ]),
        ("Internship", ["Data Intern, Greenfield Retail (fictional), 3 months: weekly sales report "
                        "in SQL that replaced a manual Excel process."]),
        ("Education", ["B.Sc. Statistics, 2026"]),
    ]),
    "resume_frontend_developer": ("Mei Lin (fictional)", "Frontend Developer, 2 years", [
        ("Contact", ["mei.lin@example.com | Singapore (fictional)"]),
        ("Summary", ["Frontend developer focused on accessible, fast React interfaces."]),
        ("Skills", ["TypeScript, React, Next.js, CSS, accessibility (WCAG 2.1), Jest, Playwright, "
                    "REST and GraphQL clients, Figma handoff"]),
        ("Experience", [
            "Frontend Developer, Orbit Health (fictional), 2024 - present",
            "- Rebuilt the appointment booking flow in Next.js; booking completion rose from 61% to 74%.",
            "- Added keyboard navigation and screen-reader labels after an accessibility audit.",
            "- Set up Playwright tests that run on every pull request.",
        ]),
        ("Education", ["Diploma in Information Technology, 2024"]),
    ]),
}

JDS = {
    "jd_backend_engineer": ("Backend Engineer (fictional job description)", "Northwind Logistics (fictional)", [
        ("About the role", ["You will build and run the Python services behind our delivery platform."]),
        ("Requirements", ["3+ years of Python in production", "REST API design and versioning",
                          "SQL and PostgreSQL performance tuning", "System design for services with "
                          "queues and caches", "Docker; cloud experience (AWS or GCP)"]),
        ("Nice to have", ["Kubernetes", "Observability (Prometheus, Grafana)", "Event-driven systems (Kafka)"]),
        ("How we work", ["Small teams, on-call shared fairly, blameless post-mortems."]),
    ]),
    "jd_data_analyst": ("Junior Data Analyst (fictional job description)", "Bright Basket Groceries (fictional)", [
        ("About the role", ["Help store and marketing teams understand sales and customers."]),
        ("Requirements", ["Strong SQL", "Python or R for analysis", "Dashboards in Power BI or Tableau",
                          "Clear written communication with non-technical colleagues"]),
        ("Nice to have", ["A/B testing", "Basic statistics (confidence intervals, significance)"]),
    ]),
    "jd_frontend_developer": ("Frontend Developer (fictional job description)", "Pixel Harbour Studio (fictional)", [
        ("About the role", ["Build the web app our customers use every day."]),
        ("Requirements", ["React and TypeScript", "Accessibility (WCAG)", "Testing (unit and end-to-end)",
                          "Performance: Core Web Vitals", "Working from designs in Figma"]),
        ("Nice to have", ["Next.js", "Design systems", "GraphQL"]),
    ]),
}


def _pdf(title: str, subtitle: str, sections: list[tuple[str, list[str]]], bullets: bool) -> FPDF:
    pdf = FPDF(format="A4")
    pdf.set_margins(18, 16, 18)
    pdf.add_page()
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(150, 30, 30)
    pdf.multi_cell(0, 4, NOTICE, new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 18)
    pdf.multi_cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 11)
    pdf.multi_cell(0, 6, subtitle, new_x="LMARGIN", new_y="NEXT")
    for heading, lines in sections:
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 12)
        pdf.multi_cell(0, 7, heading, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        for line in lines:
            pdf.multi_cell(0, 5, f"- {line}" if bullets else line, new_x="LMARGIN", new_y="NEXT")
    return pdf


def main() -> None:
    for name, (person, headline, sections) in RESUMES.items():
        _pdf(person, headline, sections, bullets=False).output(str(HERE / f"{name}.pdf"))
    for name, (title, company, sections) in JDS.items():
        _pdf(title, company, sections, bullets=True).output(str(HERE / f"{name}.pdf"))
    print(f"wrote {len(RESUMES) + len(JDS)} PDFs to {HERE}")


if __name__ == "__main__":
    main()
