# Cafy Agent: end-to-end workflow and file map

Covers all 202 project files (tracked and new, not ignored) as of 24 Dec 2026. Dependencies, generated output and local databases are left out, except the committed `frontend/dist`.

## How to review

1. Read section 1 for the whole system.
2. Check each flow in section 2: the steps, then the diagram.
3. Use section 4 to look up a file. Each has an ID, so you can reply with, for example, "F012 is wrong" or "Flow 7, step 5: change this".

**Diagram key:** `||--||` means one to one, and `||--o{` means one to many. The label says what the first item does with the second. Names without a file extension are database tables.

## 1. The whole system

```mermaid
flowchart LR
  U[User] --> FE[React app]
  U --> EX[Browser extension]
  FE --> AU[auth.py] --> MN[main.py and routers]
  EX --> AU
  SC[scheduler.py] --> SR[9 scrapers] --> DB[(Database)]
  MN --> RS[Resume and matching] --> DB
  MN --> TA[Tailoring] --> LLM[llm.py]
  MN --> CH[Career agent] --> LLM
  MN --> JI[Job research] --> DB
  MN --> JA[Applications] --> DB
  JA --> EA[Email agent] --> DB
  EM[monitor.py] --> EA
  TA --> DB
  LLM --> OG[Ollama or Groq]
  EA --> GM[Gmail or Outlook]
```

**User journey:** collect jobs (Flow 3) → sign in (2) → upload resume (5) → browse and research jobs (4, 6) → tailor resume (7) → apply (8) → track recruiter email (9). Chat (10) is available throughout.

## 2. Flows

### Flow 1: Start-up

**Starts when:** You run `python backend/run.py`.

1. `run.py` starts Uvicorn, which loads `main.py`. On Vercel, `api/index.py` does this instead.
2. `main.py` runs `validate_production_config()`. In production it stops if required secrets are missing.
3. `JobDatabase()` opens the database through `dbcore.py` and creates all live tables.
4. `main.py` builds each service and passes shared parts into them, such as the database and the current resume.
5. Routers are added: auth, email agent, Nango, job applications and job intelligence.
6. On start-up, expired refresh tokens are removed, then the scrape scheduler and email monitor threads start. Vercel skips both threads and uses cron.
7. `main.py` serves `frontend/dist` if it exists, otherwise `frontend`.

```mermaid
erDiagram
  "start.bat" ||--|| "run.py" : "starts"
  "run.py" ||--|| "main.py" : "loads"
  "vercel.json" ||--|| "api/index.py" : "routes to"
  "api/index.py" ||--|| "main.py" : "exposes"
  "main.py" ||--|| "database.py" : "creates"
  "database.py" ||--|| "dbcore.py" : "connects with"
  "main.py" ||--|| "auth.py" : "adds middleware"
  "main.py" ||--|| "scheduler.py" : "starts"
  "main.py" ||--|| "monitor.py" : "starts"
  "main.py" ||--|| "dist/index.html" : "serves"
```

### Flow 2: Sign-in and every request

**Starts when:** A user signs in, then uses any screen.

1. `main.jsx` renders `AuthGate`, which asks `auth.js` for the session.
2. `auth.js` calls `/api/auth/login` or `/signup` in `auth_api.py`.
3. `auth_service.py` checks the password and returns a 15-minute access token. The refresh token goes into an HttpOnly cookie.
4. `auth.js` adds the access token to every later `/api` call.
5. `AuthMiddleware` in `auth.py` verifies the token and stores the user id in `context.py`.
6. Services read that id, so each query is limited to the signed-in user.
7. When the token expires, `auth.js` calls `/api/auth/refresh`, which replaces the refresh token.

```mermaid
erDiagram
  "main.jsx" ||--|| "AuthGate.jsx" : "renders"
  "AuthGate.jsx" ||--|| "auth.js" : "uses"
  "auth.js" ||--|| "auth_api.py" : "HTTP /api/auth"
  "auth_api.py" ||--|| "auth_service.py" : "calls"
  "auth_service.py" ||--o{ "users" : "reads and writes"
  "auth_service.py" ||--o{ "refresh_tokens" : "rotates"
  "auth.py" ||--|| "auth_service.py" : "verifies token"
  "auth.py" ||--|| "context.py" : "sets user id"
  "user_store.py" ||--|| "context.py" : "reads user id"
```

### Flow 3: Job collection

**Starts when:** Every 6 hours, by cron, or when an admin starts it.

1. `ScrapingScheduler.run_now()` calls `ScraperManager.scrape_all()`.
2. `scraper_manager.py` reads the companies from `sources.yaml` and runs the 9 scrapers in parallel.
3. Each scraper uses `base_scraper.py` for HTTP and `job_normalizer.py` for the common job format.
4. `job_normalizer.py` uses `ResumeService` to extract skills from the job text.
5. The manager removes non-UK jobs.
6. `store_platform_result()` saves jobs to `jobs`, then closes jobs missing from boards that were fully read.
7. Jobs not seen for 14 days are closed too. Each run is logged in `scraper_runs`.
8. The admin and cron routes in `main.py` use the same code.

```mermaid
erDiagram
  "main.py" ||--|| "scheduler.py" : "runs"
  "scheduler.py" ||--|| "scraper_manager.py" : "scrape_all"
  "scraper_manager.py" ||--o{ "sources.yaml" : "reads companies"
  "scraper_manager.py" ||--|| "greenhouse.py" : "runs"
  "scraper_manager.py" ||--|| "ashby.py" : "runs"
  "scraper_manager.py" ||--|| "lever.py" : "runs"
  "scraper_manager.py" ||--|| "workday.py" : "runs"
  "scraper_manager.py" ||--|| "workable.py" : "runs"
  "scraper_manager.py" ||--|| "oracle_cloud.py" : "runs"
  "scraper_manager.py" ||--|| "breezyhr.py" : "runs"
  "scraper_manager.py" ||--|| "pinpoint.py" : "runs"
  "scraper_manager.py" ||--|| "smartrecruiters.py" : "runs"
  "greenhouse.py" ||--|| "base_scraper.py" : "extends (all 9 do)"
  "greenhouse.py" ||--|| "job_normalizer.py" : "normalises (all 9 do)"
  "job_normalizer.py" ||--|| "resume_service.py" : "extract_skills"
  "scheduler.py" ||--|| "database.py" : "saves with"
  "database.py" ||--o{ "jobs" : "upserts and closes"
  "database.py" ||--o{ "scraper_runs" : "logs"
```

### Flow 4: Browsing jobs and sponsors

**Starts when:** The user opens Find Jobs.

1. `App.jsx` calls `GET /api/jobs`.
2. `database.py` returns active jobs from `jobs`.
3. `sponsor_service.py` compares each employer with the UK register and Irish permit files, and checks the location.
4. `company_profiles.py` adds known company details. `JobNormalizer` marks UK locations.
5. `App.jsx` applies the filters from `JobFilterPanel.jsx` in the browser.

```mermaid
erDiagram
  "App.jsx" ||--|| "main.py" : "GET /api/jobs"
  "App.jsx" ||--|| "JobFilterPanel.jsx" : "renders"
  "main.py" ||--|| "database.py" : "get_jobs"
  "database.py" ||--o{ "jobs" : "reads"
  "main.py" ||--|| "sponsor_service.py" : "annotate_jobs"
  "main.py" ||--|| "company_profiles.py" : "enriches"
  "main.py" ||--|| "job_normalizer.py" : "is_uk_location"
```

### Flow 5: Resume upload and matching

**Starts when:** The user uploads a PDF or DOCX.

1. `App.jsx` sends the file to `POST /api/resume/upload`. The limit is 10 MB.
2. `resume_service.py` extracts the text, sections, skills, roles and experience.
3. It uses `skill_catalog.py` and `skill_matching.py` for skills, and `profile_strength_service.py` for the score out of 100.
4. `user_store.py` saves the parsed resume in `user_profiles` and the file in `user_resume_files`.
5. `recommendation_service.py` checks up to 3,000 active jobs. A job needs 4 shared skills, or a matching title plus 3, and must fit the experience level.
6. Sponsor and company details are added. The matches are cached in memory and returned.

```mermaid
erDiagram
  "App.jsx" ||--|| "main.py" : "POST /api/resume/upload"
  "main.py" ||--|| "resume_service.py" : "parse_resume"
  "resume_service.py" ||--|| "skill_catalog.py" : "reads skills"
  "resume_service.py" ||--|| "skill_matching.py" : "matches skills"
  "resume_service.py" ||--|| "profile_strength_service.py" : "scores profile"
  "main.py" ||--|| "user_store.py" : "saves"
  "user_store.py" ||--|| "user_profiles" : "writes"
  "user_store.py" ||--|| "user_resume_files" : "writes"
  "main.py" ||--|| "recommendation_service.py" : "recommend_jobs"
  "recommendation_service.py" ||--|| "job_match_analysis_service.py" : "reads job skills"
  "job_match_analysis_service.py" ||--|| "recommendation_service.py" : "reads experience rule"
```

### Flow 6: Job and company research

**Starts when:** The user opens the Intelligence tab.

1. `JobIntelligence.jsx` calls `GET /api/job-intelligence/{job_id}`.
2. `service.py` returns saved company research if it is still fresh. Otherwise it uses `profile_lookup.py` and the company website.
3. `analysis.py` splits the job description. `job_intelligence/llm.py` may add an AI interpretation, which is labelled as such.
4. `research.py` looks for hiring stages and keeps a source for each one. All page requests go through `fetcher.py`.
5. `analysis.py` compares the role with the candidate and the result is saved.

```mermaid
erDiagram
  "JobIntelligence.jsx" ||--|| "job_intelligence/api.py" : "HTTP"
  "job_intelligence/api.py" ||--|| "job_intelligence/service.py" : "get"
  "job_intelligence/service.py" ||--|| "profile_lookup.py" : "company facts"
  "job_intelligence/service.py" ||--|| "analysis.py" : "role analysis"
  "job_intelligence/service.py" ||--|| "job_intelligence/llm.py" : "interprets"
  "job_intelligence/llm.py" ||--|| "backend/llm.py" : "chat"
  "job_intelligence/service.py" ||--|| "research.py" : "discover"
  "research.py" ||--|| "fetcher.py" : "fetches with"
  "job_intelligence/service.py" ||--o{ "company_intelligence" : "caches"
  "job_intelligence/service.py" ||--o{ "job_intelligence" : "caches"
  "job_intelligence/service.py" ||--o{ "hiring_processes" : "writes"
  "job_intelligence/service.py" ||--o{ "hiring_process_sources" : "writes"
  "job_intelligence/service.py" ||--o{ "hiring_research_runs" : "logs"
  "job_intelligence/service.py" ||--o{ "candidate_preparation" : "writes"
```

### Flow 7: Resume tailoring

**Starts when:** The user selects Create resume for a job.

1. `ApplicationAnalysis.jsx` gets scores through `JobMatchScore.jsx` and `POST /api/resumes/pre-analysis`.
2. `TailorResumeScreen.jsx` starts the run. `App.jsx` calls `POST /api/resumes/generate`.
3. `resume_generation_service.py` copies fixed facts, such as employers, dates and education, from the profile.
4. `llm.py` rewrites the summary and bullets.
5. `claim_guard.py` checks each rewritten line. If a line adds a fact, the original line is kept. If the LLM fails, the profile text is used.
6. LaTeX and DOCX files are written. The result is saved to `tailored_resumes`, with a copy in `tailored_resume_versions`.
7. `ResumeEditor.jsx` opens it for editing. `PdfPreview.jsx` renders a preview in the browser.
8. Autosave updates the current version. A full AI rewrite creates a new version.
9. The LaTeX PDF is compiled only when it is downloaded.

```mermaid
erDiagram
  "App.jsx" ||--|| "ApplicationAnalysis.jsx" : "renders"
  "ApplicationAnalysis.jsx" ||--|| "JobMatchScore.jsx" : "uses"
  "JobMatchScore.jsx" ||--|| "main.py" : "POST pre-analysis"
  "main.py" ||--|| "job_match_analysis_service.py" : "analyses"
  "App.jsx" ||--|| "TailorResumeScreen.jsx" : "renders"
  "App.jsx" ||--|| "main.py" : "POST generate"
  "main.py" ||--|| "resume_generation_service.py" : "generate"
  "resume_generation_service.py" ||--|| "backend/llm.py" : "rewrites with"
  "resume_generation_service.py" ||--|| "claim_guard.py" : "checks with"
  "claim_guard.py" ||--|| "skill_matching.py" : "stems words"
  "resume_generation_service.py" ||--|| "uk_standard_resume.tex.j2" : "fills"
  "database.py" ||--o{ "tailored_resumes" : "writes"
  "database.py" ||--o{ "tailored_resume_versions" : "writes"
  "App.jsx" ||--|| "ResumeEditor.jsx" : "renders"
  "ResumeEditor.jsx" ||--|| "PdfPreview.jsx" : "loads"
  "PdfPreview.jsx" ||--|| "ResumePdf.jsx" : "renders"
  "App.jsx" ||--|| "ResumeVersionHistory.jsx" : "renders"
```

### Flow 8: Applying with the extension

**Starts when:** The user opens the employer site from Cafy.

1. `App.jsx` calls `startApplication()` in `MyApplications.jsx`. The backend creates a `job_applications` row and checks for duplicates.
2. On the employer page, `content.js` finds that application by URL and reads the form fields.
3. `content.js` sends each request to `background.js`, which calls the backend.
4. `mapper.py` fills known fields from the profile. `answers.py` drafts open questions with the LLM.
5. The user reviews the values and gives permission for the resume upload.
6. After approval, `content.js` submits the form and reports what the page shows. A CAPTCHA pauses the process.
7. `verifier.py` decides: submitted, failed or unconfirmed.
8. If submitted, the application is handed to the email agent through `upsert_application()`.

```mermaid
erDiagram
  "App.jsx" ||--|| "MyApplications.jsx" : "startApplication"
  "MyApplications.jsx" ||--|| "job_applications/api.py" : "HTTP"
  "content.js" ||--|| "background.js" : "sends messages"
  "background.js" ||--|| "job_applications/api.py" : "HTTP"
  "job_applications/api.py" ||--|| "job_applications/service.py" : "calls"
  "job_applications/service.py" ||--|| "mapper.py" : "maps fields"
  "job_applications/service.py" ||--|| "answers.py" : "drafts"
  "answers.py" ||--|| "backend/llm.py" : "chat"
  "job_applications/service.py" ||--|| "verifier.py" : "verifies"
  "job_applications/service.py" ||--o{ "job_applications" : "writes"
  "job_applications/service.py" ||--o{ "application_form_data" : "writes"
  "job_applications/service.py" ||--o{ "application_documents" : "writes"
  "job_applications/service.py" ||--o{ "application_submissions" : "writes"
  "job_applications/service.py" ||--o{ "application_events" : "logs"
  "job_applications/service.py" ||--|| "email_agent/service.py" : "hands off"
```

### Flow 9: Recruiter email

**Starts when:** Every 5 minutes, by cron, or when the user selects Sync.

1. The user connects Gmail or Outlook. `providers.py` completes OAuth and `crypto.py` encrypts the tokens.
2. `monitor.py` calls `sync_account()` for each connected inbox.
3. `classifier.py` ignores unrelated mail, labels the rest, and matches it to an application.
4. An uncertain match or label changes nothing. The user is asked to confirm.
5. A confident result updates the status in `applications`. Interview details go to `interviews`.
6. The service writes reply drafts. **Nothing is sent until the user approves it.**
7. After approval, `providers.py` sends the email or creates the calendar event.
8. On every 12th poll, the monitor looks for applications with no reply and drafts follow-ups.

```mermaid
erDiagram
  "EmailAgentDashboard.jsx" ||--|| "email_agent/api.py" : "HTTP"
  "email_agent/api.py" ||--|| "email_agent/service.py" : "calls"
  "monitor.py" ||--|| "email_agent/service.py" : "polls"
  "email_agent/service.py" ||--o{ "providers.py" : "mail and calendar"
  "email_agent/service.py" ||--|| "crypto.py" : "encrypts tokens"
  "email_agent/service.py" ||--|| "classifier.py" : "classifies"
  "email_agent/service.py" ||--o{ "connected_email_accounts" : "writes"
  "email_agent/service.py" ||--o{ "email_messages" : "writes"
  "email_agent/service.py" ||--o{ "email_classifications" : "writes"
  "email_agent/service.py" ||--o{ "applications" : "updates status"
  "email_agent/service.py" ||--o{ "interviews" : "writes"
  "email_agent/service.py" ||--o{ "email_drafts" : "writes"
  "email_agent/service.py" ||--o{ "follow_up_records" : "writes"
  "email_agent/service.py" ||--o{ "agent_notifications" : "writes"
  "email_agent/service.py" ||--o{ "agent_logs" : "logs"
```

### Flow 10: Career chat

**Starts when:** The user asks a question in the chat panel.

1. `App.jsx` sends the question, history, resume and saved job ids to `POST /api/career-chat`.
2. `main.py` loads up to 5,000 jobs and gives `career_agent.py` a workspace with the data and functions it may use.
3. The LLM chooses tools. The agent checks the arguments, runs the tools and returns the results to the model, for up to 5 tool rounds.
4. If the answer contains a number not found in the evidence, the model gets one chance to correct it.
5. If the agent fails, `career_chat_service.py` answers with the older fixed pipeline.
6. The answer and job cards are returned. The chat is not saved in the database.

```mermaid
erDiagram
  "App.jsx" ||--|| "main.py" : "POST /api/career-chat"
  "main.py" ||--|| "career_agent.py" : "run"
  "career_agent.py" ||--o{ "backend/llm.py" : "chat with tools"
  "career_agent.py" ||--|| "career_chat_service.py" : "shares helpers"
  "career_agent.py" ||--|| "recommendation_service.py" : "top matches"
  "career_agent.py" ||--|| "job_match_analysis_service.py" : "compares"
  "career_agent.py" ||--|| "sponsor_service.py" : "sponsor lookup"
  "main.py" ||--|| "career_chat_service.py" : "fallback"
  "career_chat_service.py" ||--|| "backend/llm.py" : "chat"
```

### Flow 11: Nango and data export

**Starts when:** Two small, separate flows.

1. **Nango:** `NangoConnectPanel.jsx` calls `nango_api.py`, which calls Nango through `nango_service.py`. Connection details stay in Nango.
2. **Export:** `DataExport.jsx` calls `POST /api/export`. `export_service.py` builds a ZIP from the profile, applications and resume versions.

```mermaid
erDiagram
  "EmailAgentDashboard.jsx" ||--|| "NangoConnectPanel.jsx" : "renders"
  "NangoConnectPanel.jsx" ||--|| "nango_api.py" : "HTTP"
  "nango_api.py" ||--|| "nango_service.py" : "calls"
  "App.jsx" ||--|| "DataExport.jsx" : "renders"
  "DataExport.jsx" ||--|| "main.py" : "POST /api/export"
  "main.py" ||--|| "export_service.py" : "build_export_zip"
```

## 3. Database tables

The running app creates 30 tables. **No foreign keys are declared in the database.** The links below are kept by the code, using the column shown on each line. In most tables the user id is called `candidate_id`.

### Accounts and resumes

```mermaid
erDiagram
  users ||--o{ refresh_tokens : "user_id"
  users ||--|| user_profiles : "candidate_id"
  users ||--|| user_resume_files : "candidate_id"
  users ||--o{ user_integrations : "user_id"
  users ||--o{ tailored_resumes : "candidate_id"
  users ||--o{ tailored_resume_versions : "candidate_id"
  jobs ||--o{ tailored_resumes : "job_id"
  jobs ||--o{ tailored_resume_versions : "job_id"
```

### Applications and email

```mermaid
erDiagram
  users ||--o{ job_applications : "candidate_id"
  users ||--o{ applications : "candidate_id"
  users ||--o{ connected_email_accounts : "candidate_id"
  users ||--o{ agent_logs : "candidate_id"
  users ||--o{ agent_notifications : "candidate_id"
  jobs ||--o{ job_applications : "job_id"
  jobs ||--o{ applications : "job_id"
  job_applications ||--o{ application_form_data : "application_id"
  job_applications ||--o{ application_submissions : "application_id"
  job_applications ||--o{ application_documents : "application_id"
  job_applications ||--o{ application_events : "application_id"
  connected_email_accounts ||--o{ email_messages : "account_id"
  connected_email_accounts ||--o{ email_drafts : "account_id"
  email_messages ||--o{ email_classifications : "message_row_id"
  applications ||--o{ email_messages : "application_id"
  applications ||--o{ interviews : "application_id"
  applications ||--o{ email_drafts : "application_id"
  applications ||--o{ follow_up_records : "application_id"
  email_drafts ||--o{ follow_up_records : "draft_id"
  interviews ||--o{ email_drafts : "interview_id"
```

### Research

```mermaid
erDiagram
  users ||--o{ candidate_preparation : "candidate_id"
  users ||--o{ intelligence_reports : "candidate_id"
  jobs ||--|| job_intelligence : "job_id"
  jobs ||--o{ hiring_processes : "job_id"
  jobs ||--o{ hiring_research_runs : "job_id"
  jobs ||--o{ candidate_preparation : "job_id"
  jobs ||--o{ intelligence_reports : "job_id"
  company_intelligence ||--o{ job_intelligence : "company_id"
  company_intelligence ||--o{ hiring_processes : "company_id"
  company_intelligence ||--o{ hiring_research_runs : "company_id"
  hiring_processes ||--o{ hiring_process_sources : "hiring_process_id"
```

`scraper_runs` stands alone: it links to a platform name, not to another table.

## 4. Every file

**Used by** and **Uses** come from the real imports. A `*` marks a link made at run time, such as an HTTP call, a file read or a function passed in by `main.py`. Test files are counted, not listed, under **Used by**.

### 4.1 Start-up and request handling

Everything enters the backend here.

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F001 | [main.py](../backend/main.py) | Creates the FastAPI app, builds every service, connects the routers, and holds the job, resume, export and chat routes. Also serves the built frontend. | api/index.py, run.py*, App.jsx*, ApplicationAnalysis.jsx*, DataExport.jsx*, JobMatchScore.jsx*, ResumeVersionHistory.jsx*, 6 test files | auth.py, auth_api.py, auth_service.py, career_agent.py, career_chat_service.py, company_profiles.py, context.py, database.py, email_agent/api.py, monitor.py, email_agent/service.py, export_service.py, answers.py, job_applications/api.py, job_applications/service.py, job_intelligence/api.py, job_intelligence/llm.py, profile_lookup.py, research.py, job_intelligence/service.py, job_match_analysis_service.py, backend/llm.py, nango_api.py, nango_service.py, profile_strength_service.py, recommendation_service.py, resume_generation_service.py, resume_service.py, scheduler.py, job_normalizer.py, scraper_manager.py, sponsor_service.py, user_store.py, dist/index.html* |
| F002 | [run.py](../backend/run.py) | Starts Uvicorn on 127.0.0.1:8000. | start.bat* | main.py* |
| F003 | [start.bat](../backend/start.bat) | Windows launcher: frees port 8000, then starts the backend and the Vite dev server. | - | run.py* |
| F004 | [api/index.py](../api/index.py) | Vercel entry point. Only exposes the app from `main.py`. | vercel.json* | main.py |
| F005 | [context.py](../backend/context.py) | Holds the current user id for the duration of one request. | auth.py, auth_api.py, database.py, email_agent/api.py, job_alerts.py, job_applications/api.py, job_intelligence/api.py, main.py, nango_api.py, user_store.py, 2 test files | - |

### 4.2 Accounts and security

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F006 | [auth.py](../backend/auth.py) | Middleware that checks the access token on every private `/api` route and sets the user id. Also holds the admin check, cron-secret check and production config check. | email_agent/api.py, job_alerts.py, main.py, 1 test file | auth_service.py, context.py |
| F007 | [auth_api.py](../backend/auth_api.py) | Routes: sign-up, login, refresh, logout, current user and config. | main.py, auth.js* | auth_service.py, context.py |
| F008 | [auth_service.py](../backend/auth_service.py) | Password hashing (Argon2id), JWT access tokens, rotating refresh tokens and login throttling. Reads and writes `users` and `refresh_tokens`. | auth.py, auth_api.py, main.py, 1 test file | database.py* |

### 4.3 Database

`JobDatabase` creates every live table at start-up. SQLite is used unless `DATABASE_URL` is set.

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F009 | [dbcore.py](../backend/dbcore.py) | Opens the connection. Translates the SQLite-style SQL for PostgreSQL and pools PostgreSQL connections. | database.py | - |
| F010 | [database.py](../backend/database.py) | `JobDatabase`: creates tables, saves, closes and searches jobs, and stores tailored resumes, versions and scraper runs. | auth_service.py*, email_agent/service.py*, agent_eval.py, job_applications/service.py*, job_intelligence/service.py*, main.py, scheduler.py, migrate_sqlite_to_postgres.py, user_store.py*, 17 test files | context.py, dbcore.py, email_agent/schema.py, job_applications/schema.py, job_intelligence/schema.py, job_normalizer.py |
| F011 | [user_store.py](../backend/user_store.py) | `UserStore` saves the parsed resume and original file. `UserSession` is `ACTIVE_SESSION`: the resume from the database plus an in-memory cache of matches. | job_applications/service.py*, main.py, 3 test files | context.py, database.py* |
| F012 | [models.py](../backend/models.py) | SQLAlchemy models for 5 account tables. Used by Alembic and tests, not by the running app. | env.py, 1 test file | sqlalchemy_db.py |
| F013 | [sqlalchemy_db.py](../backend/sqlalchemy_db.py) | SQLAlchemy engine and session. Used by `models.py`, Alembic and tests only. | env.py, models.py, 1 test file | - |
| F014 | [alembic.ini](../backend/alembic.ini) | Alembic settings. | - | env.py* |
| F015 | [env.py](../backend/alembic/env.py) | Runs migrations against `DATABASE_URL`. | alembic.ini* | models.py, sqlalchemy_db.py |
| F016 | [script.py.mako](../backend/alembic/script.py.mako) | Template for new migration files. | - | - |
| F017 | [alembic/README.md](../backend/alembic/README.md) | How to run migrations. | - | - |
| F018 | [20261104_01_auth_foundation.py](../backend/alembic/versions/20261104_01_auth_foundation.py) | The only migration: creates the account tables. | - | - |

### 4.4 Job collection

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F019 | [scheduler.py](../backend/scheduler.py) | Runs a full scrape every 6 hours in a background thread. `store_platform_result` saves jobs and closes missing ones. | main.py, 1 test file | database.py, scraper_manager.py |
| F020 | [scraper_manager.py](../backend/scrapers/scraper_manager.py) | Runs all 9 scrapers in parallel, keeps UK jobs only, and records health. Also adds new companies to `sources.yaml`. | main.py, scheduler.py, scrapers/\_\_init\_\_.py, 3 test files | ashby.py, breezyhr.py, greenhouse.py, job_normalizer.py, lever.py, oracle_cloud.py, pinpoint.py, smartrecruiters.py, sources.yaml*, workable.py, workday.py |
| F021 | [sources.yaml](../backend/scrapers/sources.yaml) | The list of platforms and company boards to scrape. | scraper_manager.py*, discover_employers.py* | - |
| F022 | [base_scraper.py](../backend/scrapers/base_scraper.py) | Parent class: HTTP session, retries, rate limit, and tracking of boards that were not fully read. | scrapers/\_\_init\_\_.py, ashby.py, breezyhr.py, greenhouse.py, lever.py, oracle_cloud.py, pinpoint.py, smartrecruiters.py, workable.py, workday.py | job_normalizer.py |
| F023 | [job_normalizer.py](../backend/scrapers/job_normalizer.py) | Turns each raw listing into one common job format. Holds the UK location filter, cleans text and extracts skills. | database.py, job_intelligence/service.py, main.py, scrapers/\_\_init\_\_.py, ashby.py, base_scraper.py, breezyhr.py, greenhouse.py, lever.py, oracle_cloud.py, pinpoint.py, scraper_manager.py, smartrecruiters.py, workable.py, workday.py, discover_employers.py, 4 test files | resume_service.py |
| F024 | [greenhouse.py](../backend/scrapers/greenhouse.py) | Reads Greenhouse boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 3 test files | base_scraper.py, job_normalizer.py |
| F025 | [ashby.py](../backend/scrapers/ashby.py) | Reads Ashby boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 2 test files | base_scraper.py, job_normalizer.py |
| F026 | [lever.py](../backend/scrapers/lever.py) | Reads Lever boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 2 test files | base_scraper.py, job_normalizer.py |
| F027 | [workday.py](../backend/scrapers/workday.py) | Reads Workday boards, using the UK country filter. | scrapers/\_\_init\_\_.py, scraper_manager.py, 2 test files | base_scraper.py, job_normalizer.py |
| F028 | [workable.py](../backend/scrapers/workable.py) | Reads Workable boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 3 test files | base_scraper.py, job_normalizer.py |
| F029 | [oracle_cloud.py](../backend/scrapers/oracle_cloud.py) | Reads Oracle Cloud boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 2 test files | base_scraper.py, job_normalizer.py |
| F030 | [breezyhr.py](../backend/scrapers/breezyhr.py) | Reads BreezyHR boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 2 test files | base_scraper.py, job_normalizer.py |
| F031 | [pinpoint.py](../backend/scrapers/pinpoint.py) | Reads Pinpoint boards. | scrapers/\_\_init\_\_.py, scraper_manager.py, 2 test files | base_scraper.py, job_normalizer.py |
| F032 | [smartrecruiters.py](../backend/scrapers/smartrecruiters.py) | Reads the SmartRecruiters posting API. | scrapers/\_\_init\_\_.py, scraper_manager.py | base_scraper.py, job_normalizer.py |
| F033 | [scrapers/\_\_init\_\_.py](../backend/scrapers/__init__.py) | Exports the scraper classes. | - | ashby.py, base_scraper.py, breezyhr.py, greenhouse.py, job_normalizer.py, lever.py, oracle_cloud.py, pinpoint.py, scraper_manager.py, smartrecruiters.py, workable.py, workday.py |

### 4.5 Employer and sponsor data

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F034 | [sponsor_service.py](../backend/sponsor_service.py) | Matches employer names to the UK sponsor register and Irish permit lists, checks job location, and adds the sponsor fields to each job. | career_agent.py*, agent_eval.py, main.py, 1 test file | employment-permits-issued-to-companies-2025.xlsx*, employment-permits-issued-to-companies-2026.xlsx*, SP_-_Worker_and_Temporary_Worker_Web_Register_-_2026-10-23.csv* |
| F035 | [SP_-_Worker_and_Temporary_Worker_Web_Register_-_2026-10-23.csv](../backend/sponsor-data/SP_-_Worker_and_Temporary_Worker_Web_Register_-_2026-10-23.csv) | UK Home Office sponsor register, 23 Oct 2026 copy. | sponsor_service.py* | - |
| F036 | [employment-permits-issued-to-companies-2025.xlsx](../backend/ireland-data/employment-permits-issued-to-companies-2025.xlsx) | Irish employment permits by company, 2025. | sponsor_service.py* | - |
| F037 | [employment-permits-issued-to-companies-2026.xlsx](../backend/ireland-data/employment-permits-issued-to-companies-2026.xlsx) | Irish employment permits by company, 2026. | sponsor_service.py* | - |
| F038 | [company_profiles.py](../backend/company_profiles.py) | Hand-written company profiles, added to jobs before they are returned. | job_intelligence/service.py, main.py | - |

### 4.6 Resume reading and matching

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F039 | [resume_service.py](../backend/resume_service.py) | Reads PDF and DOCX files and extracts contact details, sections, skills, roles and years of experience. | job_match_analysis_service.py, main.py, resume_generation_service.py, job_normalizer.py, 6 test files | profile_strength_service.py, skill_catalog.py, skill_matching.py |
| F040 | [skill_catalog.py](../backend/skill_catalog.py) | Skills, roles, job-title phrases and synonyms for each profession. | analysis.py, recommendation_service.py, resume_service.py, skill_matching.py, 1 test file | - |
| F041 | [skill_matching.py](../backend/skill_matching.py) | Decides whether a text contains a skill, allowing for word forms and synonyms. | claim_guard.py, recommendation_service.py, resume_service.py, 1 test file | skill_catalog.py |
| F042 | [profile_strength_service.py](../backend/profile_strength_service.py) | Scores how complete a profile is, out of 100. | job_match_analysis_service.py, main.py, resume_service.py, 1 test file | - |
| F043 | [recommendation_service.py](../backend/recommendation_service.py) | Filters and ranks jobs for a resume using fixed rules. Scores run from 85 to 98. | career_agent.py*, agent_eval.py, job_match_analysis_service.py, main.py, 6 test files | job_match_analysis_service.py, skill_catalog.py, skill_matching.py |
| F044 | [job_match_analysis_service.py](../backend/job_match_analysis_service.py) | Detailed comparison of one resume with one job: section scores, matched and missing skills, suggestions. | career_agent.py*, agent_eval.py, job_intelligence/service.py, main.py, recommendation_service.py, 2 test files | profile_strength_service.py, recommendation_service.py, resume_service.py |

### 4.7 AI and resume tailoring

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F045 | [backend/llm.py](../backend/llm.py) | The single LLM client. Chooses Ollama or Groq and supports JSON schemas and tool calls. | career_agent.py, career_chat_service.py, agent_eval.py, answers.py, job_intelligence/llm.py, main.py, resume_generation_service.py, 1 test file | - |
| F046 | [resume_generation_service.py](../backend/resume_generation_service.py) | Builds the tailored resume, asks the LLM to rewrite the summary and bullets, and writes LaTeX, DOCX and PDF files. | main.py, 3 test files | claim_guard.py, backend/llm.py, resume_service.py, uk_standard_resume.tex.j2* |
| F047 | [claim_guard.py](../backend/claim_guard.py) | Finds facts in rewritten text that are not in the original resume, so the line can be rejected. | resume_generation_service.py, 1 test file | skill_matching.py |
| F048 | [uk_standard_resume.tex.j2](../backend/templates/uk_standard_resume.tex.j2) | LaTeX layout for the resume. | resume_generation_service.py* | - |
| F049 | [career_agent.py](../backend/career_agent.py) | Tool-calling chat agent with 7 read-only tools. Checks that numbers in the answer came from evidence. | agent_eval.py, main.py, 1 test file | career_chat_service.py, job_match_analysis_service.py*, backend/llm.py, recommendation_service.py*, sponsor_service.py* |
| F050 | [career_chat_service.py](../backend/career_chat_service.py) | Older fixed chat pipeline. Used as the fallback, and its helper functions are shared with the agent. | career_agent.py, agent_eval.py, main.py, 1 test file | backend/llm.py |

### 4.8 Application autofill

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F051 | [job_applications/\_\_init\_\_.py](../backend/job_applications/__init__.py) | Package marker (empty). | - | - |
| F052 | [job_applications/api.py](../backend/job_applications/api.py) | Routes under `/api/job-applications`. | main.py, background.js*, MyApplications.jsx* | context.py, job_applications/service.py |
| F053 | [job_applications/service.py](../backend/job_applications/service.py) | Controls an application from start to submission: form fields, approvals, documents, events and duplicates. | job_applications/api.py, main.py, 1 test file | database.py*, email_agent/service.py*, answers.py*, mapper.py, verifier.py, user_store.py* |
| F054 | [mapper.py](../backend/job_applications/mapper.py) | Matches each form field to a value from the profile. | job_applications/service.py, 1 test file | - |
| F055 | [answers.py](../backend/job_applications/answers.py) | Asks the LLM to draft answers to open questions. | job_applications/service.py*, main.py | backend/llm.py |
| F056 | [verifier.py](../backend/job_applications/verifier.py) | Decides from page signals whether the submission succeeded. | job_applications/service.py, 1 test file | - |
| F057 | [job_applications/schema.py](../backend/job_applications/schema.py) | SQL for 5 application tables. | database.py | - |

### 4.9 Recruiter email agent

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F058 | [email_agent/\_\_init\_\_.py](../backend/email_agent/__init__.py) | Package marker (empty). | - | - |
| F059 | [email_agent/api.py](../backend/email_agent/api.py) | Routes under `/api/email-agent`, including the OAuth callback and cron poll. | main.py, EmailAgentDashboard.jsx* | auth.py, context.py, email_agent/service.py |
| F060 | [email_agent/service.py](../backend/email_agent/service.py) | Runs the whole email flow: connect, sync, classify, match, update status, draft, approve, send, calendar and follow-up. | email_agent/api.py, monitor.py, job_applications/service.py*, main.py, 3 test files | database.py*, classifier.py, crypto.py, providers.py |
| F061 | [monitor.py](../backend/email_agent/monitor.py) | Background thread that polls connected inboxes every 5 minutes by default. | main.py, 2 test files | email_agent/service.py |
| F062 | [classifier.py](../backend/email_agent/classifier.py) | Rules that label an email, extract dates and links, and match it to an application. No LLM. | providers.py, email_agent/service.py, 2 test files | - |
| F063 | [providers.py](../backend/email_agent/providers.py) | Gmail and Outlook clients: OAuth, mail and calendar. | email_agent/service.py, 2 test files | classifier.py |
| F064 | [crypto.py](../backend/email_agent/crypto.py) | Encrypts the stored OAuth tokens. | email_agent/service.py, migrate_sqlite_to_postgres.py, 1 test file | - |
| F065 | [email_agent/schema.py](../backend/email_agent/schema.py) | SQL for 9 email-agent tables. | database.py | - |

### 4.10 Job and company research

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F066 | [job_intelligence/\_\_init\_\_.py](../backend/job_intelligence/__init__.py) | Package marker (empty). | - | - |
| F067 | [job_intelligence/api.py](../backend/job_intelligence/api.py) | Routes under `/api/job-intelligence`. | main.py, App.jsx*, JobIntelligence.jsx* | context.py, job_intelligence/service.py |
| F068 | [job_intelligence/service.py](../backend/job_intelligence/service.py) | Runs company research, role analysis and hiring-process research, and caches the results. | job_intelligence/api.py, main.py, 2 test files | company_profiles.py, database.py*, analysis.py, fetcher.py, job_intelligence/llm.py*, profile_lookup.py*, research.py, job_match_analysis_service.py, job_normalizer.py |
| F069 | [analysis.py](../backend/job_intelligence/analysis.py) | Splits a job description into sections and compares the role with the candidate. | job_intelligence/service.py, 1 test file | skill_catalog.py |
| F070 | [research.py](../backend/job_intelligence/research.py) | Searches for evidence of hiring stages, using Brave search and company pages. | job_intelligence/service.py, main.py, 2 test files | fetcher.py |
| F071 | [fetcher.py](../backend/job_intelligence/fetcher.py) | Safe web fetching: blocks private addresses and parses pages. | research.py, job_intelligence/service.py, 1 test file | - |
| F072 | [profile_lookup.py](../backend/job_intelligence/profile_lookup.py) | Gets company facts from Wikidata and Wikipedia. | job_intelligence/service.py*, main.py | - |
| F073 | [job_intelligence/llm.py](../backend/job_intelligence/llm.py) | Asks the LLM for an optional interpretation of the role. | job_intelligence/service.py*, main.py | backend/llm.py |
| F074 | [job_intelligence/schema.py](../backend/job_intelligence/schema.py) | SQL for 7 research tables. | database.py | - |

### 4.11 Integrations, export and unconnected code

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F075 | [nango_api.py](../backend/nango_api.py) | Routes under `/api/integrations/nango`. | main.py, NangoConnectPanel.jsx*, 1 test file | context.py, nango_service.py |
| F076 | [nango_service.py](../backend/nango_service.py) | Calls the Nango REST API. Stores nothing locally. | main.py, nango_api.py, 1 test file | - |
| F077 | [export_service.py](../backend/export_service.py) | Builds the "Export Your Data" ZIP file. | main.py, 1 test file | - |
| F078 | [job_alerts.py](../backend/job_alerts.py) | **Not connected.** Complete job-alert service and routes, but nothing imports it. | - | auth.py, context.py |

### 4.12 Backend tools and evaluation

Run by hand, not by the app.

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F079 | [discover_employers.py](../backend/scripts/discover_employers.py) | Finds sponsor employers with public job boards and can add them to `sources.yaml`. | - | job_normalizer.py, sources.yaml* |
| F080 | [migrate_sqlite_to_postgres.py](../backend/scripts/migrate_sqlite_to_postgres.py) | Copies the local SQLite data to PostgreSQL. | - | database.py, crypto.py |
| F081 | [evals/\_\_init\_\_.py](../backend/evals/__init__.py) | Package marker (empty). | - | - |
| F082 | [agent_cases.py](../backend/evals/agent_cases.py) | Labelled dev and test questions for the career agent. | agent_eval.py | - |
| F083 | [agent_eval.py](../backend/evals/agent_eval.py) | Scores the agent on tool choice, arguments, answers and speed, with the old pipeline as an optional baseline. | - | career_agent.py, career_chat_service.py, database.py, agent_cases.py, job_match_analysis_service.py, backend/llm.py, recommendation_service.py, sponsor_service.py |

### 4.13 Frontend: app and screens

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F084 | [frontend/index.html](../frontend/index.html) | The page that loads `main.jsx`. | - | main.jsx |
| F085 | [main.jsx](../frontend/src/main.jsx) | Starts React: `AuthGate` wraps `App`. | frontend/index.html | styles.css, App.jsx, AuthGate.jsx |
| F086 | [AuthGate.jsx](../frontend/src/AuthGate.jsx) | Login, sign-up and guest screen. Shows the app only when signed in. | main.jsx, 1 test file | auth.js, authGate.css, logo.png |
| F087 | [auth.js](../frontend/src/auth.js) | Session handling. Adds the token to API calls and refreshes it. | App.jsx, AuthGate.jsx, NangoConnectPanel.jsx, ResumeVersionHistory.jsx, 1 test file | auth_api.py* |
| F088 | [App.jsx](../frontend/src/App.jsx) | The main app (4,938 lines): navigation, job list, job detail, profile, chat panel and tailoring workspace. | index.legacy.html, main.jsx, 2 test files | job_intelligence/api.py*, main.py*, ApplicationAnalysis.jsx, DataExport.jsx, EmailAgentDashboard.jsx, JobFilterPanel.jsx, JobIntelligence.jsx, JobMatchScore.jsx, MyApplications.jsx, PdfPreview.jsx, ResumeEditor.jsx, ResumeVersionHistory.jsx, TailorResumeScreen.jsx, auth.js |
| F089 | [JobFilterPanel.jsx](../frontend/src/JobFilterPanel.jsx) | Job filters. | App.jsx | - |
| F090 | [JobIntelligence.jsx](../frontend/src/JobIntelligence.jsx) | Research tab for a job. | App.jsx | job_intelligence/api.py*, jobIntelligence.css |
| F091 | [JobMatchScore.jsx](../frontend/src/JobMatchScore.jsx) | Calls the pre-analysis route and shows match scores. | App.jsx, ApplicationAnalysis.jsx, ResumeEditor.jsx | main.py*, jobMatchScore.css |
| F092 | [ApplicationAnalysis.jsx](../frontend/src/ApplicationAnalysis.jsx) | Match analysis shown before tailoring. | App.jsx | main.py*, JobMatchScore.jsx, applicationAnalysis.css |
| F093 | [TailorResumeScreen.jsx](../frontend/src/TailorResumeScreen.jsx) | Screen for starting the AI tailoring. | App.jsx | tailorResumeScreen.css |
| F094 | [ResumeEditor.jsx](../frontend/src/ResumeEditor.jsx) | Drag-and-drop resume editor with live preview. | App.jsx, 1 test file | JobMatchScore.jsx, PdfPreview.jsx, pdfSettings.js, resumeEditor.css |
| F095 | [PdfPreview.jsx](../frontend/src/PdfPreview.jsx) | Renders the PDF preview in the browser. Loaded only when needed. | App.jsx, ResumeEditor.jsx, 1 test file | ResumePdf.jsx, pdfUtils.js |
| F096 | [ResumePdf.jsx](../frontend/src/ResumePdf.jsx) | PDF layout used by the preview. | PdfPreview.jsx, 1 test file | pdfSettings.js |
| F097 | [pdfSettings.js](../frontend/src/pdfSettings.js) | PDF fonts, colours and default settings. | ResumeEditor.jsx, ResumePdf.jsx | - |
| F098 | [pdfUtils.js](../frontend/src/pdfUtils.js) | Counts pages in a PDF. | PdfPreview.jsx, 1 test file | - |
| F099 | [ResumeVersionHistory.jsx](../frontend/src/ResumeVersionHistory.jsx) | Lists, compares and downloads resume versions. | App.jsx, 1 test file | main.py*, auth.js, documents.css |
| F100 | [MyApplications.jsx](../frontend/src/MyApplications.jsx) | Lists applications for review, approval, retry or cancellation. | App.jsx | job_applications/api.py*, emailAgent.css |
| F101 | [EmailAgentDashboard.jsx](../frontend/src/EmailAgentDashboard.jsx) | Inbox connections, interviews, drafts and follow-ups. | App.jsx | email_agent/api.py*, NangoConnectPanel.jsx, emailAgent.css, nangoConnect.css |
| F102 | [NangoConnectPanel.jsx](../frontend/src/NangoConnectPanel.jsx) | Connects accounts through Nango. | EmailAgentDashboard.jsx | nango_api.py*, auth.js |
| F103 | [DataExport.jsx](../frontend/src/DataExport.jsx) | Chooses data and downloads the ZIP. | App.jsx, 1 test file | main.py*, documents.css |

### 4.14 Frontend: styles, build and old files

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F104 | [styles.css](../frontend/css/styles.css) | Main styles. | index.legacy.html, main.jsx | - |
| F105 | [authGate.css](../frontend/src/authGate.css) | Login styles. | AuthGate.jsx | - |
| F106 | [documents.css](../frontend/src/documents.css) | Version history and export styles. | DataExport.jsx, ResumeVersionHistory.jsx | - |
| F107 | [emailAgent.css](../frontend/src/emailAgent.css) | Email and applications styles. | EmailAgentDashboard.jsx, MyApplications.jsx | - |
| F108 | [jobIntelligence.css](../frontend/src/jobIntelligence.css) | Research tab styles. | JobIntelligence.jsx | - |
| F109 | [jobMatchScore.css](../frontend/src/jobMatchScore.css) | Match score styles. | JobMatchScore.jsx | - |
| F110 | [applicationAnalysis.css](../frontend/src/applicationAnalysis.css) | Analysis styles. | ApplicationAnalysis.jsx | - |
| F111 | [tailorResumeScreen.css](../frontend/src/tailorResumeScreen.css) | Tailoring screen styles. | TailorResumeScreen.jsx | - |
| F112 | [resumeEditor.css](../frontend/src/resumeEditor.css) | Editor styles. | ResumeEditor.jsx | - |
| F113 | [nangoConnect.css](../frontend/src/nangoConnect.css) | Nango panel styles. | EmailAgentDashboard.jsx | - |
| F114 | [logo.png](../frontend/src/logo.png) | Logo on the login screen. | AuthGate.jsx | - |
| F115 | [vite.config.js](../frontend/vite.config.js) | Dev server, `/api` proxy, build and test settings. | - | - |
| F116 | [frontend/package.json](../frontend/package.json) | Frontend dependencies and scripts. | - | - |
| F117 | [frontend/package-lock.json](../frontend/package-lock.json) | Locked frontend versions. | - | - |
| F118 | [dist/index.html](../frontend/dist/index.html) | Built page. The backend serves this copy when it exists. | main.py* | - |
| F119 | [index-cvVBUyFd.js](../frontend/dist/assets/index-cvVBUyFd.js) | Built app code. | - | - |
| F120 | [index-CokKrzKR.css](../frontend/dist/assets/index-CokKrzKR.css) | Built styles. | - | - |
| F121 | [PdfPreview-BZzg6W6g.js](../frontend/dist/assets/PdfPreview-BZzg6W6g.js) | Built PDF preview. | - | - |
| F122 | [index.legacy.html](../frontend/index.legacy.html) | **Old.** Previous page that compiled JSX in the browser. | - | styles.css, App.jsx |
| F123 | [app.js](../frontend/js/app.js) | **Old.** Previous non-React frontend. No page loads it. | - | - |

### 4.15 Browser extension

Fills in forms on employer sites.

| ID | File | What it does | Used by | Uses |
|---|---|---|---|---|
| F124 | [manifest.json](../frontend/extension/manifest.json) | Permissions, allowed sites and entry files. | - | background.js*, content.js*, options.html* |
| F125 | [content.js](../frontend/extension/content.js) | Runs on the job form: reads fields, fills them, attaches the resume and submits after approval. | manifest.json*, 1 test file | background.js* |
| F126 | [background.js](../frontend/extension/background.js) | Sends all extension calls to the backend and holds the settings. | content.js*, manifest.json* | job_applications/api.py* |
| F127 | [options.html](../frontend/extension/options.html) | Settings page. | manifest.json* | options.js |
| F128 | [options.js](../frontend/extension/options.js) | Saves the settings. | options.html | - |
| F129 | [content.test.js](../frontend/extension/tests/content.test.js) | Tests for `content.js`. Excluded by the Vite config, so CI does not run them. | - | content.js |

### 4.16 Backend tests

| ID | File | Checks | Uses |
|---|---|---|---|
| F130 | [conftest.py](../backend/tests/conftest.py) | Test setup: uses a temporary database and refuses remote ones. | - |
| F131 | [helpers.py](../backend/tests/helpers.py) | Signed-in test client. | context.py, main.py |
| F132 | [sample_devops_resume.txt](../backend/tests/sample_devops_resume.txt) | Sample resume text. | - |
| F133 | [test_auth_isolation.py](../backend/tests/test_auth_isolation.py) | Users cannot see each other's data; cron and admin protection. | auth.py, database.py, main.py, user_store.py |
| F134 | [test_auth_service.py](../backend/tests/test_auth_service.py) | Passwords, tokens and login limits. | auth_service.py, database.py, main.py |
| F135 | [test_career_agent.py](../backend/tests/test_career_agent.py) | Agent loop and tools. | career_agent.py, backend/llm.py |
| F136 | [test_career_chat.py](../backend/tests/test_career_chat.py) | Fixed chat pipeline. | career_chat_service.py |
| F137 | [test_claim_guard.py](../backend/tests/test_claim_guard.py) | Added facts are caught. | claim_guard.py |
| F138 | [test_database.py](../backend/tests/test_database.py) | Job storage. | database.py |
| F139 | [test_discover_employers.py](../backend/tests/test_discover_employers.py) | Employer discovery script. | - |
| F140 | [test_email_agent.py](../backend/tests/test_email_agent.py) | Email flow with a fake provider. | database.py, classifier.py, monitor.py, providers.py, email_agent/service.py |
| F141 | [test_email_agent_gmail.py](../backend/tests/test_email_agent_gmail.py) | Gmail client, token encryption and monitor. | database.py, classifier.py, crypto.py, monitor.py, providers.py, email_agent/service.py |
| F142 | [test_job_applications.py](../backend/tests/test_job_applications.py) | Application flow and email hand-off. | database.py, email_agent/service.py, mapper.py, job_applications/service.py, verifier.py |
| F143 | [test_job_detail_content.py](../backend/tests/test_job_detail_content.py) | Job URLs, locations and hiring pages. | database.py, research.py, job_intelligence/service.py, job_normalizer.py |
| F144 | [test_job_intelligence.py](../backend/tests/test_job_intelligence.py) | Research and safe fetching. | database.py, analysis.py, fetcher.py, research.py, job_intelligence/service.py, job_match_analysis_service.py |
| F145 | [test_job_lifecycle.py](../backend/tests/test_job_lifecycle.py) | Closing old jobs and adding companies. | database.py, scheduler.py, greenhouse.py, scraper_manager.py |
| F146 | [test_job_match_analysis.py](../backend/tests/test_job_match_analysis.py) | Resume and job comparison. | job_match_analysis_service.py |
| F147 | [test_models.py](../backend/tests/test_models.py) | SQLAlchemy tables. | models.py |
| F148 | [test_multi_domain_resumes.py](../backend/tests/test_multi_domain_resumes.py) | Resumes outside software. | recommendation_service.py, resume_service.py |
| F149 | [test_nango_integration.py](../backend/tests/test_nango_integration.py) | Nango routes and ownership. | context.py, nango_api.py, nango_service.py |
| F150 | [test_no_invented_defaults.py](../backend/tests/test_no_invented_defaults.py) | No made-up default data. | main.py, resume_service.py, job_normalizer.py, scraper_manager.py, helpers.py |
| F151 | [test_no_synthetic_fallbacks.py](../backend/tests/test_no_synthetic_fallbacks.py) | Scrapers never return fake jobs. | ashby.py, breezyhr.py, greenhouse.py, lever.py, oracle_cloud.py, pinpoint.py, workable.py, workday.py |
| F152 | [test_normalizer.py](../backend/tests/test_normalizer.py) | UK location filter. | job_normalizer.py |
| F153 | [test_profile_strength.py](../backend/tests/test_profile_strength.py) | Profile score. | profile_strength_service.py, resume_service.py |
| F154 | [test_recommendations.py](../backend/tests/test_recommendations.py) | Job ranking. | recommendation_service.py |
| F155 | [test_resume_generation.py](../backend/tests/test_resume_generation.py) | Tailoring and file output. | database.py, resume_generation_service.py |
| F156 | [test_resume_section_extraction.py](../backend/tests/test_resume_section_extraction.py) | Resume parsing. | database.py, main.py, resume_service.py, user_store.py |
| F157 | [test_resume_versions_export.py](../backend/tests/test_resume_versions_export.py) | Versions and export. | database.py, export_service.py, main.py, resume_generation_service.py, resume_service.py, helpers.py, user_store.py |
| F158 | [test_rewrite_section_draft.py](../backend/tests/test_rewrite_section_draft.py) | Section rewrite. | resume_generation_service.py |
| F159 | [test_scraper_manager.py](../backend/tests/test_scraper_manager.py) | Scraper manager. | scraper_manager.py |
| F160 | [test_scrapers_parsing.py](../backend/tests/test_scrapers_parsing.py) | Parsing for each platform. | ashby.py, breezyhr.py, greenhouse.py, job_normalizer.py, lever.py, oracle_cloud.py, pinpoint.py, workable.py, workday.py |
| F161 | [test_skill_matching.py](../backend/tests/test_skill_matching.py) | Skill matching. | skill_catalog.py, skill_matching.py |
| F162 | [test_sponsor_service.py](../backend/tests/test_sponsor_service.py) | Sponsor matching. | sponsor_service.py |
| F163 | [test_sqlalchemy_db.py](../backend/tests/test_sqlalchemy_db.py) | SQLAlchemy engine. | sqlalchemy_db.py |
| F164 | [test_workable.py](../backend/tests/test_workable.py) | Workable scraper. | workable.py |
| F165 | [test_calibration.py](../backend/tests/test_calibration.py) | **No tests.** Script that prints scores. | database.py, recommendation_service.py |
| F166 | [test_inspect_marcus.py](../backend/tests/test_inspect_marcus.py) | **No tests.** Script that prints matches. | database.py, recommendation_service.py |
| F167 | [test_parse_devops.py](../backend/tests/test_parse_devops.py) | **No tests.** Script that prints parsed output. | resume_service.py, sample_devops_resume.txt* |
| F168 | [test_precise_title.py](../backend/tests/test_precise_title.py) | **No tests.** Script that prints title matches. | database.py |
| F169 | [test_revised_formula.py](../backend/tests/test_revised_formula.py) | **No tests.** Script that prints scores. | database.py, recommendation_service.py |
| F170 | [check_scores.py](../backend/tests/check_scores.py) | Manual script. Needs a running server. | database.py, recommendation_service.py |
| F171 | [check_target_roles.py](../backend/tests/check_target_roles.py) | Manual script. Needs a running server. | - |

### 4.17 Frontend tests

| ID | File | Checks | Uses |
|---|---|---|---|
| F172 | [App.test.jsx](../frontend/src/App.test.jsx) | Main app flows. | App.jsx |
| F173 | [AuthGate.test.jsx](../frontend/src/AuthGate.test.jsx) | Login screen. | AuthGate.jsx |
| F174 | [auth.test.js](../frontend/src/auth.test.js) | Session and token refresh. | auth.js |
| F175 | [Documents.test.jsx](../frontend/src/Documents.test.jsx) | Version history and export. | DataExport.jsx, ResumeVersionHistory.jsx |
| F176 | [PdfPreview.test.jsx](../frontend/src/PdfPreview.test.jsx) | PDF preview. | PdfPreview.jsx |
| F177 | [ProfileStrengthMeter.test.jsx](../frontend/src/ProfileStrengthMeter.test.jsx) | Profile score display. | App.jsx |
| F178 | [ResumeEditor.test.jsx](../frontend/src/ResumeEditor.test.jsx) | Resume editor. | ResumeEditor.jsx |
| F179 | [ResumePdf.test.jsx](../frontend/src/ResumePdf.test.jsx) | PDF layout and page count. | ResumePdf.jsx, pdfUtils.js |

### 4.18 Project settings and documents

| ID | File | What it does |
|---|---|---|
| F180 | [README.md](../README.md) | Project overview and setup. |
| F181 | [.env.example](../.env.example) | List of environment variables. |
| F182 | [.gitignore](../.gitignore) | Files kept out of git, including databases and resumes. |
| F183 | [ci.yml](../.github/workflows/ci.yml) | CI: backend tests, frontend tests and frontend build. |
| F184 | [requirements.txt](../requirements.txt) | Backend dependencies. |
| F185 | [requirements-dev.txt](../requirements-dev.txt) | Adds test dependencies. |
| F186 | [package.json](../package.json) | Root build command, which calls the frontend build. |
| F187 | [package-lock.json](../package-lock.json) | Root lock file. |
| F188 | [vercel.json](../vercel.json) | Vercel build, routes and two daily cron jobs. |
| F189 | [HANDOFF.md](../docs/HANDOFF.md) | Handover notes and known issues. |
| F190 | [next.md](../docs/next.md) | Progress log and to-do list. |
| F191 | [generate_all_feature_uis.py](../docs/generate_all_feature_uis.py) | Draws the feature images below. |
| F192 | [generate_professional_docs_pdf.py](../docs/generate_professional_docs_pdf.py) | Builds the features PDF. |
| F193 | [cafy-agent-up-to-date-features-and-pipelines.pdf](../docs/cafy-agent-up-to-date-features-and-pipelines.pdf) | Generated features document. |
| F194 | [backend-complete-logic-with-diagrams.pdf](../docs/backend-complete-logic-with-diagrams.pdf) | Backend logic document. |
| F195 | [diag_overview.png](../docs/doc_assets/diag_overview.png) | Overview diagram. |
| F196 | [diag_parser.png](../docs/doc_assets/diag_parser.png) | Parser diagram. |
| F197 | [diag_guardrail.png](../docs/doc_assets/diag_guardrail.png) | Guardrail diagram. |
| F198 | [ui_feature_job_directory.png](../docs/doc_assets/ui_feature_job_directory.png) | Job directory image. |
| F199 | [ui_feature_application_tracker.png](../docs/doc_assets/ui_feature_application_tracker.png) | Application tracker image. |
| F200 | [ui_feature_email_agent.png](../docs/doc_assets/ui_feature_email_agent.png) | Email agent image. |
| F201 | [ui_feature_sponsor_directory.png](../docs/doc_assets/ui_feature_sponsor_directory.png) | Sponsor directory image. |
| F202 | [ui_feature_career_chatbot.png](../docs/doc_assets/ui_feature_career_chatbot.png) | Chatbot image. |

## 5. Problems found while mapping

Nothing has been changed. Mark each one fix, keep or remove.

| # | Problem | Files | Suggestion |
|---|---|---|---|
| P1 | Saved jobs live only in browser memory, so a page refresh clears them. | `App.jsx` (`pipelineJobIds`) | Fix: store them per user |
| P2 | Job alerts are written but not connected. The screen says "not available yet". | `job_alerts.py`, `App.jsx` | Connect or remove |
| P3 | Three routes and three request models are defined twice: resume update, profile strength and pre-analysis. The first route is the one used. | `main.py` | Remove the second copies |
| P4 | Two database definitions exist. The app uses `database.py`; Alembic covers only the account tables. | `database.py`, `models.py`, `sqlalchemy_db.py`, `alembic/` | Choose one |
| P5 | `user_integrations` is created but never read or written. | `database.py`, `nango_service.py` | Use or remove |
| P6 | The old frontend is still in the repository. | `index.legacy.html`, `js/app.js` | Remove |
| P7 | Five `test_*.py` files contain no tests. They run as scripts whenever pytest loads them. | See section 4 "Backend tests" | Move to `scripts/` or delete |
| P8 | The extension tests are excluded from the Vite test run, so CI never runs them. | `vite.config.js`, `ci.yml` | Add a CI step |
| P9 | The built frontend is committed and is served before the source, so it can be out of date. | `frontend/dist`, `main.py` | Build it during deployment |
| P10 | An application is stored in two tables with separate statuses. | `job_applications`, `applications` | Decide which one is the main record |
| P11 | The ranking and match-analysis files import each other. | `recommendation_service.py`, `job_match_analysis_service.py` | Move the shared helpers to a third file |
| P12 | The README says email connects by IMAP. The code supports Gmail and Outlook OAuth only. | `README.md`, `providers.py` | Correct the README |
