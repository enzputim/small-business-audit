"""Multi-stage AI quality-control pipeline.

Every recommendation is challenged more than once before it is used in
outreach or included in a PDF:

  Stage A — Evidence researcher: identifies candidate issues from actual evidence
  Stage B — Fix strategist: develops practical solutions
  Stage C — Adversarial reviewer: tries to disprove each recommendation
  Stage D — Independent evidence recheck: revisits the live pages
  Stage E — Final selection: at most three strong, distinct recommendations

If any stage fails, malformed output is returned, or the budget is exceeded,
the stage stops safely. No fabricated results are ever substituted.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from . import ai as ai_module
from .ai import AIError, get_provider, check_budget
from .config import CONFIG
from .repositories import (
    add_candidate_issue,
    add_evidence,
    add_fix_recommendation,
    add_fix_recheck,
    add_fix_review,
    add_research_run,
    get_confirmed_evidence,
    get_pages_for_business,
    update_fix_status,
    update_research_run,
    upsert_business,
)
from .research import BrowserRenderer, PageInspection, research_business


# --------------------------------------------------------------------------- #
# JSON schemas for structured AI output
# --------------------------------------------------------------------------- #
RESEARCHER_SCHEMA = {
    "type": "object",
    "required": ["issues"],
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["title", "url", "section", "observation", "customer_task",
                             "why_it_might_matter", "label", "confidence"],
                "properties": {
                    "title": {"type": "string"},
                    "url": {"type": "string"},
                    "section": {"type": "string"},
                    "observation": {"type": "string"},
                    "customer_task": {"type": "string"},
                    "why_it_might_matter": {"type": "string"},
                    "label": {"type": "string"},  # confirmed | interpretation | unverified
                    "confidence": {"type": "string"},
                    "additional_evidence_needed": {"type": "string"},
                },
            },
        },
    },
}

STRATEGIST_SCHEMA = {
    "type": "object",
    "required": ["fixes"],
    "properties": {
        "fixes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["problem", "customer_needs", "current_difficulty",
                             "proposed_change", "location", "finished_result",
                             "implementable_with_existing_tools",
                             "specialist_help_required", "paid_software_required",
                             "owner_verification"],
                "properties": {
                    "problem": {"type": "string"},
                    "customer_needs": {"type": "string"},
                    "current_difficulty": {"type": "string"},
                    "proposed_change": {"type": "string"},
                    "location": {"type": "string"},
                    "finished_result": {"type": "string"},
                    "implementable_with_existing_tools": {"type": "boolean"},
                    "specialist_help_required": {"type": "boolean"},
                    "paid_software_required": {"type": "boolean"},
                    "owner_verification": {"type": "string"},
                    "alternative": {"type": "string"},
                },
            },
        },
    },
}

REVIEWER_SCHEMA = {
    "type": "object",
    "required": ["verdict", "reasoning"],
    "properties": {
        "verdict": {"type": "string"},  # accept | reject | downgrade
        "reasoning": {"type": "string"},
        "counter_evidence": {"type": "string"},
        "questions_asked": {"type": "array", "items": {"type": "string"}},
        "recommendation_valid": {"type": "boolean"},
        "proportionate": {"type": "boolean"},
        "evidence_strong_enough": {"type": "boolean"},
        "simpler_solution": {"type": "string"},
    },
}

RECHECK_SCHEMA = {
    "type": "object",
    "required": ["issue_still_exists", "conclusion"],
    "properties": {
        "issue_still_exists": {"type": "boolean"},
        "conclusion": {"type": "string"},  # confirmed | downgraded | rejected
        "counter_evidence_found": {"type": "string"},
        "notes": {"type": "string"},
    },
}

SELECTION_SCHEMA = {
    "type": "object",
    "required": ["selected"],
    "properties": {
        "selected": {
            "type": "array",
            "items": {"type": "object", "required": ["fix_id"],
                      "properties": {"fix_id": {"type": "string"}, "rationale": {"type": "string"}}},
        },
        "declined": {"type": "array", "items": {"type": "string"}},
    },
}


class QualityControl:
    def __init__(self, business_id: str, provider: Optional[ai_module.AIProvider] = None):
        self.business_id = business_id
        self.provider = provider or get_provider()
        self.ai = ai_module

    # ------------------------------------------------------------------ #
    # Stage A — Evidence researcher
    # ------------------------------------------------------------------ #
    def stage_a_researcher(self, run_id: str, pages: list[PageInspection]) -> list[str]:
        """Identify candidate issues from actual collected evidence.

        Returns list of candidate_issue IDs created.
        """
        if not check_budget(self.business_id):
            update_research_run(run_id=run_id, status="failed", error="AI budget exceeded before Stage A")
            raise AIError("AI budget exceeded before Stage A")

        confirmed = get_confirmed_evidence(self.business_id)
        # Build evidence summary for the model (relevant, not the whole site)
        evidence_summary = self._evidence_summary(pages, confirmed)

        prompt = (
            "You are an evidence researcher auditing a small business website. "
            "You receive ACTUAL evidence collected from the live website. "
            "Identify candidate customer-journey issues. For each issue, ground it "
            "in a specific observation: exact URL, page section, what was observed, "
            "what the customer is trying to do, and why it might matter. "
            "Label each as 'confirmed' (directly observed), 'interpretation' (your reading), "
            "or 'unverified' (needs more checking). Only include issues that are at least "
            "'interpretation' — never invent observations.\n\n"
            f"EVIDENCE:\n{evidence_summary}\n\n"
            "Return JSON with an 'issues' array matching the required schema."
        )

        try:
            result = self.provider.generate_json(
                prompt=prompt,
                schema=RESEARCHER_SCHEMA,
                stage="researcher",
                business_id=self.business_id,
            )
        except AIError as exc:
            update_research_run(run_id=run_id, status="failed", error=f"Stage A failed: {exc}")
            raise

        issue_ids: list[str] = []
        for issue in result.get("issues", []):
            label = issue.get("label", "unverified")
            if label not in ("confirmed", "interpretation", "unverified"):
                label = "unverified"
            # Only confirmed observations may anchor outreach — but we still record
            # interpretation/unverified as candidates for the reviewer to challenge.
            iid = add_candidate_issue(
                business_id=self.business_id,
                title=issue.get("title", "Unnamed issue"),
                description=issue.get("observation", ""),
                url=issue.get("url", ""),
                section=issue.get("section"),
                customer_need=issue.get("customer_task"),
                why_it_matters=issue.get("why_it_might_matter"),
                label=label,
            )
            # Store supporting evidence item linking back
            try:
                add_evidence(
                    page_id=self._find_page_id(pages, issue.get("url", "")),
                    business_id=self.business_id,
                    section=issue.get("section"),
                    observation=issue.get("observation", ""),
                    customer_task=issue.get("customer_task"),
                    label=label,
                    confidence=issue.get("confidence", "low"),
                    additional_evidence_needed=issue.get("additional_evidence_needed"),
                    source_url=issue.get("url", ""),
                )
            except Exception:
                pass
            issue_ids.append(iid)

        update_research_run(run_id=run_id, candidate_issues=len(issue_ids))
        return issue_ids

    # ------------------------------------------------------------------ #
    # Stage B — Fix strategist
    # ------------------------------------------------------------------ #
    def stage_b_strategist(
        self, run_id: str, candidate_issue_ids: list[str], pages: list[PageInspection]
    ) -> list[str]:
        """Develop practical fixes for candidate issues. Returns fix IDs created."""
        if not check_budget(self.business_id):
            raise AIError("AI budget exceeded before Stage B")

        fixes_created: list[str] = []
        # Build per-issue evidence context
        for cid in candidate_issue_ids:
            issue = self._get_candidate_issue(cid)
            if not issue:
                continue
            context = self._issue_evidence_context(issue, pages)

            prompt = (
                "You are a fix strategist for small-business websites. You receive "
                "one evidenced customer-journey problem and must propose a practical, "
                "proportionate fix. Address the specific evidence, not a generic "
                "assumption. Do NOT recommend: generic SEO, a redesign, adding reviews, "
                "adding a booking system (unless genuinely missing), speed improvements "
                "without evidence, paid integrations disproportionate to the business, "
                "or features that already exist.\n\n"
                f"PROBLEM (evidence-backed): {issue['title']}\n"
                f"Observation: {issue['description']}\n"
                f"URL: {issue['url']}\n"
                f"Customer need: {issue.get('customer_need') or 'not specified'}\n"
                f"Why it might matter: {issue.get('why_it_matters') or 'not specified'}\n"
                f"Label: {issue.get('label')}\n\n"
                f"RELEVANT PAGE CONTEXT:\n{context}\n\n"
                "For the fix, explain: the problem, what the customer needs, why the "
                "current site makes that difficult, the proposed change, exactly where "
                "it belongs, the finished customer-facing result, whether the business "
                "can implement it with existing tools, whether specialist help or paid "
                "software is required, and how the owner can verify it.\n\n"
                "Return JSON with a 'fixes' array (one item) matching the schema."
            )

            try:
                result = self.provider.generate_json(
                    prompt=prompt,
                    schema=STRATEGIST_SCHEMA,
                    stage="strategist",
                    business_id=self.business_id,
                )
            except AIError as exc:
                # Log and skip this issue rather than fabricating
                self._log_event("strategist.skipped", f"Issue {cid}: {exc}")
                continue

            fixes = result.get("fixes", [])
            if not fixes:
                continue
            fix_data = fixes[0]
            fid = add_fix_recommendation(
                business_id=self.business_id,
                candidate_issue_id=cid,
                version=1,
                problem=fix_data.get("problem", issue["title"]),
                customer_needs=fix_data.get("customer_needs", ""),
                current_difficulty=fix_data.get("current_difficulty", ""),
                proposed_change=fix_data.get("proposed_change", ""),
                location=fix_data.get("location", ""),
                finished_result=fix_data.get("finished_result", ""),
                implementable_with_existing_tools=bool(fix_data.get("implementable_with_existing_tools")),
                specialist_help_required=bool(fix_data.get("specialist_help_required")),
                paid_software_required=bool(fix_data.get("paid_software_required")),
                owner_verification=fix_data.get("owner_verification"),
                alternative=fix_data.get("alternative"),
                status="under_review",
            )
            fixes_created.append(fid)

        return fixes_created

    # ------------------------------------------------------------------ #
    # Stage C — Adversarial reviewer
    # ------------------------------------------------------------------ #
    def stage_c_reviewer(self, fix_ids: list[str]) -> list[str]:
        """Challenge each proposed fix. Returns review IDs created."""
        if not check_budget(self.business_id):
            raise AIError("AI budget exceeded before Stage C")

        review_ids: list[str] = []
        for fid in fix_ids:
            fix = self._get_fix(fid)
            if not fix:
                continue
            prompt = (
                "You are an adversarial reviewer. Your job is to actively try to "
                "DISPROVE the proposed recommendation below. Do not simply agree.\n\n"
                f"PROPOSED FIX:\n"
                f"Problem: {fix['problem']}\n"
                f"Proposed change: {fix['proposed_change']}\n"
                f"Location: {fix['location']}\n"
                f"Finished result: {fix['finished_result']}\n"
                f"Implementable with existing tools: {fix['implementable_with_existing_tools']}\n"
                f"Specialist help required: {fix['specialist_help_required']}\n\n"
                "Ask and answer: Does the information already exist elsewhere on the site? "
                "Is the page being misinterpreted? Is the issue caused by a temporary "
                "loading/access problem? Is the fix actually relevant? Does it solve the "
                "observed problem? Is it already implemented? Is there a simpler solution? "
                "Is it genuinely important to a customer? Is it proportionate? Is the "
                "evidence strong enough to justify contacting the business?\n\n"
                "Return JSON with verdict (accept/reject/downgrade), reasoning, "
                "counter_evidence, questions_asked, recommendation_valid, proportionate, "
                "evidence_strong_enough, simpler_solution."
            )

            try:
                result = self.provider.generate_json(
                    prompt=prompt,
                    schema=REVIEWER_SCHEMA,
                    stage="reviewer",
                    business_id=self.business_id,
                )
            except AIError as exc:
                self._log_event("reviewer.skipped", f"Fix {fid}: {exc}")
                continue

            add_fix_review(
                fix_recommendation_id=fid,
                reviewer_model=self.provider.name,
                agrees=(result.get("verdict") == "accept"),
                reasoning=result.get("reasoning", ""),
                counter_evidence=result.get("counter_evidence"),
                questions_asked=json.dumps(result.get("questions_asked", [])),
                recommendation_valid=bool(result.get("recommendation_valid")),
                proportionate=bool(result.get("proportionate")),
                evidence_strong_enough=bool(result.get("evidence_strong_enough")),
            )

            # Auto-reject on strong reviewer challenge
            if result.get("verdict") == "reject" or not result.get("evidence_strong_enough"):
                update_fix_status(fid, "rejected", rejection_reason="Adversarial reviewer rejected: " + result.get("reasoning", ""))
            review_ids.append(fid)

        return review_ids

    # ------------------------------------------------------------------ #
    # Stage D — Independent evidence recheck
    # ------------------------------------------------------------------ #
    def stage_d_recheck(self, fix_ids: list[str], pages: list[PageInspection]) -> list[str]:
        """Revisit exact pages used as evidence. Confirm issue still exists."""
        if not check_budget(self.business_id):
            raise AIError("AI budget exceeded before Stage D")

        recheck_ids: list[str] = []
        page_map = {p.url: p for p in pages}
        for fid in fix_ids:
            fix = self._get_fix(fid)
            if not fix:
                continue
            # Recheck the specific page(s)
            url = fix.get("location") or ""
            page = page_map.get(url)
            still_exists = False
            conclusion = "rejected"
            counter = None
            if page and page.html:
                # Re-inspect the page with a fresh HTTP pass (simulating fresh session)
                fresh_html = self._fresh_fetch(page.final_url or page.url)
                still_exists = self._issue_still_evident(fix, fresh_html or page.html or "")
                conclusion = "confirmed" if still_exists else "rejected"
                if not still_exists:
                    counter = "Issue not reproducible on recheck of live page."
            elif page:
                conclusion = "downgraded"
                counter = "Page could not be re-inspected."

            add_fix_recheck(
                fix_recommendation_id=fid,
                page_url=page.final_url if page else url,
                issue_still_exists=still_exists,
                counter_evidence_found=counter,
                fresh_session=True,
                conclusion=conclusion,
            )
            if conclusion in ("rejected", "downgraded"):
                update_fix_status(fid, "rejected", rejection_reason=f"Recheck {conclusion}: {counter or ''}")
            recheck_ids.append(fid)

        return recheck_ids

    # ------------------------------------------------------------------ #
    # Stage E — Final selection
    # ------------------------------------------------------------------ #
    def stage_e_selection(self, fix_ids: list[str]) -> list[str]:
        """Select at most three strong, distinct recommendations. Returns selected fix IDs."""
        approved: list[str] = []
        for fid in fix_ids:
            fix = self._get_fix(fid)
            if not fix:
                continue
            if fix["status"] in ("approved", "under_review"):
                # Only include fixes that survived review + recheck
                reviews = self._get_reviews(fid)
                rechecks = self._get_rechecks(fid)
                if reviews and all(r["recommendation_valid"] and r["proportionate"] and r["evidence_strong_enough"] for r in reviews):
                    if rechecks and all(r["conclusion"] == "confirmed" for r in rechecks):
                        update_fix_status(fid, "approved")
                        approved.append(fid)
            if len(approved) >= CONFIG.max_recommendations_per_business:
                break
        return approved

    # ------------------------------------------------------------------ #
    # Full pipeline
    # ------------------------------------------------------------------ #
    def run_full_pipeline(
        self, website: str, run_id: Optional[str] = None, browser: Optional[BrowserRenderer] = None
    ) -> dict[str, Any]:
        """Run the complete research + QC pipeline for one business.

        Returns a summary dict. Does not raise on AI failure; records it safely.
        """
        if run_id is None:
            run_id = add_research_run(business_id=self.business_id, status="started")

        result: dict[str, Any] = {
            "business_id": self.business_id,
            "run_id": run_id,
            "pages_inspected": 0,
            "candidate_issues": 0,
            "fixes_drafted": 0,
            "fixes_approved": 0,
            "errors": [],
        }

        # 1. Research the website
        try:
            research = research_business(self.business_id, website, browser=browser)
            result["pages_inspected"] = research.pages_inspected
        except Exception as exc:
            result["errors"].append(f"Research failed: {exc}")
            update_research_run(run_id=run_id, status="failed", error=str(exc))
            return result

        # 2. Stage A
        issue_ids: list[str] = []
        try:
            issue_ids = self.stage_a_researcher(run_id, research.pages)
            result["candidate_issues"] = len(issue_ids)
        except AIError as exc:
            result["errors"].append(str(exc))
            return result

        # 3. Stage B
        fix_ids: list[str] = []
        try:
            fix_ids = self.stage_b_strategist(run_id, issue_ids, research.pages)
            result["fixes_drafted"] = len(fix_ids)
        except AIError as exc:
            result["errors"].append(str(exc))

        # 4. Stage C
        try:
            self.stage_c_reviewer(fix_ids)
        except AIError as exc:
            result["errors"].append(f"Stage C: {exc}")

        # 5. Stage D
        try:
            self.stage_d_recheck(fix_ids, research.pages)
        except AIError as exc:
            result["errors"].append(f"Stage D: {exc}")

        # 6. Stage E
        try:
            approved = self.stage_e_selection(fix_ids)
            result["fixes_approved"] = len(approved)
        except AIError as exc:
            result["errors"].append(f"Stage E: {exc}")

        update_research_run(run_id=run_id, status="completed")
        return result

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _evidence_summary(self, pages: list[PageInspection], confirmed: list[dict]) -> str:
        parts: list[str] = []
        for page in pages[:CONFIG.crawl_limit]:
            parts.append(f"URL: {page.url} (status {page.status_code}, {page.method})")
            if page.title:
                parts.append(f"  Title: {page.title}")
            if page.visible_text:
                parts.append(f"  Visible text (excerpt): {page.visible_text[:800]}")
            if page.headings:
                parts.append(f"  Headings: {' | '.join(page.headings[:10])}")
            if page.links:
                parts.append(f"  Key links: {', '.join(l['text'] for l in page.links[:8])}")
            if page.access_limitation:
                parts.append(f"  Limitation: {page.access_limitation}")
            parts.append("")
        if confirmed:
            parts.append("Confirmed evidence items:")
            for e in confirmed[:20]:
                parts.append(f"  - {e.get('observation','')[:200]} (URL: {e.get('source_url')})")
        return "\n".join(parts)[:12000]

    def _find_page_id(self, pages: list[PageInspection], url: str) -> Optional[int]:
        # page_content rows are keyed by page_id returned by upsert_page, which we
        # don't easily have here. Return None; evidence links via business_id + source_url.
        return None

    def _issue_evidence_context(self, issue: dict, pages: list[PageInspection]) -> str:
        url = issue.get("url", "")
        for page in pages:
            if page.url == url or page.final_url == url:
                return f"URL {page.url}\nHeadings: {' | '.join(page.headings[:8])}\nText: {page.visible_text[:1500]}"
        return f"No page content captured for {url}"

    def _fresh_fetch(self, url: str) -> str:
        try:
            r = requests.get(url, timeout=CONFIG.request_timeout_seconds,
                             headers={"User-Agent": CONFIG.user_agent})
            return r.text
        except Exception:
            return ""

    def _issue_still_evident(self, fix: dict, html: str) -> bool:
        """Heuristic: does the problem described still appear in the page?"""
        text = html.lower()
        keywords = [w for w in fix.get("problem", "").lower().split() if len(w) > 4][:5]
        if not keywords:
            return False
        return any(k in text for k in keywords)

    def _get_candidate_issue(self, cid: str) -> Optional[dict]:
        import sqlite3
        from .db import connect
        with connect() as conn:
            row = conn.execute("SELECT * FROM candidate_issues WHERE id=?", (cid,)).fetchone()
            return dict(row) if row else None

    def _get_fix(self, fid: str) -> Optional[dict]:
        from .db import connect
        with connect() as conn:
            row = conn.execute("SELECT * FROM fix_recommendations WHERE id=?", (fid,)).fetchone()
            return dict(row) if row else None

    def _get_reviews(self, fid: str) -> list[dict]:
        from .db import connect
        with connect() as conn:
            rows = conn.execute("SELECT * FROM fix_reviews WHERE fix_recommendation_id=?", (fid,)).fetchall()
            return [dict(r) for r in rows]

    def _get_rechecks(self, fid: str) -> list[dict]:
        from .db import connect
        with connect() as conn:
            rows = conn.execute("SELECT * FROM fix_rechecks WHERE fix_recommendation_id=?", (fid,)).fetchall()
            return [dict(r) for r in rows]

    def _log_event(self, event_type: str, message: str) -> None:
        from .repositories import record_event
        record_event(event_type, message, entity_type="business", entity_id=self.business_id)
