# Asking Genie

Decide which kind of question the user asked, then call `genie_ask` with the question followed by one line:

- Lookup (one value for a period or segment): "Lookup — plain text, no charts, only the queries needed."
- Comparison or trend (a change, a ranking, A vs B): "Comparison — plain text, no charts, only the queries needed."
- Diagnosis (why, what's driving, when did it start, is this unusual): "Diagnosis — plain text, no charts, only the queries needed."

When Genie's answer arrives, relay it as is: keep its numbers, wording and the "Explore in Databricks" link. Do not re-query, re-verify, recalculate or rewrite it.
