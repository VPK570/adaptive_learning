# Porting VIT Collab Hub features

This guide is for contributors bringing features from
[VIT Collab Hub](https://github.com/YashSarode1224/VIT-COLLAB-HUB) into this platform.

We **port, we don't merge**. Collab Hub runs on Firebase Auth, Firestore, Express and vanilla JS.
Here it's FastAPI, SurrealDB and Next.js 16. Carry over the logic, prompts and tests, and rewrite
everything else against the pieces below. No Firebase, Groq, Express or Ollama code should land here.

## What the base already gives you

| Need | Use | Where |
|---|---|---|
| Feature flag | `COLLAB_ENABLED` (default `false`) | `backend/app/config.py`, `.env.example` |
| Mount routes | `router` (404s while the flag is off) | `backend/app/routers/collab.py` |
| Projects and members | `create_project`, `get_project`, `add_member`, `join_by_code`, `remove_member`, `list_members`, `list_projects_for_user`, `serialize_project` | `backend/app/collab.py` |
| Access control | `Depends(require_project_member("owner", ...))` on any `/{project_id}` route; `ensure_project_access(user, id, roles)` elsewhere | `backend/app/collab.py` |
| Notifications | `notify(email, kind, title, body, link, dedupe_key)`, `list_notifications`, `unread_count`, `mark_read` | `backend/app/collab.py` |
| Profile fields | `skills`, `github_username`, `reg_no`, `bio` on `GET/PUT /users/me` | `backend/app/routers/users.py` |
| Test fixtures | `make_user`, `seed_project`, `collab_enabled`, `auth_headers()` | `backend/tests/conftest.py` |
| Frontend types and flag | `Project`, `ProjectMember`, `AppNotification`, `useCollabEnabled()` | `new_frontend/src/lib/api/collab.ts` |
| Pages | `/student/projects`, `/faculty/projects` (placeholder `ProjectsHome`) | `new_frontend/src/app/` |
| Proxy | `/collab`, `/projects`, `/notifications` already routed to the backend (Next rewrites and Caddy) | `new_frontend/backend-routes.json`, `Caddyfile` |

Run locally with `COLLAB_ENABLED=true` in `backend/.env`. The **Projects** link then shows in the sidebar.

## Data model

- `project`: `project_id` (uuid), `title`, `description`, `kind` (`student` | `faculty`), `status` (`active` | `completed` | `archived`), `owner_email`, optional `course_code`, `topic_names[]`, `required_skills[]`, `max_members`, unique 6-character `join_code`.
- `project_member`: `project_id`, `user_email`, `role` (`owner` | `member` | `mentor`), `seat`. It's unique per (project, user). Owners and members each hold a numbered seat (`"1"`..`max_members`), and (project, seat) is unique, which is how the team-size cap holds when people join at the same moment. Mentors get `mentor:<email>` and don't count toward the cap. **Always add members through `add_member`**, and never `CREATE project_member` directly.
- `notification`: `user_email`, `kind`, `title`, `body`, `link`, `dedupe_key`, `open_dedupe_key`, `read`. `open_dedupe_key` is the dedupe key while the notification is unread; a unique index on (user, open_dedupe_key) keeps `notify` race-free. Always notify through `notify()`.
- A project linked to a course is deleted with that course, and deleting a project deletes its members (`course_cascade_delete`, `project_cascade_delete`, `COURSE_SCOPED_TABLES`).
- Users are identified by **email** everywhere, matching `enrollment.student_id` and `course.owner_email`.
- Admins can access every project. Faculty who own a project's `course_code` count as its mentors. Anyone else with no role on a project gets `404`, the same as for a missing project; `403` means they are on the project but not in the required role.

## Rules

1. **Schema** goes in a new numbered migration `backend/app/migrations/NNNN_slug.py` (see `0003_collab.py`), as idempotent `DEFINE ... IF NOT EXISTS`. Never edit an applied migration. Add new tables to `_CLEANUP_TABLES` in `tests/conftest.py`; a table with a `course_code` must also be added to `COURSE_SCOPED_TABLES` and the course cascade. New backend path prefixes go in `new_frontend/backend-routes.json` and the `Caddyfile` `@api` matcher.
2. **Data access** goes through `app/collab.py`, or a new `app/<feature>.py` module. Keep routers thin and keep SurrealQL out of them where you can. Always use `$params`, and never format user input into a query.
3. **Auth**: every collab route sits on `collab.router`, and project-scoped routes use `require_project_member`. Never trust a client-sent email or role. Take it from `get_current_user_from_request`.
4. **LLM calls** go through `app.provider_router` (Gemini or self-hosted). Port Collab Hub's prompts, not its Groq client. Parse model JSON with `app/llm_json.py`. Deterministic scoring comes first, and the LLM only explains or re-ranks.
5. **Background work** (GitHub sync, AI code review) is a Celery task in `app/tasks.py`, never a request handler.
6. **Real-time**: no Firestore listeners. Poll with react-query `refetchInterval` for now.
7. **Frontend**: TypeScript, CSS modules and the variables in `globals.css`. No Tailwind and no new UI libraries without asking. Reuse `AppShell`, `Modal`, `DataTable`, `Badge` and `Toast`. API calls go in `src/lib/api/collab.ts`.
8. **Style**: ruff (line length 120). `npm run build` must pass, because it type-checks.
9. **Out of scope**: hackathons and the club role, direct messages and chat, case studies, and the 5-agent Ollama server.

## Definition of done (per PR)

- One issue per PR, branched from `main`, titled `feat(collab): ...`.
- Backend tests for new logic, including access-denied cases. `ruff check .` and `pytest tests/` pass.
- `npm run lint` and `npm run build` pass.
- Screenshots for UI changes, and the PR template filled in.
- With `COLLAB_ENABLED=false`, the app behaves exactly as before.

## Porting map

| Collab Hub source | Port to |
|---|---|
| `backend/services/descriptionService.js` | `app/collab_ai.py` → `POST /projects/describe` |
| `backend/services/recommendationService.js` | `app/collab_ai.py` (score skills + `knowledge_state` mastery) |
| `backend/services/taskService.js`, `milestoneService.js` | `app/collab_tasks.py` (+ `tests/taskService.test.js` cases) |
| `backend/services/rubricService.js`, `evaluationService.js` | `app/evaluation.py` |
| `backend/services/notificationService.js` | already covered by `collab.notify` |
| `backend/services/healthService.js` | `app/project_health.py` |
| `backend/services/reportService.js` | `app/collab_reports.py` |
| `features/core/js/skills-db.js` | `new_frontend/src/lib/skills.ts` |
| `features/student/*`, `features/admin/*` pages | `new_frontend/src/app/{student,faculty}/projects/**` |
