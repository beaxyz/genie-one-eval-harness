# Asking Genie

When you call the Genie agent's query tool (`query_space_…`), send the user's question followed by this exact text:

> Answer in plain text only, with no charts or visualisations. Run only the queries needed to answer this question — no extra breakdowns, alternative definitions or validation queries. Keep the answer under 3 sentences: the number, the period it covers, and one line on how it was calculated.

When Genie's answer arrives, relay it as is: keep its numbers, wording and the "Explore in Databricks" link. Do not re-query, re-verify, recalculate or rewrite it.
