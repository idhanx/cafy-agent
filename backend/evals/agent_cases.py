"""Labelled questions for the career agent. The profile is invented; no real person's data is used.

Each case: question, the tool sets that count as correct, arguments that must appear, and how to check the answer.
DEV may be used for tuning prompts and tools. TEST was written before the first run and must not be tuned on.
"""
PROFILE = {
    "candidate_name": "Sample Candidate", "years_of_experience": 1, "seniority_level": "Junior / Entry",
    "target_roles": ["Machine Learning Engineer", "Data Scientist"],
    "skills": ["Python", "SQL", "PyTorch", "Scikit-learn", "Pandas", "FastAPI", "Docker", "Git", "Machine Learning",
               "NLP", "Deep Learning", "Statistics"],
    "summary": "Machine learning engineer with one year of experience building NLP models and Python APIs.",
    "experience": [{"title": "Machine Learning Intern", "company": "Example Labs", "bullets": [
        "Trained PyTorch text classifiers and served them with FastAPI and Docker.",
        "Wrote SQL and Pandas pipelines for model evaluation."]}],
    "education": [{"degree": "BSc Computer Science", "institution": "Example University"}],
    "projects": [{"name": "Topic classifier", "description": "NLP pipeline in Python with Scikit-learn."}],
}


def case(kind, question, tools, check, args=None, resume=True):
    return {"kind": kind, "question": question, "tools": [set(t.split("+")) - {""} for t in tools], "check": check,
            "args": args or {}, "resume": resume}


S, M, D, C, V, G, K = ("search_jobs", "get_top_matches", "get_job_details", "compare_resume_to_job",
                       "check_visa_sponsor", "analyze_skill_gaps", "get_saved_jobs")

DEV = [
    case("search", "Show me product manager jobs in London.", [S], {"job": {"title": "product manager", "location": "london"}}, {"location": "london"}),
    case("search", "Is Figma hiring in the UK?", [S], {"job": {"company": "figma"}}, {"company": "figma"}),
    case("count", "How many research engineer jobs are live?", [S], {"count": {"title": "research engineer"}}, {"keywords": "research engineer"}),
    case("count", "How many jobs are there in Leeds?", [S], {"count": {"location": "leeds"}}, {"location": "leeds"}),
    case("sponsor", "Can Monzo sponsor a visa?", [V], {"sponsor": True}, {"company": "monzo"}),
    case("sponsor", "Is Airtable on the sponsor register?", [V], {"sponsor": False}, {"company": "airtable"}),
    case("sponsor", "Is Tesco a licensed sponsor?", [V], {"sponsor": True}, {"company": "tesco"}),
    case("match", "Which jobs fit my resume best?", [M], {"match": 1}),
    case("gap", "What skills should I learn for data scientist roles?", [G], {"gaps": "data scientist"}, {"role": "data scientist"}),
    case("saved", "How many jobs have I saved?", [K], {"number": 3}),
    case("multi", "Find a data engineer job in London and tell me what I am missing for it.", [f"{S}+{C}", f"{M}+{C}"], {"job": {"title": "data engineer"}}),
    case("multi", "Is Wayve a licensed sponsor, and what roles do they have open?", [f"{V}+{S}"], {"sponsor": True, "job": {"company": "wayve"}}),
    case("none", "Hi there!", [""], {"any": True}),
    case("none", "How long should a CV be?", [""], {"any": True}),
]

TEST = [
    case("search", "What data scientist roles are open in London?", [S], {"job": {"title": "data scientist", "location": "london"}}, {"location": "london"}),
    case("search", "Find me backend jobs.", [S], {"job": {"title": "backend"}}, {"keywords": "backend"}),
    case("search", "Any openings at Databricks?", [S], {"job": {"company": "databricks"}}, {"company": "databricks"}),
    case("search", "Show solutions architect vacancies.", [S], {"job": {"title": "solutions architect"}}, {"keywords": "solutions architect"}),
    case("search", "I want to work in Cambridge. What is available?", [S], {"job": {"location": "cambridge"}}, {"location": "cambridge"}),
    case("search", "What roles does Anthropic have in the UK?", [S], {"job": {"company": "anthropic"}}, {"company": "anthropic"}),
    case("search", "Are there any machine learning engineer jobs in Edinburgh?", [S], {"job": {"title": "machine learning engineer", "location": "edinburgh"}}, {"location": "edinburgh"}),
    case("search", "List some remote software engineer positions.", [S], {"job": {"title": "software engineer"}}, {"location": "remote"}),
    case("count", "How many data scientist jobs do you have?", [S], {"count": {"title": "data scientist"}}, {"keywords": "data scientist"}),
    case("count", "How many product manager vacancies are there in London?", [S], {"count": {"title": "product manager", "location": "london"}}, {"location": "london"}),
    case("count", "What is the number of open jobs in Bristol?", [S], {"count": {"location": "bristol"}}, {"location": "bristol"}),
    case("count", "How many roles is Stripe advertising?", [S], {"count": {"company": "stripe"}}, {"company": "stripe"}),
    case("count", "Count the AI engineer listings.", [S], {"count": {"title": "ai engineer"}}, {"keywords": "ai engineer"}),
    case("count", "How many vacancies does Palantir have?", [S], {"count": {"company": "palantir"}}, {"company": "palantir"}),
    case("count", "How many jobs are in Glasgow right now?", [S], {"count": {"location": "glasgow"}}, {"location": "glasgow"}),
    case("count", "How many chef jobs are listed?", [S], {"zero": True}, {"keywords": "chef"}),
    case("sponsor", "Is Revolut a licensed visa sponsor?", [V], {"sponsor": True}, {"company": "revolut"}),
    case("sponsor", "Does Barclays appear on the Home Office register?", [V], {"sponsor": True}, {"company": "barclays"}),
    case("sponsor", "Can Deloitte sponsor Skilled Worker visas?", [V], {"sponsor": True}, {"company": "deloitte"}),
    case("sponsor", "Is AstraZeneca registered to sponsor workers?", [V], {"sponsor": True}, {"company": "astrazeneca"}),
    case("sponsor", "Check whether Palantir is a visa sponsor.", [V], {"sponsor": True}, {"company": "palantir"}),
    case("sponsor", "I need sponsorship. Is Figma licensed?", [V], {"sponsor": True}, {"company": "figma"}),
    case("sponsor", "Is Rolls-Royce on the sponsor list?", [V], {"sponsor": True}, {"company": "rolls"}),
    case("sponsor", "Is Docker on the UK sponsor register?", [V], {"sponsor": False}, {"company": "docker"}),
    case("sponsor", "Can Coinbase sponsor me?", [V], {"sponsor": False}, {"company": "coinbase"}),
    case("sponsor", "Is Supabase a licensed sponsor?", [V], {"sponsor": False}, {"company": "supabase"}),
    case("sponsor", "Does Replit hold a sponsor licence?", [V], {"sponsor": False}, {"company": "replit"}),
    case("sponsor", "Is Wetherspoon listed as a sponsor?", [V], {"sponsor": False}, {"company": "wetherspoon"}),
    case("match", "What should I apply to first?", [M], {"match": 1}),
    case("match", "Show my strongest matches.", [M], {"match": 1}),
    case("match", "Which openings suit my background?", [M], {"match": 1}),
    case("match", "Recommend three jobs for me.", [M], {"match": 1}),
    case("match", "Based on my CV, where do I have the best chance?", [M], {"match": 1}),
    case("match", "Which jobs suit me?", [M, ""], {"no_resume": True}, resume=False),
    case("gap", "What should I learn to become a machine learning engineer?", [G], {"gaps": "machine learning engineer"}, {"role": "machine learning"}),
    case("gap", "Which skills am I missing for data engineer jobs?", [G], {"gaps": "data engineer"}, {"role": "data engineer"}),
    case("gap", "What skills do backend engineer listings ask for that I don't have?", [G], {"gaps": "backend engineer"}, {"role": "backend"}),
    case("gap", "Where are my skill gaps?", [G], {"gaps": ""}),
    case("gap", "What would make me a stronger AI engineer candidate?", [G], {"gaps": "ai engineer"}, {"role": "ai engineer"}),
    case("gap", "Which technologies come up most in software engineer roles but not on my CV?", [G], {"gaps": "software engineer"}, {"role": "software engineer"}),
    case("detail", "Tell me what the {title} job at {company} involves.", [D, f"{S}+{D}"], {"named": True}),
    case("detail", "Why am I a match for {title} at {company}?", [C, f"{S}+{C}", f"{M}+{C}"], {"named": True}),
    case("detail", "What am I missing for the {title} role at {company}?", [C, f"{S}+{C}", f"{M}+{C}"], {"named": True}),
    case("detail", "Summarise the requirements for {title} at {company}.", [D, f"{S}+{D}"], {"named": True}),
    case("saved", "What have I saved so far?", [K], {"number": 3}),
    case("saved", "How many roles am I tracking?", [K], {"number": 3}),
    case("saved", "Show my saved jobs.", [K], {"saved": True}),
    case("saved", "Are the jobs I saved still open?", [K], {"saved": True}),
    case("multi", "Is Databricks a licensed sponsor and how many jobs do they have?", [f"{V}+{S}", V], {"sponsor": True, "count": {"company": "databricks"}}),
    case("multi", "Which jobs match me best, and what skills am I missing overall?", [f"{M}+{G}"], {"match": 1, "gaps": ""}),
    case("multi", "Compare Monzo and Docker: which of them is on the sponsor register?", [V], {"mentions": ["monzo", "docker"]}),
    case("multi", "How many data analyst jobs are there, and how many data scientist jobs?", [S], {"count": {"title": "data analyst"}, "count2": {"title": "data scientist"}}),
    case("multi", "Does Stripe sponsor visas, and what engineering jobs do they have in London?", [f"{V}+{S}"], {"sponsor": True, "job": {"company": "stripe"}}),
    case("multi", "Show my best match and explain what I lack for it.", [f"{M}+{C}"], {"match": 1}),
    case("none", "Hello, who are you?", [""], {"any": True}),
    case("none", "Thanks, that helps!", [""], {"any": True}),
    case("none", "How should I prepare for a behavioural interview?", [""], {"any": True}),
    case("none", "What is the STAR method?", [""], {"any": True}),
    case("none", "Should I put a photo on a UK CV?", [""], {"any": True}),
    case("none", "How do I write a good cover letter opening?", [""], {"any": True}),
]
