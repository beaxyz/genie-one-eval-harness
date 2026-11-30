-- 1) One row per Genie One answer from the eval (Codex -> Genie One MCP), with the time split
WITH spans AS (
  SELECT *,
         attributes:['databricks.genie.response_id']::string AS response_id
  FROM uaigw_fe.uaigw_schema.unity_gateway_otel_spans
  WHERE date >= current_date() - INTERVAL 7 DAYS
    AND attributes:workspace_id::string = '7474647395798045'
),
roots AS (
  SELECT trace_id, response_id, start_time_unix_nano AS t0, end_time_unix_nano AS t1,
         time AS asked_at,
         attributes:['databricks.genie.channel']::string AS channel,
         attributes:['databricks.genie.status']::string AS status,
         variant_get(parse_json(attributes:['gen_ai.input.messages']::string), '$[0].parts[0].content', 'string') AS question
  FROM spans
  WHERE name = 'invoke_agent GenieOne'
    AND attributes:['databricks.genie.channel']::string = 'managed_mcp_server'
),
tools AS (
  SELECT trace_id,
         count_if(name = 'execute_tool execute_sql_query') AS sql_queries,
         count_if(name = 'execute_tool ask_genie_space')   AS agent_calls,
         min(start_time_unix_nano) AS first_tool,
         max(end_time_unix_nano)   AS last_tool
  FROM spans
  WHERE name LIKE 'execute_tool %'
  GROUP BY trace_id
)
SELECT r.asked_at,
       split(r.question, '\n')[0]                              AS question,
       r.status,
       round((r.t1 - r.t0) / 1e9, 1)                           AS genie_total_s,
       round((coalesce(t.first_tool, r.t1) - r.t0) / 1e9, 1)   AS search_and_plan_s,
       round((t.last_tool - t.first_tool) / 1e9, 1)            AS querying_s,
       round((r.t1 - coalesce(t.last_tool, r.t1)) / 1e9, 1)    AS writing_s,
       coalesce(t.sql_queries, 0)                              AS sql_queries,
       coalesce(t.agent_calls, 0)                              AS agent_calls,
       r.response_id
FROM roots r LEFT JOIN tools t USING (trace_id)
ORDER BY r.asked_at DESC;
