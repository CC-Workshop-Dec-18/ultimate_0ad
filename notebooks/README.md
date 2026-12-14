# Starter notebook

`arena_starter.ipynb` is a forkable dashboard over the shared results (finished games only).

- Needs `pandas` and `matplotlib`; no other setup. Paste your team key and server address into the first cell.
- No code at all? Open `https://<host>/data/<your key>` in a browser for a SQL box, or use the CSV links on that page in Google Sheets / Excel (`=IMPORTDATA(url)`).
- Every query is a read-only SELECT against `arena_public.db`; see `db/README.md` for what each table holds.
