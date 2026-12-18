"""Job description fixtures for T07 (and the job-structuring tests that follow)."""

from html import escape

JOB_AI_ENGINEER = """AI Engineer (Mid-Level) - Applied LLM Platform

About the role
We are hiring an AI Engineer to design, build and operate production services that use large
language models. You will work with product managers and backend engineers to ship reliable,
measurable AI features to customers.

Responsibilities
- Build and maintain Python services (FastAPI) that call LLM APIs with structured outputs and retries.
- Design retrieval-augmented generation pipelines with PostgreSQL and pgvector.
- Write evaluation suites that measure accuracy, latency and cost before every release.
- Own observability for AI features: tracing, structured logs, dashboards and alerts.
- Review code and mentor junior engineers on testing and prompt design.
- Reduce cost per request by choosing the right model for each step and caching repeated work.
- Work with the security team on prompt-injection defences, data retention and access controls.
- Take part in a fair on-call rotation for the services you build (about one week in eight).
- Document system behaviour so support and sales colleagues can explain it to customers.

Requirements
- 3+ years of professional Python experience.
- Hands-on experience with LLM APIs (OpenAI, Gemini or similar) in production.
- Strong SQL skills and experience with PostgreSQL.
- Experience with Docker and CI/CD pipelines (GitHub Actions or similar).
- Good written English; you will write design documents.

Nice to have
- Experience with LangGraph or other agent orchestration frameworks.
- Knowledge of Kubernetes and Terraform.
- Experience with Arabic or Hebrew text processing.

How we work
The AI platform team has six engineers and one product manager. We plan in two-week cycles, write short
design documents before large changes and keep production quality visible on shared dashboards. Every
feature ships behind a flag with an evaluation report, and we run blameless reviews after incidents.

Interview process
A 30-minute call with the hiring manager, a take-home exercise of about three hours (paid), a technical
discussion of your solution with two engineers, and a final conversation about collaboration and growth.

What we offer
Hybrid work from our Amman office, a learning budget, private health insurance and a team that values
careful engineering over hype. We review every application and reply within ten working days.
"""

NICE_TO_HAVE_ONLY = """Frontend Developer

We are a small studio building accessible websites for non-profit organisations. The team is remote-first
and works in short, calm iterations with a lot of pairing and code review.

Nice to have
- Experience with React and TypeScript.
- Familiarity with accessibility standards (WCAG 2.2) and screen reader testing.
- Some experience with design tools such as Figma.
- Interest in performance budgets and Core Web Vitals.

Apply with a short note about a project you are proud of and a link to code we can read.
"""

NEWS_ARTICLE = """City council approves new bicycle lanes in the old town

The city council voted on Tuesday to approve a network of protected bicycle lanes across the old town.
The plan, which was debated for more than two years, will add twelve kilometres of lanes and close two
streets to car traffic on weekends. Supporters said the change would reduce congestion and improve air
quality, while shop owners raised concerns about deliveries. Construction is expected to begin in spring.
"""


def job_page(body_text: str = JOB_AI_ENGINEER, *, title: str = "AI Engineer - Careers") -> str:
    """A normal careers page: navigation, cookie banner and footer around the job text."""
    paragraphs = "\n".join(f"<p>{escape(line)}</p>" for line in body_text.splitlines() if line.strip())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>
<style>body {{ font-family: sans-serif; }}</style>
<script>window.analytics = {{ track: function () {{ return "TRACKING-SCRIPT-TEXT"; }} }};</script>
</head><body>
<header><nav><a href="/">Home</a> <a href="/about">About us</a> <a href="/careers">Careers</a>
<a href="/blog">Blog</a> <a href="/contact">Contact</a></nav></header>
<main><article><h1>{escape(title)}</h1>
{paragraphs}
</article></main>
<footer><p>NAV-FOOTER-MARKER Copyright 2026 Example Ltd. All rights reserved.</p>
<a href="/privacy">Privacy policy</a> <a href="/cookies">Cookie settings</a></footer>
</body></html>"""


LOGIN_WALL_PAGE = """<!doctype html><html><head><title>Sign in</title></head><body>
<main><h1>Sign in to view this job</h1>
<form method="post" action="/login">
<label>Email <input type="email" name="email"></label>
<label>Password <input type="password" name="password"></label>
<button type="submit">Sign in</button></form>
<p>You need an account to see job details. Create a free account in less than a minute and get
personalised job alerts, saved searches and one-click applications for thousands of roles.</p>
</main></body></html>"""

JS_ONLY_PAGE = """<!doctype html><html><head><title>Job</title></head><body>
<div id="root"></div>
<script>
const job = {"title": "AI Engineer", "body": "%s"};
document.getElementById("root").innerText = job.body;
</script></body></html>""" % ("Python LLM FastAPI PostgreSQL " * 40)
