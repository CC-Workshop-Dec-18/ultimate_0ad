"""Build the canned fake-match recording used when 0 A.D. is not running."""

from __future__ import annotations

from arena.codec import to_jsonable
from arena.models import (
    Building,
    Event,
    FeedItem,
    Me,
    Resources,
    TeamState,
    Unit,
    VisibleEnemy,
)

MAP_SIZE = 320
N_FRAMES = 36
ROME = "#D9561F"
GAUL = "#2F6FDE"


def _lerp(a: float, b: float, t: float) -> float:
    t = min(1.0, max(0.0, t))
    return a + (b - a) * t


def generate_fake_match() -> dict:
    """A short 2-faction march so WS3–WS5 can work without pyrogenesis."""
    scenery = []
    for i in range(24):
        scenery.append({"x": 40 + (i * 11) % 240, "z": 30 + (i * 17) % 260, "k": "tree"})
        scenery.append({"x": 50 + (i * 13) % 230, "z": 40 + (i * 19) % 250, "k": "rock"})

    frames: list[dict] = []
    rome_feed = (FeedItem(t=0, kind="runner", text="Rome: general.py loaded"),)
    gaul_feed = (FeedItem(t=0, kind="runner", text="Gaul: general.py loaded"),)
    events: list[dict] = [
        to_jsonable(
            Event(
                match="A",
                t_game=0,
                t_wall=0,
                team="rome",
                kind="runner",
                text="Rome: general.py loaded",
            )
        ),
        to_jsonable(
            Event(
                match="A",
                t_game=0,
                t_wall=0,
                team="gaul",
                kind="runner",
                text="Gaul: general.py loaded",
            )
        ),
    ]

    for i in range(N_FRAMES):
        t = float(i)
        step = i * 5
        progress = i / (N_FRAMES - 1)

        rome_army = []
        gaul_army = []
        for n in range(4):
            ox, oz = 12 * (n % 2), 12 * (n // 2)
            rx = _lerp(70 + ox, 190 + ox, progress)
            rz = _lerp(70 + oz, 190 + oz, progress)
            gx = _lerp(250 - ox, 130 - ox, progress)
            gz = _lerp(250 - oz, 130 - oz, progress)
            hp = 1.0 if i < 22 else max(0.15, 1.0 - (i - 22) * 0.12 - n * 0.05)
            rome_army.append(
                Unit(
                    id=4211 + n,
                    kind="spearman" if n < 3 else "cavalry_spearman",
                    cls=("infantry", "melee") if n < 3 else ("cavalry", "melee"),
                    x=round(rx, 1),
                    z=round(rz, 1),
                    hp=round(hp, 2),
                    idle=False,
                )
            )
            gaul_army.append(
                Unit(
                    id=5120 + n,
                    kind="spearman" if n < 3 else "cavalry_spearman",
                    cls=("infantry", "melee") if n < 3 else ("cavalry", "melee"),
                    x=round(gx, 1),
                    z=round(gz, 1),
                    hp=round(hp, 2),
                    idle=False,
                )
            )

        rome_worker = Unit(
            id=4301, kind="worker", cls=("worker",), x=78, z=64, hp=1.0, idle=True
        )
        gaul_worker = Unit(
            id=5301, kind="worker", cls=("worker",), x=248, z=256, hp=1.0, idle=True
        )
        rome_cc = Building(id=301, kind="civic_centre", x=64, z=64, hp=1.0, cls=("civic",))
        gaul_cc = Building(id=501, kind="civic_centre", x=256, z=256, hp=1.0, cls=("civic",))

        visible = i >= 8
        fogged = 8 <= i < 14
        rome_sees: tuple[VisibleEnemy, ...] = ()
        gaul_sees: tuple[VisibleEnemy, ...] = ()
        if visible:
            rome_sees = tuple(
                VisibleEnemy(
                    id=u.id,
                    owner=2,
                    kind=u.kind,
                    x=u.x,
                    z=u.z,
                    fogged=fogged,
                    cls=u.cls,
                    hp=u.hp,
                )
                for u in gaul_army[: 2 if fogged else 4]
            )
            gaul_sees = tuple(
                VisibleEnemy(
                    id=u.id,
                    owner=1,
                    kind=u.kind,
                    x=u.x,
                    z=u.z,
                    fogged=fogged,
                    cls=u.cls,
                    hp=u.hp,
                )
                for u in rome_army[: 2 if fogged else 4]
            )

        frame_events: list[dict] = events[:2] if i == 0 else []
        if i == 8:
            spotted = FeedItem(t=t, kind="game", text="enemy infantry spotted")
            rome_feed = rome_feed + (spotted,)
            gaul_feed = gaul_feed + (spotted,)
            frame_events.append(
                to_jsonable(
                    Event(
                        match="A",
                        t_game=t,
                        t_wall=t,
                        team="rome",
                        kind="game",
                        text=spotted.text,
                    )
                )
            )
        if i == 22:
            lost = FeedItem(t=t, kind="game", text="lost 1 spearman near (180, 180)")
            rome_feed = rome_feed + (lost,)
            frame_events.append(
                to_jsonable(
                    Event(
                        match="A",
                        t_game=t,
                        t_wall=t,
                        team="rome",
                        kind="game",
                        text=lost.text,
                    )
                )
            )
        if i == 10:
            march = FeedItem(t=t, kind="bot", text="army of 4 marching on the enemy capital")
            rome_feed = rome_feed + (march,)
            frame_events.append(
                to_jsonable(
                    Event(
                        match="A",
                        t_game=t,
                        t_wall=t,
                        team="rome",
                        kind="bot",
                        text=march.text,
                    )
                )
            )

        rome_state = TeamState(
            match="A",
            t=t,
            step=step,
            me=Me(
                player=1,
                team="rome",
                civ="rome",
                res=Resources(food=220 + i, wood=540, stone=0, metal=100),
                pop=5,
                popLimit=20,
                phase="village",
            ),
            diplomacy={"2": "enemy"},
            units=tuple(rome_army) + (rome_worker,),
            buildings=(rome_cc, Building(id=302, kind="house", x=80, z=50, hp=1.0)),
            visible_enemies=rome_sees,
            stats={
                "enemyUnitsKilled": max(0, i - 22),
                "unitsLost": 1 if i >= 22 else 0,
                "percentMapControlled": 8 + i // 3,
            },
            feed=rome_feed,
        )
        gaul_state = TeamState(
            match="A",
            t=t,
            step=step,
            me=Me(
                player=2,
                team="gaul",
                civ="gaul",
                res=Resources(food=180 + i, wood=400, stone=20, metal=80),
                pop=5,
                popLimit=20,
                phase="village",
            ),
            diplomacy={"1": "enemy"},
            units=tuple(gaul_army) + (gaul_worker,),
            buildings=(gaul_cc, Building(id=502, kind="house", x=240, z=270, hp=1.0)),
            visible_enemies=gaul_sees,
            stats={
                "enemyUnitsKilled": 1 if i >= 22 else 0,
                "unitsLost": 0,
                "percentMapControlled": 7 + i // 4,
            },
            feed=gaul_feed,
        )
        frames.append(
            {
                "step": step,
                "t": t,
                "events": frame_events,
                "states": {
                    "rome": to_jsonable(rome_state),
                    "gaul": to_jsonable(gaul_state),
                },
            }
        )

    return {
        "match": "A",
        "map_size": MAP_SIZE,
        "interval_steps": 5,
        "scenery": scenery,
        "teams": [
            {"slug": "rome", "name": "Rome", "civ": "rome", "player_id": 1, "color": ROME},
            {"slug": "gaul", "name": "Gaul", "civ": "gaul", "player_id": 2, "color": GAUL},
        ],
        "frames": frames,
    }
