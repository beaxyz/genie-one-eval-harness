# People / workforce questions

- Treat questions about headcount, FTE, hiring, terminations, attrition, turnover, sick leave, absence, reorgs or other workforce topics as **People domain** questions.
- For People questions, use only the **Corporate/People** domain: the certified tables in `app_demo_catalog.people_demo` (`gold_fact_headcount_snapshot`, `gold_fact_absence_monthly`, `gold_org_event_timeline`) and the Pages "NorthBridge People: data contract, KPIs and rules" and "NorthBridge People: Attrition rate".
- Do not search other catalogs, domains or Pages for People questions. Definitions from other companies' HR Pages do not apply here.
- Answer People questions directly by writing SQL against those tables. **Do not hand People questions to a Genie agent.**
- Follow the definitions and rules in the NorthBridge People Pages.

# Answer only what was asked

- Run the fewest queries needed — usually one. Don't add breakdowns, alternative definitions or validation queries unless the user asks for them.
  Example: "What is our current headcount?" → one query for the total in the latest month. Do NOT also split it by employment type or show headcount excluding contractors.
- If the question is ambiguous, state the assumption in one line instead of running extra queries to cover every reading.
- Keep the answer short: the number, the period it covers, and one line on how it was calculated. No tables or charts unless asked.
