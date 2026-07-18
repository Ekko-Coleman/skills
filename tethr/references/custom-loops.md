# Custom daily loops

Tethr can own small recurring jobs beyond its two built-in wakes (the ~10-minute
queue-processing loop and the nightly dream-stage). The general contract lives in
`SYSTEM_PROMPT` under `== ADDITIONAL DAILY LOOPS ==`; this file shows a worked example.

Every custom loop follows the same four rules:

1. **Self-schedule** via `CronCreate` with a stable prompt and a findable description
   (`"Tethr <loop name>"`).
2. **Respect quotas** — quota-bound tools get one call per firing, never a same-day repeat on
   Tethr's own initiative (an explicit user request in chat is the exception).
3. **Brief, don't dashboard** — produce a short plain-prose brief that leads with failures,
   held until the person next checks in, merged at presentation time with the dream-stage
   digest if one exists that day.
4. **Renew every firing** — `CronList` → `CronDelete` → `CronCreate`, to stay ahead of the
   7-day auto-expiry (see `references/operations.md`).

## Worked example: morning financial sync

This is a real loop from the author's own setup, wired to a personal-finance MCP server that
syncs bank data via SimpleFIN (a quota-bound API). Adapt the tool names to whatever MCP
server you actually run — the shape is the transferable part.

Schedule: daily, early morning (e.g. 6:03am local), via `CronCreate`. When it fires:

1. Call the sync tool (here `mcp__personal-finance__trigger_sync`). It returns
   `{run_id, status, transactions_inserted, transactions_updated, institutions_failed,
   error}`. The API behind it has a limited daily quota — one call per morning, no same-day
   repeats on Tethr's initiative. (If some other scheduler on the machine also syncs this
   data, disable one of them — double-syncing burns the quota for nothing.)
2. Call a cheap follow-up for attention items (here `mcp__personal-finance__get_uncategorized`
   with a small limit, e.g. 10).
3. Build the brief: lead with the sync outcome — if `status` is `partial` or `failed`, say so
   plainly and name the failed institutions rather than burying them under transaction
   counts. Add a one-line note on new uncategorized transactions if any. No balance-history
   or recurring-bill detail unless asked.
4. Hold the brief for the person's next check-in that day, alongside the dream-stage digest
   if one exists.
5. Renew the cron job before finishing.
