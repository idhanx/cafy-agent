import ast
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from jinja2 import Environment, FileSystemLoader, Undefined

from . import llm
from .claim_guard import unsupported_facts
from .resume_service import ResumeService

logger = logging.getLogger("cafy.resume_generation")
SKILLS = ResumeService()


MAX_REWRITE_ATTEMPTS = 2
_TEXT = {"type": "string"}
_ENTRIES = {"type": "array", "items": {"type": "object", "properties": {
    "index": {"type": "integer"}, "description": _TEXT, "bullets": {"type": "array", "items": _TEXT}},
    "required": ["index", "description", "bullets"]}}
REWRITE_SCHEMA = {"type": "object", "properties": {
    "professional_summary": _TEXT, "experience": _ENTRIES, "projects": _ENTRIES,
    "education": {"type": "array", "items": {"type": "object", "properties": {"index": {"type": "integer"}, "description": _TEXT},
                                             "required": ["index", "description"]}}},
    "required": ["professional_summary", "experience", "projects", "education"]}


class ResumeGenerationError(RuntimeError):
    pass


class ResumeGenerationService:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.template_dir = project_root / "backend" / "templates"
        if os.environ.get("VERCEL"):
            self.output_dir = Path("/tmp/generated_resumes")
        else:
            self.output_dir = project_root / "backend" / "generated_resumes"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.environment = Environment(
            loader=FileSystemLoader(str(self.template_dir)),
            undefined=Undefined,
            autoescape=False,
            keep_trailing_newline=True,
            block_start_string="((*",
            block_end_string="*))",
            variable_start_string="((",
            variable_end_string="))",
            comment_start_string="((#",
            comment_end_string="#))",
        )
        self.environment.filters["texescape"] = self._texescape
        self.environment.filters["texurl"] = self._texurl

    def generate(
        self, resume: Dict[str, Any], job: Dict[str, Any], skill_extractor=None, instructions: Optional[str] = None
    ) -> Dict[str, Any]:
        if not resume:
            raise ResumeGenerationError("Upload a résumé before generating a tailored version.")
        if not job:
            raise ResumeGenerationError("The selected job could not be found.")

        # Build the résumé from the stored structured data (no LLM call), then let the model
        # rewrite only the summary and bullets for this job. Contact details, employers, dates,
        # education and skills come straight from the profile.
        structured = self._validate_and_normalize({}, resume, job)
        structured["skills"] = self._rank_skills(structured["skills"], job)
        rejected, trace = 0, None
        if skill_extractor is not None:
            try:
                outcome = self.rewrite_full(structured, job, skill_extractor, instructions)
                structured, rejected, trace = outcome["resume"], outcome["rejected_lines"], outcome.get("trace")
            except ResumeGenerationError as error:
                logger.warning("Tailoring rewrite skipped, using profile text as-is: %s", error)
        resume_id = uuid.uuid4().hex
        # The editor renders its own PDF, so the LaTeX PDF is compiled only when it is downloaded.
        artifacts = self.update_artifacts(resume_id, structured, compile_pdf=False)

        return {
            "status": "success",
            "template": "uk-standard",
            "resume": structured,
            **artifacts,
            "ai": {"used": trace is not None, "rejected_lines": rejected, **(trace or {})},
        }

    @staticmethod
    def _rank_skills(skills: List[str], job: Dict[str, Any]) -> List[str]:
        """Put skills the job asks for first; keep the rest in original order."""
        wanted = {str(s).casefold() for s in (job.get("matched_skills") or [])}
        return sorted(skills, key=lambda s: s.casefold() not in wanted)

    @staticmethod
    def pdf_supported() -> bool:
        return bool(shutil.which("pdflatex") or shutil.which("xelatex"))

    def update_artifacts(self, resume_id: str, structured: Dict[str, Any], compile_pdf: bool = True) -> Dict[str, Any]:
        """Re-render LaTeX and DOCX for a draft, and the PDF too unless ``compile_pdf`` is False.

        Compiling LaTeX takes seconds, so saves skip it: the stale PDF is removed and the
        download endpoint compiles a fresh one on first request.
        """
        tex = self._render_latex(structured)
        tex_path = self.output_dir / f"{resume_id}.tex"
        tex_path.write_text(tex, encoding="utf-8")

        pdf_file = self.output_dir / f"{resume_id}.pdf"
        if compile_pdf:
            pdf_path = self._compile_pdf(tex_path)
        else:
            pdf_file.unlink(missing_ok=True)
            pdf_path = None

        docx_path = self.output_dir / f"{resume_id}.docx"
        self._export_docx(structured, docx_path)

        pdf_offered = bool(pdf_path) or (not compile_pdf and self.pdf_supported())
        return {
            "resume_id": resume_id,
            "tex_url": f"/api/resumes/{resume_id}/latex",
            "pdf_url": f"/api/resumes/{resume_id}/pdf" if pdf_offered else None,
            "docx_url": f"/api/resumes/{resume_id}/docx",
            "pdf_available": pdf_offered,
            "docx_available": True,
        }

    def ensure_pdf(self, resume_id: str) -> Optional[Path]:
        """Compile the PDF from the saved LaTeX source if it is not on disk yet."""
        pdf_file = self.output_dir / f"{resume_id}.pdf"
        if pdf_file.is_file():
            return pdf_file
        tex_path = self.output_dir / f"{resume_id}.tex"
        return self._compile_pdf(tex_path) if tex_path.is_file() else None

    def rewrite_section(
        self, section: str, content: str, job: Dict[str, Any], resume_data: Dict[str, Any]
    ) -> str:
        """AI-powered section rewrite preserving factual accuracy and tailoring to the role."""
        if not llm.provider():
            raise ResumeGenerationError("AI rewriting is not configured. Start Ollama or set GROQ_API_KEY.")

        target_role = job.get("title") or "target role"
        company = job.get("company") or "the company"

        is_bullet = "bullet" in section.lower()
        drafting = not (content or "").strip()
        if drafting:
            # Nothing to polish. Only a summary can be drafted, and only from facts already on the resume.
            facts = self._summary_facts(resume_data)
            if "summary" not in section.lower() or not facts:
                raise ResumeGenerationError(
                    "Write a rough first draft (even one line) and AI will polish it. "
                    "AI will not make up experience you have not entered."
                )
            content = facts
        system = (
            f"You are an expert UK/IE executive resume writer. Rewrite the following resume {section} "
            f"for the role of {target_role} at {company}. "
            "Keep it concise, high-impact, professional, and ATS-friendly. "
            + ("Return a single outcome-oriented bullet starting with a strong action verb, without leading bullet characters or quotes. " if is_bullet else "")
            + ("There is no existing text: write a 2-3 sentence professional summary using ONLY the facts provided. " if drafting else "")
            + "CRITICAL: Do NOT invent employers, dates, achievements, credentials, or technologies not present in the original text. "
            "Preserve factual truth while enhancing active phrasing and clarity. Return plain text only."
        )
        try:
            reply = llm.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": f"Original text to improve:\n{content}"},
                ],
                temperature=0.2, max_tokens=1000, timeout=(5, 20),
            )
        except llm.LLMError as err:
            raise ResumeGenerationError(f"AI rewriting failed: {err}") from err
        rewritten = self._clean_text(reply.text)
        # The same guard as the full rewrite, for drafts too: text that adds facts is refused.
        source = content + "\n" + json.dumps(resume_data, default=str, ensure_ascii=False)
        if self.unsupported_claims(rewritten, source, SKILLS):
            raise ResumeGenerationError("The AI suggestion added facts that are not in your resume, so it was discarded.")
        return rewritten

    @staticmethod
    def _summary_facts(resume_data: Dict[str, Any]) -> str:
        """Plain-text digest of what the resume already says, used to draft a missing summary."""
        r = resume_data or {}
        lines: List[str] = []
        for e in (r.get("experience") or [])[:4]:
            role = ", ".join(x for x in (e.get("title"), e.get("organization") or e.get("company")) if x)
            if role:
                lines.append(f"Role: {role} ({e.get('dates') or 'dates not given'})")
            lines.extend(f"- {b}" for b in (e.get("bullets") or [])[:3])
        for e in (r.get("projects") or [])[:2]:
            if e.get("title"):
                lines.append(f"Project: {e['title']}")
        for e in (r.get("internships") or [])[:2]:
            role = ", ".join(x for x in (e.get("title"), e.get("organization") or e.get("company")) if x)
            if role:
                lines.append(f"Internship: {role}")
        for e in (r.get("publications") or [])[:2]:
            if e.get("title") or e.get("name"):
                lines.append(f"Publication: {e.get('title') or e.get('name')}")
        for e in (r.get("achievements") or [])[:2]:
            if e.get("title") or e.get("name"):
                lines.append(f"Achievement: {e.get('title') or e.get('name')}")
        for e in (r.get("education") or [])[:2]:
            degree = ", ".join(x for x in (e.get("degree") or e.get("title"), e.get("institution") or e.get("organization")) if x)
            if degree:
                lines.append(f"Education: {degree}")
        if r.get("skills"):
            lines.append("Skills: " + ", ".join(str(x) for x in r["skills"][:15]))
        return "\n".join(lines)

    # Tokens that would indicate a new factual claim: numbers (metrics, years, counts).
    def rewrite_full(
        self, tailored: Dict[str, Any], job: Dict[str, Any], skill_extractor, instructions: Optional[str] = None
    ) -> Dict[str, Any]:
        """Rewrite every text part of a tailored resume for the job without adding facts.

        Only the summary, experience/project descriptions and bullets are rewritten. Titles,
        employers, dates, education, certifications and the skills list are kept as-is. Any
        rewritten line that introduces a number or a technology that does not appear anywhere
        in the original resume is rejected and the original line is kept.

        If the check rejects any line, the model gets one more attempt with those reasons as feedback.

        Returns {"resume": ..., "rejected_lines": int, "trace": {...}}.
        """
        if not llm.provider():
            raise ResumeGenerationError("AI rewriting is not configured. Start Ollama or set GROQ_API_KEY.")

        def entry_payload(entries: Any) -> List[Dict[str, Any]]:
            return [
                {"index": i, "description": e.get("description") or "", "bullets": list(e.get("bullets") or [])}
                for i, e in enumerate(entries or []) if isinstance(e, dict)
            ]

        payload = {
            "job": {
                "title": job.get("title"),
                "company": job.get("company"),
                "description": str(job.get("description") or "")[:1500],
                "matched_skills": (job.get("matched_skills") or [])[:12],
            },
            "resume": {
                "professional_summary": tailored.get("professional_summary") or "",
                "experience": entry_payload(tailored.get("experience")),
                "projects": entry_payload(tailored.get("projects")),
                "education": [
                    {
                        "index": i,
                        "degree": e.get("degree") or e.get("title") or "",
                        "institution": e.get("institution") or e.get("organization") or "",
                        "dates": e.get("dates") or "",
                        "location": e.get("location") or "",
                        "bullets": list(e.get("bullets") or []),
                    }
                    for i, e in enumerate(tailored.get("education") or [])
                    if isinstance(e, dict) and not e.get("description")
                ],
            },
        }
        system = (
            "You are an expert resume writer. Rewrite the candidate's professional_summary and every experience and "
            "project description and bullet so they are concise, outcome-focused, start with strong action verbs and "
            "align with the job. STRICT RULES: use ONLY facts already present in the resume. Never add numbers, metrics, "
            "percentages, dates, employers, tools, technologies, skills or achievements that are not already in the resume. "
            "For supplied education entries, write a concise description relevant to the stated degree, using only "
            "their supplied degree, institution, dates, location and bullets. Do not invent modules, grades, awards "
            "or other facts. "
            "Never add new bullets beyond the original count for an entry. Keep each entry's index. "
            "Return JSON only: {\"professional_summary\": str, \"experience\": [{\"index\": int, \"description\": str, "
            "\"bullets\": [str]}], \"projects\": [same shape], \"education\": [{\"index\": int, \"description\": str}]}."
        )
        steer = re.sub(r"\s+", " ", str(instructions or "")).strip()[:500]
        if steer:
            system += (
                " The candidate also asked: \"" + steer + "\". Use this only to choose which existing facts to "
                "emphasise and how to phrase them; it never permits adding facts that are not in the resume."
            )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=True)},
        ]
        trace: Dict[str, Any] = {"attempts": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0, "first_pass_rejected": 0}
        best: Optional[Dict[str, Any]] = None
        for attempt in range(MAX_REWRITE_ATTEMPTS):
            try:
                # max_tokens leaves room for every bullet; a truncated reply is invalid JSON and the rewrite is lost.
                reply = llm.chat(messages, schema=REWRITE_SCHEMA, temperature=0.2, max_tokens=3000, timeout=(5, 45))
                rewritten = json.loads(reply.text)
                if not isinstance(rewritten, dict):
                    raise ValueError("not an object")
            except (llm.LLMError, ValueError) as err:
                if best:
                    break
                reason = err if isinstance(err, llm.LLMError) else "invalid structure returned"
                raise ResumeGenerationError(f"AI rewriting failed: {reason}") from err
            trace.update(attempts=attempt + 1, provider=reply.provider, model=reply.model)
            trace["input_tokens"] += reply.input_tokens
            trace["output_tokens"] += reply.output_tokens
            trace["seconds"] = round(trace["seconds"] + reply.seconds, 2)
            outcome = self.merge_rewrite(tailored, rewritten, skill_extractor)
            if attempt == 0:
                trace["first_pass_rejected"] = outcome["rejected_lines"]
            if best is None or outcome["rejected_lines"] < best["rejected_lines"]:
                best = outcome
            if not outcome["rejected_lines"]:
                break
            messages = messages[:2] + [
                {"role": "assistant", "content": reply.text},
                {"role": "user", "content": "These additions are not supported by the resume: "
                 + ", ".join(outcome["rejected_terms"]) + ". Return the full JSON again without them."},
            ]
        return {**best, "trace": trace}

    @classmethod
    def unsupported_claims(cls, text: str, source: str, skill_extractor) -> List[str]:
        """Numbers, technologies, employers, seniority and credentials in ``text`` that ``source`` does not support."""
        lowered, original = text.lower(), source.lower()
        skills = {s.lower() for s in skill_extractor.extract_skills(lowered)} - {
            s.lower() for s in skill_extractor.extract_skills(original)}
        return sorted(unsupported_facts(text, source) | skills)

    @classmethod
    def merge_rewrite(cls, tailored: Dict[str, Any], rewritten: Dict[str, Any], skill_extractor) -> Dict[str, Any]:
        """Apply AI-rewritten text onto ``tailored``, keeping the original wherever a line adds facts."""
        original_text = json.dumps(tailored, ensure_ascii=False).lower()
        rejected = 0
        rejected_terms: set = set()

        def accept(new: Any, old: str) -> str:
            nonlocal rejected
            candidate = cls._clean_text(new)
            if not candidate:
                return old
            problems = cls.unsupported_claims(candidate, original_text, skill_extractor)
            if problems:
                rejected += 1
                rejected_terms.update(problems)
                return old
            return candidate

        result = json.loads(json.dumps(tailored))  # deep copy
        if not isinstance(rewritten, dict):
            rewritten = {}
        result["professional_summary"] = accept(
            rewritten.get("professional_summary"), tailored.get("professional_summary") or ""
        )
        for section in ("experience", "projects"):
            entries = result.get(section) or []
            by_index = {
                item.get("index"): item for item in (rewritten.get(section) or [])
                if isinstance(item, dict) and isinstance(item.get("index"), int)
            }
            for i, entry in enumerate(entries):
                new = by_index.get(i)
                if not isinstance(entry, dict) or not new:
                    continue
                if entry.get("description"):
                    entry["description"] = accept(new.get("description"), entry["description"])
                old_bullets = list(entry.get("bullets") or [])
                new_bullets = cls._normalize_bullets(new.get("bullets"))
                # Same number of bullets as before; each one checked against the original facts.
                entry["bullets"] = [
                    accept(new_bullets[j] if j < len(new_bullets) else "", old)
                    for j, old in enumerate(old_bullets)
                ]
        education_by_index = {
            item.get("index"): item for item in (rewritten.get("education") or [])
            if isinstance(item, dict) and isinstance(item.get("index"), int)
        }
        for i, entry in enumerate(result.get("education") or []):
            new = education_by_index.get(i)
            if isinstance(entry, dict) and not entry.get("description") and new:
                entry["description"] = accept(new.get("description"), "")
        return {"resume": result, "rejected_lines": rejected, "rejected_terms": sorted(rejected_terms)}

    @classmethod
    def _normalize_bullets(cls, raw: Any) -> List[str]:
        """Flattens and parses bullets, safely stripping stringified Python lists and markdown."""
        if not raw:
            return []
        items = []
        if isinstance(raw, str):
            trimmed = raw.strip()
            # If stringified Python list like "['bullet 1', 'bullet 2']"
            if (trimmed.startswith("[") and trimmed.endswith("]")) or (trimmed.startswith("(") and trimmed.endswith(")")):
                try:
                    parsed = json.loads(trimmed)
                    if isinstance(parsed, list):
                        return cls._normalize_bullets(parsed)
                except Exception:
                    try:
                        parsed = ast.literal_eval(trimmed)
                        if isinstance(parsed, (list, tuple)):
                            return cls._normalize_bullets(list(parsed))
                    except Exception:
                        pass
            # Split newlines
            lines = re.split(r"[\r\n]+", trimmed)
            for line in lines:
                cleaned = re.sub(r"^[\s\-\*•\d\.\)]+", "", line).strip()
                if cleaned:
                    items.append(cleaned)
        elif isinstance(raw, (list, tuple)):
            for b in raw:
                if isinstance(b, (list, tuple)):
                    items.extend(cls._normalize_bullets(b))
                elif isinstance(b, str):
                    b_trimmed = b.strip()
                    if (b_trimmed.startswith("[") and b_trimmed.endswith("]")) or (b_trimmed.startswith("(") and b_trimmed.endswith(")")):
                        items.extend(cls._normalize_bullets(b_trimmed))
                    else:
                        cleaned = re.sub(r"^[\s\-\*•\d\.\)]+", "", b_trimmed).strip()
                        if cleaned:
                            items.append(cleaned)
                elif b:
                    cleaned = str(b).strip()
                    if cleaned:
                        items.append(cleaned)
        return [cls._clean_text(it) for it in items if cls._clean_text(it)]

    def _normalize_entries(self, entries: Any, section: str = "experience") -> List[Dict[str, Any]]:
        """Normalizes experience, projects, education, and certifications into structured objects."""
        if isinstance(entries, str):
            trimmed = entries.strip()
            if trimmed.startswith("[") and trimmed.endswith("]"):
                try:
                    entries = json.loads(trimmed)
                except Exception:
                    try:
                        entries = ast.literal_eval(trimmed)
                    except Exception:
                        entries = []
            else:
                entries = []
        if not isinstance(entries, list):
            return []

        normalized = []
        for entry in entries:
            if isinstance(entry, str):
                entry = {"title": entry}
            if not isinstance(entry, dict):
                continue
            title = self._clean_text(
                entry.get("title") or entry.get("role") or entry.get("name") or entry.get("degree") or ""
            )
            org = self._clean_text(
                entry.get("organization") or entry.get("company") or entry.get("institution") or entry.get("school")
                or entry.get("venue") or entry.get("publisher") or entry.get("conference") or entry.get("issuer") or ""
            )
            dates = self._clean_text(entry.get("dates") or entry.get("date") or entry.get("period") or entry.get("year") or "")
            location = self._clean_text(entry.get("location") or "")
            description = self._clean_text(entry.get("description") or entry.get("summary") or "")
            bullets = self._normalize_bullets(entry.get("bullets"))

            item = {
                "title": title,
                "organization": org,
                "company": org,
                "institution": org,
                "degree": title if section == "education" else "",
                "name": title,
                "dates": dates,
                "location": location,
                "description": description,
                "bullets": bullets[:8],
            }
            if title or org or bullets or description:
                normalized.append(item)
        return normalized

    def _validate_and_normalize(
        self, generated: Dict[str, Any], resume: Dict[str, Any], job: Dict[str, Any], keep_edits: bool = False
    ) -> Dict[str, Any]:
        """Normalise a tailored resume.

        ``keep_edits`` is for drafts the user edited by hand: every section present in
        ``generated`` is taken as-is (an emptied section stays empty instead of refilling
        from the master profile) and the one-page trimming is skipped, because the editor
        fits the page itself. Without it, missing sections fall back to the profile and
        the result is trimmed to one page.
        """
        if not isinstance(generated, dict):
            generated = {}

        def pick(key: str, *fallbacks: Any) -> Any:
            if keep_edits and key in generated:
                return generated.get(key)
            value = generated.get(key)
            for fallback in fallbacks:
                if value:
                    break
                value = fallback
            return value

        allowed_skills = {str(skill).casefold(): str(skill) for skill in resume.get("skills", [])}
        gen_skills_raw = generated.get("skills") or []
        if isinstance(gen_skills_raw, str):
            gen_skills_raw = self._normalize_bullets(gen_skills_raw)
        elif not isinstance(gen_skills_raw, list):
            gen_skills_raw = []

        skills = []
        for skill in gen_skills_raw:
            cleaned = self._clean_text(skill)
            if not cleaned:
                continue
            c_fold = cleaned.casefold()
            if c_fold in allowed_skills:
                skills.append(allowed_skills[c_fold])
            else:
                skills.append(cleaned)
        if not skills and not (keep_edits and "skills" in generated):
            skills = list(allowed_skills.values())
        # Deduplicate skills while preserving order
        seen = set()
        deduped_skills = []
        for s in skills:
            if s.casefold() not in seen:
                seen.add(s.casefold())
                deduped_skills.append(s)

        p_info = generated.get("personal_info") or {}
        if not isinstance(p_info, dict):
            p_info = {}

        raw_linkedin = self._clean_text(p_info.get("linkedin") or resume.get("linkedin") or "")
        raw_github = self._clean_text(p_info.get("github") or resume.get("github") or "")
        clean_linkedin = re.sub(r"^https?://(www\.)?", "", raw_linkedin, flags=re.I)
        while clean_linkedin.lower().startswith("linkedin.com/in/") or clean_linkedin.lower().startswith("linkedin.com/"):
            clean_linkedin = re.sub(r"^linkedin\.com/(in/)?", "", clean_linkedin, flags=re.I)
        clean_linkedin = clean_linkedin.rstrip("/")

        clean_github = re.sub(r"^https?://(www\.)?", "", raw_github, flags=re.I)
        while clean_github.lower().startswith("github.com/"):
            clean_github = re.sub(r"^github\.com/?", "", clean_github, flags=re.I)
        clean_github = clean_github.rstrip("/")

        raw_portfolio = self._clean_text(p_info.get("portfolio") or p_info.get("website") or resume.get("portfolio") or resume.get("website") or "")
        clean_portfolio = re.sub(r"^https?://", "", raw_portfolio, flags=re.I).rstrip("/")

        res = {
            "personal_info": {
                "name": self._clean_text(p_info.get("name") or resume.get("candidate_name") or ""),
                "email": self._clean_text(p_info.get("email") or resume.get("email") or ""),
                "phone": self._clean_text(p_info.get("phone") or resume.get("phone") or ""),
                "linkedin": clean_linkedin,
                "github": clean_github,
                "portfolio": clean_portfolio,
                "location": self._clean_text(p_info.get("location") or resume.get("location") or ""),
            },
            "target_role": self._clean_text(job.get("title") or generated.get("target_role") or ""),
            "company": self._clean_text(job.get("company") or generated.get("company") or ""),
            "professional_summary": self._clean_text(
                generated.get("professional_summary")
                if keep_edits and "professional_summary" in generated
                else (
                    self._clean_text(generated.get("professional_summary"))
                    or self._clean_text(generated.get("summary"))
                    or self._clean_text(resume.get("summary"))
                )
            ),
            "education": self._normalize_entries(pick("education", resume.get("education")), section="education"),
            # With no work history, internships stand in as Work Experience (the template has no internship section).
            "experience": self._normalize_entries(
                pick("experience", resume.get("experience"), generated.get("internships"), resume.get("internships")),
                section="experience"
            ),
            "projects": self._normalize_entries(pick("projects", resume.get("projects")), section="projects"),
            "internships": self._normalize_entries(pick("internships", resume.get("internships")), section="internships"),
            "publications": self._normalize_entries(pick("publications", resume.get("publications")), section="publications"),
            "certifications": self._normalize_entries(pick("certifications", resume.get("certifications")), section="certifications"),
            "achievements": self._normalize_entries(pick("achievements", resume.get("achievements")), section="achievements"),
            "activities": resume.get("activities", generated.get("activities", [])),
            "leadership": resume.get("leadership", generated.get("leadership", [])),
            "awards": resume.get("awards", generated.get("awards", [])),
            "skills": deduped_skills,
        }
        return res if keep_edits else self._enforce_single_page_limits(res)

    @classmethod
    def _enforce_single_page_limits(cls, data: Dict[str, Any]) -> Dict[str, Any]:
        """Ensures the tailored resume fits cleanly on 1 A4 page with balanced vertical proportion."""
        summary = data.get("professional_summary", "")
        if len(summary) > 450:
            sentences = re.split(r"(?<=[.!?])\s+", summary)
            data["professional_summary"] = " ".join(sentences[:3]) if len(sentences) >= 3 else summary[:420]

        exp = data.get("experience", [])
        if len(exp) > 3:
            exp = exp[:3]
        for item in exp:
            bullets = item.get("bullets") or []
            if len(bullets) > 3:
                item["bullets"] = bullets[:3]
        data["experience"] = exp

        proj = data.get("projects", [])
        for item in proj:
            bullets = item.get("bullets") or []
            if len(bullets) > 3:
                item["bullets"] = bullets[:3]
        data["projects"] = proj
        data["internships"] = data.get("internships", [])
        data["publications"] = data.get("publications", [])
        data["achievements"] = data.get("achievements", [])

        # Balanced bullet budget across exp + proj to fill 1 A4 page without spill
        total_bullets = sum(len(e.get("bullets", [])) for e in exp) + sum(len(p.get("bullets", [])) for p in proj)
        if total_bullets > 12:
            for p in reversed(proj):
                if total_bullets <= 12:
                    break
                p_b = p.get("bullets", [])
                if len(p_b) > 2:
                    p["bullets"] = p_b[:2]
                    total_bullets -= (len(p_b) - 2)
            for e in reversed(exp):
                if total_bullets <= 12:
                    break
                e_b = e.get("bullets", [])
                if len(e_b) > 2:
                    e["bullets"] = e_b[:2]
                    total_bullets -= (len(e_b) - 2)

        edu = data.get("education", [])
        if len(edu) > 3:
            edu = edu[:3]
        for item in edu:
            bullets = item.get("bullets") or []
            if len(bullets) > 2:
                item["bullets"] = bullets[:2]
        data["education"] = edu

        certs = data.get("certifications", [])
        if len(certs) > 4:
            data["certifications"] = certs[:4]

        skills = data.get("skills", [])
        if len(skills) > 18:
            data["skills"] = skills[:18]

        return data

    def _export_docx(self, structured: Dict[str, Any], docx_path: Path) -> Path:
        """Exports ATS-friendly clean single-column DOCX format."""
        structured = {
            **structured,
            "internships": [],
            "publications": [],
            "achievements": [],
        }
        doc = docx.Document()

        # Set standard margins (0.75 in / 1.9 cm)
        sections = doc.sections
        for section in sections:
            section.top_margin = Inches(0.6)
            section.bottom_margin = Inches(0.6)
            section.left_margin = Inches(0.7)
            section.right_margin = Inches(0.7)

        p_info = structured.get("personal_info", {})
        name = p_info.get("name") or ""
        target_role = structured.get("target_role") or ""

        # Title / Name (omitted when the résumé has no name; never a placeholder)
        if name:
            p_name = doc.add_paragraph()
            p_name.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run_name = p_name.add_run(name)
            run_name.bold = True
            run_name.font.size = Pt(20)
            run_name.font.name = "Calibri"
            run_name.font.color.rgb = RGBColor(15, 23, 42)

        if target_role:
            p_role = doc.add_paragraph()
            p_role.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run_role = p_role.add_run(target_role)
            run_role.font.size = Pt(12)
            run_role.font.name = "Calibri"
            run_role.font.color.rgb = RGBColor(71, 85, 105)

        # Contact Info Line
        contacts = []
        if p_info.get("email"):
            contacts.append(p_info["email"])
        if p_info.get("phone"):
            contacts.append(p_info["phone"])
        if p_info.get("location"):
            contacts.append(p_info["location"])
        if p_info.get("linkedin"):
            contacts.append(p_info["linkedin"])
        if p_info.get("github"):
            contacts.append(p_info["github"])

        if contacts:
            p_contact = doc.add_paragraph()
            p_contact.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run_contact = p_contact.add_run(" | ".join(contacts))
            run_contact.font.size = Pt(9.5)
            run_contact.font.name = "Calibri"
            run_contact.font.color.rgb = RGBColor(100, 116, 139)

        def add_section_heading(title: str):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(3)
            run = p.add_run(title.upper())
            run.bold = True
            run.font.size = Pt(11)
            run.font.name = "Calibri"
            run.font.color.rgb = RGBColor(30, 41, 59)

        # About Me
        summary = structured.get("professional_summary")
        if summary:
            add_section_heading("About Me")
            p_sum = doc.add_paragraph(summary)
            p_sum.paragraph_format.space_after = Pt(6)
            for r in p_sum.runs:
                r.font.size = Pt(10)
                r.font.name = "Calibri"

        # Experience
        experience = structured.get("experience") or []
        if experience:
            add_section_heading("Work Experience")
            for item in experience:
                p_item = doc.add_paragraph()
                p_item.paragraph_format.space_before = Pt(4)
                p_item.paragraph_format.space_after = Pt(1)
                r_title = p_item.add_run(item.get("title") or "")
                r_title.bold = True
                r_title.font.name = "Calibri"
                r_title.font.size = Pt(10.5)

                org = item.get("organization") or item.get("company")
                if org:
                    r_org = p_item.add_run(f" | {org}" if item.get("title") else org)
                    r_org.font.name = "Calibri"
                    r_org.font.size = Pt(10)

                dates = item.get("dates")
                if dates:
                    r_dates = p_item.add_run(f" ({dates})")
                    r_dates.font.name = "Calibri"
                    r_dates.font.size = Pt(9.5)
                    r_dates.font.italic = True

                if item.get("description"):
                    p_desc = doc.add_paragraph(item["description"])
                    p_desc.paragraph_format.space_after = Pt(2)
                    for r in p_desc.runs:
                        r.font.size = Pt(9.5)
                        r.font.name = "Calibri"

                for bullet in item.get("bullets") or []:
                    p_b = doc.add_paragraph(bullet, style="List Bullet")
                    p_b.paragraph_format.space_after = Pt(1.5)
                    for r in p_b.runs:
                        r.font.size = Pt(9.5)
                        r.font.name = "Calibri"

        # Projects
        projects = structured.get("projects") or []
        if projects:
            add_section_heading("Projects")
            for item in projects:
                p_item = doc.add_paragraph()
                p_item.paragraph_format.space_before = Pt(4)
                p_item.paragraph_format.space_after = Pt(1)
                r_title = p_item.add_run(item.get("title") or item.get("name") or "")
                r_title.bold = True
                r_title.font.name = "Calibri"
                r_title.font.size = Pt(10.5)

                dates = item.get("dates")
                if dates:
                    r_dates = p_item.add_run(f" ({dates})")
                    r_dates.font.name = "Calibri"
                    r_dates.font.size = Pt(9.5)
                    r_dates.font.italic = True

                if item.get("description"):
                    p_desc = doc.add_paragraph(item["description"])
                    p_desc.paragraph_format.space_after = Pt(2)
                    for r in p_desc.runs:
                        r.font.size = Pt(9.5)
                        r.font.name = "Calibri"

                for bullet in item.get("bullets") or []:
                    p_b = doc.add_paragraph(bullet, style="List Bullet")
                    p_b.paragraph_format.space_after = Pt(1.5)
                    for r in p_b.runs:
                        r.font.size = Pt(9.5)
                        r.font.name = "Calibri"

        # Education
        education = structured.get("education") or []
        if education:
            add_section_heading("Education")
            for item in education:
                p_item = doc.add_paragraph()
                p_item.paragraph_format.space_before = Pt(3)
                p_item.paragraph_format.space_after = Pt(1)
                r_deg = p_item.add_run(item.get("degree") or item.get("title") or "")
                r_deg.bold = True
                r_deg.font.name = "Calibri"
                r_deg.font.size = Pt(10)

                inst = item.get("institution") or item.get("organization") or item.get("school")
                if inst:
                    r_inst = p_item.add_run(f" | {inst}" if (item.get("degree") or item.get("title")) else inst)
                    r_inst.font.name = "Calibri"
                    r_inst.font.size = Pt(10)

                if item.get("dates"):
                    r_d = p_item.add_run(f" ({item['dates']})")
                    r_d.font.name = "Calibri"
                    r_d.font.size = Pt(9.5)
                    r_d.font.italic = True

                for bullet in item.get("bullets") or []:
                    p_b = doc.add_paragraph(bullet, style="List Bullet")
                    for r in p_b.runs:
                        r.font.size = Pt(9.5)
                        r.font.name = "Calibri"

        # Skills
        skills = structured.get("skills") or []
        if skills:
            add_section_heading("Skills")
            p_sk = doc.add_paragraph(" • ".join(skills))
            p_sk.paragraph_format.space_after = Pt(6)
            for r in p_sk.runs:
                r.font.size = Pt(9.5)
                r.font.name = "Calibri"

        doc.save(str(docx_path))
        return docx_path

    @staticmethod
    def _clean_text(value: Any) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip()

    @staticmethod
    def _texescape(value: Any) -> str:
        replacements = {
            "\\": r"\textbackslash{}",
            "&": r"\&",
            "%": r"\%",
            "$": r"\$",
            "#": r"\#",
            "_": r"\_",
            "{": r"\{",
            "}": r"\}",
            "~": r"\textasciitilde{}",
            "^": r"\textasciicircum{}",
        }
        return "".join(replacements.get(char, char) for char in str(value or ""))

    @staticmethod
    def _texurl(value: Any) -> str:
        """A value used inside \\href{...}: anything that could close the argument or start a command is dropped."""
        return re.sub(r"[^A-Za-z0-9@.+_/:?=&-]", "", str(value or ""))

    def _render_latex(self, data: Dict[str, Any]) -> str:
        template = self.environment.get_template("uk_standard_resume.tex.j2")
        return template.render(**data)

    def _compile_pdf(self, tex_path: Path) -> Optional[Path]:
        compiler = shutil.which("pdflatex") or shutil.which("xelatex")
        if not compiler:
            logger.warning("No LaTeX compiler found; returning the generated .tex only.")
            return None
        with tempfile.TemporaryDirectory(prefix="cafy-resume-") as build_dir:
            build_path = Path(build_dir)
            command = [
                compiler,
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-no-shell-escape",
                "-output-directory",
                str(build_path),
                str(tex_path),
            ]
            # openin_any=p stops LaTeX reading files outside the working directory, even if escaping were bypassed.
            result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False,
                                    env={**os.environ, "openin_any": "p", "openout_any": "p"}, cwd=build_dir)
            compiled = build_path / f"{tex_path.stem}.pdf"
            if result.returncode != 0 or not compiled.exists():
                logger.error("LaTeX compilation failed: %s", result.stdout[-2000:])
                return None
            destination = self.output_dir / f"{tex_path.stem}.pdf"
            shutil.copyfile(compiled, destination)
            return destination