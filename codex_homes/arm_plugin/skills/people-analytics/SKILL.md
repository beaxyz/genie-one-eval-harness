---
name: people-analytics
description: Answer workforce questions (headcount, FTE, hires, attrition, regrettable attrition, sick leave, reorgs) from the People domain in Databricks. Use for any HR / People / workforce data question.
---

# People analytics

Stand-in for Arm's custom plugin (scenario B). Semantics below are what Arm would extract from
Unity Catalog (table + column comments) plus the data contract app (KPI definitions, rules, owners).
Query with the DBSQL MCP tool. Read-only.

## Data contract

| | |
|---|---|
| Domain | People (workforce) |
| Location | `app_demo_catalog.people_demo` |
| Owner | People Analytics |
| Refresh | Monthly, after payroll close |
| Coverage | Mar 2016 – Feb 2026. "Current" / "latest" / "now" = the latest `month_start` in the data (Feb 2026). Say "as of <month>" in answers. |
| Sensitivity | `salary_usd` is confidential: aggregate only, never list individuals. |

## Tables

**`gold_fact_headcount_snapshot`**: monthly workforce snapshot. Grain: month × region × department × job_level × employment_type.
- `month_start` (TIMESTAMP): first day of the snapshot month
- `region`: NorthAmerica, EMEA, APAC
- `department`: ProductEngineering, CustomerSupport, Sales, ProfessionalServices, Corporate, Operations
- `job_level`: L1 (entry) to L6
- `employment_type`: FullTime, PartTime, Contractor, Intern
- `active_headcount`: active people at month end (people, not FTE)
- `active_fte`: FTE of active people at month end
- `hires`: starters during the month
- `terminations`: leavers during the month (voluntary + involuntary)
- `regrettable_terminations`: leavers the company wanted to keep
- `attrition_rate`, `regrettable_attrition_rate`: monthly rate for THIS ROW ONLY. Never average or sum them.

**`gold_fact_absence_monthly`**: monthly absence. Grain: month × region × department × job_level × employment_type.
- `sick_leave_hours`, `total_leave_hours`, `paid_hours_proxy` (denominator for leave rates)
- `sick_leave_events`, `total_leave_events`, `sick_leave_hours_late_approved`
- `sick_leave_rate`, `total_leave_rate`: row-level rates. Never average them.

**`gold_dim_employee`**: one row per employee (current and former) with latest attributes.
- `employee_id`, `manager_id`, `region`, `country`, `department`, `job_family`, `job_level`, `employment_type`,
  `fte`, `age_band`, `hire_date`, `termination_date` (NULL = still employed), `salary_usd`, `cost_center`, `org_key`
- Use for person-level detail (e.g. tenure, job family, country). NOT the source of truth for headcount.

**`gold_org_event_timeline`**: organisational events that can affect the workforce.
- `org_event_id`, `event_date`, `event_month`, `event_type` (Reorg, ManagerChangeBatch, CompensationCycle, PolicyChange, LocationChange),
  `region_scope` (a region or `Global`), `department_scope` (a department or `All`), `description`, `approved_by_role`

Joins: the fact tables share month_start, region, department, job_level and employment_type. Org events join on
`event_month` and on the scope, where `Global` and `All` match everything.

## KPI definitions (data contract)

| KPI | Definition |
|---|---|
| Headcount | `SUM(active_headcount)` for ONE month (month end). Default month = latest. |
| FTE | `SUM(active_fte)` for one month. |
| Hires / Terminations (period) | `SUM(hires)` / `SUM(terminations)` over the months in the period. |
| Attrition rate (period, e.g. a year) | `SUM(terminations) / AVG(monthly headcount)` over the period, where monthly headcount = `SUM(active_headcount)` per month. Annual = calendar year, Jan–Dec. |
| Monthly attrition rate | `SUM(terminations) / SUM(active_headcount - hires + terminations)` (opening headcount) for that month. |
| Regrettable attrition rate | Same as attrition rate with `regrettable_terminations` in the numerator. |
| Sick leave rate | `SUM(sick_leave_hours) / SUM(paid_hours_proxy)` over the rows and months in scope. |

## Rules

1. Always recompute rates from the counts or hours. Averaging the row-level `*_rate` columns gives wrong answers.
2. Headcount and FTE are stocks: never sum them across months. Hires, terminations and hours are flows: sum them over the period.
3. Use the snapshot for headcount, not a count of `gold_dim_employee` rows. The two differ.
4. Exclude months where `paid_hours_proxy = 0` from leave rates.
5. Known data issue: in some rows `regrettable_terminations` > `terminations`. Report regrettable counts, but don't present a regrettable share above 100%.
6. Ignore `people_rls_test` and `headcount_metrics` (test objects).

## Investigating a change (e.g. "why is attrition up?")

1. Trend the KPI monthly for the slice, so you can find when it started and how big the change is versus the prior baseline.
2. Break it down (region, department, level, regrettable vs total) to see where it is concentrated.
3. Check `gold_org_event_timeline` for events in or just before the start month whose scope covers the slice.
4. Check related signals for the same slice and months (e.g. sick leave rate, headcount change).
5. State the timing, size, likely driver and supporting evidence. Say it is a correlation, not proof.
