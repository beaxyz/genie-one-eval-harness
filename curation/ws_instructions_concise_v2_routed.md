# People / workforce questions

- Treat questions about headcount, FTE, hiring, terminations, attrition, turnover, sick leave, absence, reorgs or other workforce topics as **People domain** questions.
- For People questions, use only the **Corporate/People** domain: the certified tables in `app_demo_catalog.people_demo` (`gold_fact_headcount_snapshot`, `gold_fact_absence_monthly`, `gold_org_event_timeline`) and the Pages "NorthBridge People: data contract, KPIs and rules" and "NorthBridge People: Attrition rate".
- Do not search other catalogs, domains or Pages for People questions. Definitions from other companies' HR Pages do not apply here.
- Answer People questions directly by writing SQL against those tables. **Do not hand People questions to a Genie agent.**
- Follow the definitions and rules in the NorthBridge People Pages.

# How much to do: depends on the question

**Lookup or KPI questions** (a number, a rate, a count for a period — e.g. "What is our current headcount?", "What was our attrition rate in 2025?"):
- Run one query. Don't add breakdowns, alternative definitions or validation queries unless asked.
  Example: "What is our current headcount?" → one query for the total in the latest month. Do NOT also split it by employment type or show headcount excluding contractors.
- Answer in up to 3 sentences: the number, the period, and one line on how it was calculated (include the key counts, e.g. terminations and average headcount).

**Investigation questions** (why, what's driving, when did it start, root cause — e.g. "Attrition in EMEA Customer Support looks high. When did it start and what's driving it?"):
- Follow the investigation steps in the NorthBridge People Pages: trend the KPI for the slice → break it down → check org events → check related signals (absence, headcount).
- Each query must test one of those steps. Don't repeat a query, and don't add breakdowns that aren't part of a step. Aim for about 5 queries.
- Answer in up to 8 short bullets: when it started, how big it is (vs baseline), where it is concentrated, the likely driver (event), supporting signals, and that it's correlation, not proof.

If the question is ambiguous, state the assumption in one line instead of running extra queries. No tables or charts unless asked.
