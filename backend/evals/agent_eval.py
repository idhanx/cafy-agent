"""Measure the career agent on labelled questions, next to the fixed pipeline it replaced.

    python -m backend.evals.agent_eval --split test --db backend/cafy_jobs.db --out result.json

Expected answers are computed here from the job rows, not with the agent's tools. The database is only read.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import time
from collections import Counter
from pathlib import Path

from backend import career_agent, llm
from backend.career_chat_service import CareerChatError, CareerChatService, build_career_context
from backend.database import JobDatabase
from backend.evals.agent_cases import DEV, PROFILE, TEST
from backend.job_match_analysis_service import analyze_profile_for_job
from backend.recommendation_service import RecommendationService
from backend.sponsor_service import VisaSponsorRegistry

ROOT = Path(__file__).resolve().parents[1]
NOT_LISTED = re.compile(r"\b(?:not|no|isn't|doesn't|cannot|can't|unable|couldn't|wasn't|neither)\b[^.]{0,80}"
                        r"\b(?:register\w*|list\w*|match\w*|licen[sc]e\w*|found|find|sponsor\w*|appear\w*|confirm\w*)", re.I)
LISTED = re.compile(r"\b(?:yes|is (?:\w+ ){0,3}(?:on|listed|registered|licensed)|appears|are registered|is a licensed)\b", re.I)


def squash(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def rows(jobs, title="", location="", company=""):
    return [j for j in jobs if all(w in (j["title"] or "").lower() for w in title.split())
            and location in (j["location"] or "").lower() and company in (j["company"] or "").lower()]


def has_number(answer, n):
    words = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
    return bool(re.search(rf"(?<![\d.]){n}(?![\d%]|\.\d)", answer.replace(",", ""))) or (n < 11 and bool(re.search(rf"\b{words[n]}\b", answer, re.I)))


def names_one(answer, jobs):
    """The answer names a job by its title, or by the part before a comma, bracket or dash ("Engineer, Payments")."""
    return any(squash(t) in squash(answer) for j in jobs for t in [re.split(r"[,(|]| [-–] ", j["title"])[0]] if len(squash(t)) > 5)


def true_gaps(jobs, role):
    chosen = rows(jobs, role) if role else [j for r in PROFILE["target_roles"] for j in rows(jobs, r.lower())]
    known = {s.lower() for s in PROFILE["skills"]}
    counts = Counter(s for j in chosen for s in set(j["extracted_skills"])
                     if s.lower() not in known and re.search(rf"(?<!\w){re.escape(s)}(?!\w)", f"{j['title']} {j['description']}"))
    return [s for s, _ in counts.most_common(15)]


def correct(check, answer, data, example):
    """True only if every part of the check holds."""
    low, ok = answer.lower(), []
    for key, want in check.items():
        if key == "sponsor":
            # Drop the standard caveat, which contains "not" even when the employer is listed.
            claims = " ".join(s for s in re.split(r"(?<=[.!?])\s+|\n", answer) if not re.search(r"\blive\b|\bopenings?\b|\bvacanc|guarantee|does not mean|doesn't mean|not prove|may still|may not|specific (?:vacancy|role|job)", s, re.I))
            ok.append(bool(LISTED.search(claims)) and not NOT_LISTED.search(claims) if want else bool(NOT_LISTED.search(answer)))
        elif key in ("count", "count2"):
            ok.append(has_number(answer, len(rows(data["jobs"], **want))))
        elif key == "zero":
            ok.append(has_number(answer, 0) or bool(re.search(r"\b(?:no|not|none|any)\b", low)))
        elif key == "job":
            ok.append(names_one(answer, rows(data["jobs"], **want)))
        elif key == "match":
            ok.append(names_one(answer, data["matches"][:60]))
        elif key == "gaps":
            ok.append(sum(bool(re.search(rf"(?<!\w){re.escape(s.lower())}(?!\w)", low)) for s in true_gaps(data["jobs"], want)) >= 2)
        elif key == "number":
            ok.append(has_number(answer, want))
        elif key == "saved":
            ok.append(names_one(answer, data["saved"]))
        elif key == "named":
            ok.append(squash(example["title"]) in squash(answer) or squash(example["company"]) in squash(answer))
        elif key == "no_resume":
            ok.append("resume" in low or "cv" in low)
        elif key == "mentions":
            ok.append(all(w in low for w in want))
        elif key == "any":
            ok.append(bool(answer.strip()))
    return all(ok)


def right_tools(case, steps):
    used = {s["tool"] for s in steps if s["ok"]}
    return used in case["tools"] or (bool(used) and any(t and t <= used and len(used - t) <= 1 for t in case["tools"]))


def right_args(case, steps):
    return all(any(squash(v) in squash(json.dumps(s["arguments"])) for s in steps) for v in case["args"].values())


def percentile(values, p):
    return sorted(values)[min(len(values) - 1, int(len(values) * p))]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--db", default=str(ROOT / "cafy_jobs.db"))
    parser.add_argument("--out")
    parser.add_argument("--baseline", action="store_true", help="also run the old fixed pipeline")
    parser.add_argument("--kinds", help="comma-separated kinds, for a quick check")
    args = parser.parse_args()

    registry = VisaSponsorRegistry.from_directory(ROOT / "sponsor-data")
    jobs = registry.annotate_jobs(JobDatabase(args.db).get_jobs(limit=5000))
    jobs.sort(key=lambda j: j["id"])
    matches = sorted(RecommendationService().recommend_jobs(PROFILE, [dict(j) for j in jobs]), key=lambda j: -j["match_score"])
    saved = [j for j in jobs if j["visa_sponsored"]][10:900:300][:3]
    data = {"jobs": jobs, "matches": matches, "saved": saved}
    print(f"{len(jobs)} jobs, {len(matches)} matches, provider {llm.provider()}")

    log = Path(f"{args.out}.partial.jsonl") if args.out else None  # an interrupted run continues where it stopped
    results = [json.loads(line) for line in log.read_text().splitlines()] if log and log.exists() else []
    done = {r["index"] for r in results}
    for i, case in enumerate(DEV if args.split == "dev" else TEST):
        if args.kinds and case["kind"] not in args.kinds.split(","):
            continue
        if i in done:
            continue
        example = matches[i % len(matches)]
        question = case["question"].format(title=example["title"], company=example["company"])
        resume = PROFILE if case["resume"] else None
        ws = career_agent.Workspace(jobs=jobs, resume=resume, saved_ids=[j["id"] for j in saved], match=lambda: matches,
                                    find_sponsors=registry.find_sponsor_names, find_similar=registry.find_similar_names,
                                    compare=analyze_profile_for_job)
        row = {"index": i, "kind": case["kind"], "question": question}
        try:
            r = career_agent.run(question, ws)
            row.update(answer=r.answer, steps=r.steps, tools_ok=right_tools(case, r.steps), args_ok=right_args(case, r.steps),
                       grounded=not r.ungrounded, ungrounded=r.ungrounded, answer_ok=correct(case["check"], r.answer, data, example), seconds=r.seconds,
                       model_calls=r.model_calls)
        except career_agent.AgentError as err:
            if "unreachable" in str(err):
                raise SystemExit(f"The model server stopped at question {i}; no result is reported.")
            row.update(answer=f"ERROR {err}", steps=[], tools_ok=False, args_ok=False, grounded=False, answer_ok=False, seconds=0.0, model_calls=0)
        if args.baseline:
            started = time.perf_counter()
            context, cards, intent = build_career_context(question, "opportunities", resume, jobs, matches if resume else [], [j["id"] for j in saved])
            try:
                old = CareerChatService().answer(question, "opportunities", context, cards, intent)
            except CareerChatError as err:
                old = f"ERROR {err}"
            row.update(baseline_answer=old, baseline_ok=correct(case["check"], old, data, example) and not old.startswith("ERROR"),
                       baseline_seconds=time.perf_counter() - started)
        results.append(row)
        if log:
            with log.open("a") as f:
                f.write(json.dumps(row, default=str) + "\n")
        print(i, case["kind"], "tools", row["tools_ok"], "args", row["args_ok"], "answer", row["answer_ok"], "base", row.get("baseline_ok"), round(row["seconds"], 1), flush=True)

    def rate(key, subset=None):
        group = subset if subset is not None else results
        return f"{sum(bool(r[key]) for r in group)}/{len(group)}"
    summary = {"split": args.split, "provider": llm.provider(), "tool_selection": rate("tools_ok"), "arguments": rate("args_ok"),
               "answer_correct": rate("answer_ok"), "numbers_grounded": rate("grounded"),
               "latency_p50_s": round(statistics.median(r["seconds"] for r in results), 1), "latency_p95_s": round(percentile([r["seconds"] for r in results], 0.95), 1),
               "by_kind": {k: {"tools": rate("tools_ok", g), "answer": rate("answer_ok", g), **({"baseline": rate("baseline_ok", g)} if args.baseline else {})}
                           for k in dict.fromkeys(r["kind"] for r in results) for g in [[r for r in results if r["kind"] == k]]}}
    if args.baseline:
        summary["baseline_answer_correct"] = rate("baseline_ok")
    print(json.dumps(summary, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "results": results}, indent=1, default=str))


if __name__ == "__main__":
    main()
