# Research material

Background and publication-oriented writing about the platform. **None of this is needed to work on the code**, and these files are point-in-time snapshots: where they disagree with the code or with [`../ARCHITECTURE.md`](../ARCHITECTURE.md), trust those instead.

| File | What it is | Snapshot |
|---|---|---|
| [`OVERVIEW_REPORT.md`](OVERVIEW_REPORT.md) | Non-technical overview for mentors and stakeholders | 2026-12 |
| [`RESEARCH_BRIEF.md`](RESEARCH_BRIEF.md) | Baseline system plus proposed research contributions (not implemented) | 2026-12-16 |
| [`BACKEND_BRIEF.md`](BACKEND_BRIEF.md) | Backend walkthrough and completeness assessment. Predates versioned migrations, so its "no migrations" note is out of date | 2026-12-16 |
| [`DEVELOPMENT_ROADMAP.md`](DEVELOPMENT_ROADMAP.md) | R&D feature plan and literature review | 2026-08 |
| [`RESEARCH_DIRECTIONS.pdf`](RESEARCH_DIRECTIONS.pdf) | Earlier two-invention framing | 2026-12-03 |
| [`DOCUMENTATION.md`](DOCUMENTATION.md) / [`.tex`](DOCUMENTATION.tex) | The research and backend briefs compiled into one document; `diagrams/` holds its figures | 2026-12-16 |

To build the PDF: `cd docs/research && latexmk -xelatex DOCUMENTATION.tex`. Build output is gitignored.
