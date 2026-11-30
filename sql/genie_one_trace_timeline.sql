-- 2) Step-by-step timeline for ONE Genie One answer: every span, when it started, how long, and the SQL it ran
WITH spans AS (
  SELECT * FROM uaigw_fe.uaigw_schema.unity_gateway_otel_spans
  WHERE date >= current_date() - INTERVAL 7 DAYS
),
root AS (
  SELECT trace_id, start_time_unix_nano AS t0
  FROM spans
  WHERE name = 'invoke_agent GenieOne'
    AND attributes:['databricks.genie.response_id']::string = :response_id   -- paste a response_id from query 1
)
SELECT s.name                                                   AS step,
       round((s.start_time_unix_nano - r.t0) / 1e9, 1)          AS starts_at_s,
       round((s.end_time_unix_nano - s.start_time_unix_nano) / 1e9, 1) AS duration_s,
       CASE WHEN s.name = 'invoke_agent GenieOne'
            THEN split(variant_get(parse_json(s.attributes:['gen_ai.input.messages']::string), '$[0].parts[0].content', 'string'), '\n')[0]
            ELSE variant_get(parse_json(s.attributes:['gen_ai.tool.call.arguments']::string), '$.query', 'string') END AS question_or_sql
FROM spans s JOIN root r USING (trace_id)
ORDER BY s.start_time_unix_nano;
