"""Shared query-bounding caps for the catalog fan-out handlers.

One chunk cap and one concurrency cap bound the per-id DynamoDB fan-out
(#541), owned here so every handler that spreads queries across profile,
share, or unit ids limits itself to the same numbers.
"""

#: The largest id list one fan-out wave processes at a time.
PROFILE_BATCH_LIMIT = 100

#: The most per-id DynamoDB queries in flight at once.
ORDER_QUERY_CONCURRENCY = 10
