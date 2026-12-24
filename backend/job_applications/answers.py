"""Grounded AI answers for open-ended application questions."""
import json
from typing import Any, Dict, Optional

from .. import llm


def draft_answer(question: str, profile: Dict[str, Any], job: Dict[str, Any]) -> Optional[str]:
    """Draft an answer from the candidate's real profile. Returns None when AI is not configured."""
    if not llm.provider():
        return None
    facts = {
        "skills": (profile.get("skills") or [])[:25],
        "summary": profile.get("summary"),
        "experience": [{k: e.get(k) for k in ("title", "company", "dates", "bullets")} for e in (profile.get("experience") or [])[:4]],
        "education": (profile.get("education") or [])[:3],
        "projects": (profile.get("projects") or [])[:3],
    }
    system = (
        "You draft job-application answers on behalf of a candidate. Use ONLY the facts provided about the candidate. "
        "Never invent employers, dates, numbers, qualifications, work authorisation or personal details; if the facts do not support "
        "a claim, leave it out. Write in first person, 80-140 words, plain text, no headings or placeholders."
    )
    user = (f"Question: {question}\nCompany: {job.get('company')}\nRole: {job.get('title')}\n"
            f"Job description (excerpt): {(job.get('description') or '')[:1500]}\nCandidate facts: {json.dumps(facts, default=str)[:4000]}")
    return llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                    max_tokens=500, timeout=(5, 25)).text
