# FDE notes

Mentor reference draft, 29 Nov 2026. To practise aloud and rewrite in my own words.

## 1. Data flow in 60 seconds
Three CSV files arrive each day from Northgate: accounts, billing queries and query reviews.
First, Python checks every row against six agreed rules and gives each row exactly one route,
with a rule ID and a reason, so nothing is ever dropped silently.
Rows that pass go into trusted MySQL tables, one table per grain. Rows where two sources disagree,
like a meter reading, go to a review queue for a person. Rejected rows stay in the route log with
the reason. Old extracts still load, but carry a stale flag.
MySQL is the safety net: keys and CHECK constraints refuse a bad row even if the Python has a bug.
Rerunning the same files adds nothing, and a changed row is never overwritten silently: it pauses.
Finally, a load report tells the manager what loaded, what didn't and why, and which questions
can be answered today, with caveats.

## 2. Top 3 production risks and how the design contains them
1. Risk: wrong numbers reach the manager, e.g. counting review events as queries (Q12 has two
   reviews), or quoting a database client's estimated row count.
   Contained by: every question in docs/questions.md states its grain and uses COUNT(DISTINCT)
   where needed; integration tests check the documented answers.
2. Risk: bad or changed data is published, e.g. a day-first date "fixed" by guessing, or a re-sent
   export overwriting yesterday's trusted rows.
   Contained by: rules reject rather than repair; a row hash detects changes and pauses instead of
   overwriting; one transaction per run means a failure writes nothing.
3. Risk: a broken export or bad credentials stop the load without anyone noticing what happened.
   Contained by: a missing column pauses only the affected file and its dependants; failures give
   one clear message with no traceback; every run is recorded in load_runs.

## 3. When this design fits, and when it doesn't
Fits: small to medium daily batch files, rules that are exact and agreed, and a need for numbers
that can be traced back to a source row.
Doesn't fit yet: real-time feeds, very large volumes (needs a proper ETL or warehouse tool), or
fuzzy judgements like "is this text really a refund?" (that is a person's or a model's job).

## 4. Update for the billing operations manager
1. We built a daily check that loads your three billing exports into a database, so every number
   can be traced back to a source row.
2. In today's test data it trusted 7 queries, sent 1 meter-reading disagreement to a person, and
   rejected 5 with a reason for each (missing IDs, a duplicate, a dispute with no account, and a
   bad date).
3. You can trust today's counts by query type and the review queue. Running the same file twice
   does not double-count.
4. We need two decisions from you: is each daily export a full copy of every account, or only
   the changes? And can you confirm the eight extra safety checks we added (list attached)?
5. Next step: a 30-minute call this week to agree those, then we run it on one real day's export.