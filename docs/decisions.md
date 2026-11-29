# Design decisions

Mentor reference draft, 28 Nov 2026. To review and rewrite in my own words before the build.

## 1. Rule precedence
Order (wins first): PAUSE_LOAD > REJECT > HUMAN_REVIEW > LOAD_WARNING

Why:
- PAUSE_LOAD first: if the file structure is wrong, row-level checks cannot be trusted at all.
- REJECT before HUMAN_REVIEW: there is no point asking a person to resolve a row we cannot trace
  or link safely.
- HUMAN_REVIEW before LOAD_WARNING: staleness is a flag that can travel with a row; an unresolved
  disagreement between sources cannot.
- Every failed rule is still written to the route log. The row leaves on ONE route (the highest),
  but nothing is hidden.

Checks:
- Duplicate + stale -> REJECT (NW-001), NW-006 also logged.
- Reading mismatch + stale -> HUMAN_REVIEW (NW-004), NW-006 also logged.

## 2. Where HUMAN_REVIEW rows go
Choice: B, a separate review queue table, not the trusted table.

Why:
- "Trusted" should mean "passed every agreed rule". Q07 has two sources disagreeing about its
  reading, so it has not passed yet.
- The load report shows both numbers: trusted rows and rows awaiting review, so nothing
  disappears silently.
- This matches Meridian: MCS-502 (conflicting dates) sits in human review, not in the trusted answer.
- LOAD_WARNING rows are different: they DO load into trusted tables, with a stale flag, because
  the data is valid, just older.

## 3. How much a PAUSE_LOAD stops
Choice: B, pause the affected file plus anything that depends on it.

Why:
- Matches Meridian VR-007: "the affected path cannot publish", not "nothing can publish".
- Missing column in billing_queries -> billing_queries pauses, and query_reviews pauses too,
  because every review points at a query (the foreign key enforces this anyway).
- accounts has no dependency on queries, so it still loads.
- The load report states which business questions cannot be answered today.

Open question for Northgate: if they need an all-or-nothing daily snapshot (every table from
the same delivery), they should choose A instead. This is their call, not ours.

## Open questions for Northgate (found during build)
- SYS-REF rejects a query whose account is not in the same delivery. Is each daily export a
  full snapshot (rule is correct) or incremental (rule would reject valid queries)?
- Eight system integrity checks (SYS-*) were added by the build to cover gaps in NW-001..006.
  Northgate should confirm them (listed in README).