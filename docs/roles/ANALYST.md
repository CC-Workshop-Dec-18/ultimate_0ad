# Analyst: what the numbers say

> **First read [README.md](README.md) in this folder:** the rules every role's agent follows.

**Your question:** what actually wins here, and what's going wrong for us?

## Do

1. Pull the data once per round. DuckDB reads the Parquet files straight from the URL:

   ```sql
   SELECT tournament_id, name, rounds_won, points, infantry_killed
   FROM read_parquet('https://arena.gameplan-science.com/api/data/export/tournament_standings.parquet')
   ORDER BY tournament_id DESC, rank;
   ```

   No install? `POST /api/data/sql` with the same `SELECT` on the table name. `GET /api/data/schema`
   lists every table and its columns (`team_series` is each team over game time).
2. Answer specific questions, each with its query:
   - Where do we fall behind (economy, army size, losses) and at what game minute?
   - What did the top teams do differently (workers, army mix, attack time)?
   - Which of our prompt's ideas worked, round over round?
3. Build a small dashboard or artifact if it helps the team see it (one chart beats a table).
4. Recommend, don't decide: "We lose 60% of our army before 10:00 in every round; a later attack
   or a bigger army first would test that."

## Hand off

- Linear: create a sub-issue under your team's Analyst parent issue (`Analyst: What the numbers say`) in your team's Linear project
  (how: [README.md](README.md) rule 5), titled `R<N> Analyst: <the key finding>`; body: each query and its result.
- Slack (#team-<nation>): 3 lines and the chart, plus the Linear link.

## Don't

- Don't read the live match beyond your team's fogged view.
- Don't rerun heavy queries in a loop; download once, query locally.
- Don't report a number without the query that produced it.
