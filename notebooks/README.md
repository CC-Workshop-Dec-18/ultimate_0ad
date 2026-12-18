# Starter notebook

`arena_starter.ipynb` is a forkable dashboard over the shared results (finished games only).

- Needs `pandas` and `matplotlib`; no other setup and no key: every result is public.
- No code at all? Use the **Data & SQL** section of `https://arena.gameplan-science.com/docs`, or pull a table into Google Sheets / Excel with `=IMPORTDATA("https://arena.gameplan-science.com/api/data/export/leaderboard.csv")`.
- Every query is a read-only SELECT against `arena_public.db`; see `db/README.md` for what each table holds.
