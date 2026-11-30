-- q5: EMEA Customer Support, monthly terminations / regrettable / headcount
SELECT cast(month_start AS date) m, sum(active_headcount) hc, sum(hires) hires, sum(terminations) t, sum(regrettable_terminations) rt
FROM app_demo_catalog.people_demo.gold_fact_headcount_snapshot
WHERE region = 'EMEA' AND department = 'CustomerSupport' AND month_start >= '2025-07-01'
GROUP BY 1 ORDER BY 1;

-- q5: org events in scope
SELECT event_date, event_type, description, approved_by_role
FROM app_demo_catalog.people_demo.gold_org_event_timeline
WHERE event_date >= '2025-07-01' AND region_scope IN ('EMEA','Global') AND department_scope IN ('CustomerSupport','All')
ORDER BY event_date;

-- q5: sick leave rate trend
SELECT cast(month_start AS date) m, try_divide(sum(sick_leave_hours), sum(paid_hours_proxy)) sick_rate
FROM app_demo_catalog.people_demo.gold_fact_absence_monthly
WHERE region = 'EMEA' AND department = 'CustomerSupport' AND month_start BETWEEN '2025-09-01' AND '2026-02-01'
GROUP BY 1 ORDER BY 1;
