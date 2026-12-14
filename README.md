# Arena (`ultimate_0ad`)

Real-time 0 A.D. war fought by bots. See the build spec in the project store.

## How team bots get to the runner

The **main workshop path** is a keyed zip upload (WS9) into `league/active/<team>/`.

**Optional:** a private `arena-team-<slug>` per team (`ops/repos/setup.py`). Members push to their own repo; `setup.py pull` drops the same files into `league/active/<team>/` so the runner has one source. Attendees have no access to this platform repo. At the retro, `setup.py retro` copies `league/active/<team>/` into `factions/<slug>/`.

Details: **[ops/repos/README.md](ops/repos/README.md)**.
