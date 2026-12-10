"""The swimming events: stroke, distance and course, as disciplines like ``100_free_lcm``.

Long course (lcm) is a 50 m pool, short course (scm) a 25 m pool. Rankings and records are kept per
discipline, so long- and short-course times never mix.
"""

from dataclasses import dataclass

from abtal.sports.contracts import DisciplineSpec

STROKES = {
    "free": ("حرة", "freestyle"),
    "back": ("ظهر", "backstroke"),
    "breast": ("صدر", "breaststroke"),
    "fly": ("فراشة", "butterfly"),
    "im": ("متنوع", "individual medley"),
    "medley": ("متنوع", "medley"),
}
COURSES = {"lcm": (50, "long course"), "scm": (25, "short course")}


@dataclass(frozen=True)
class SwimEvent:
    key: str
    stroke: str
    distance_m: int  # the whole race; a 4x100 relay is 400 m
    course: str
    legs: int = 1

    @property
    def pool_length_m(self) -> int:
        return COURSES[self.course][0]

    def spec(self) -> DisciplineSpec:
        stroke_ar, stroke_en = STROKES[self.stroke]
        pool, course_en = COURSES[self.course]
        if self.legs > 1:
            leg = self.distance_m // self.legs
            name_ar = f"تتابع {self.legs}×{leg} متر {stroke_ar} · حوض {pool} متر"
            name_en = f"{self.legs}×{leg} m {stroke_en} relay · {course_en}"
        else:
            name_ar = f"{self.distance_m} متر {stroke_ar} · حوض {pool} متر"
            name_en = f"{self.distance_m} m {stroke_en} · {course_en}"
        return DisciplineSpec(self.key, name_ar, name_en)


def _individual(stroke: str, distance: int, course: str) -> SwimEvent:
    return SwimEvent(f"{distance}_{stroke}_{course}", stroke, distance, course)


def _relay(stroke: str, leg: int, course: str) -> SwimEvent:
    return SwimEvent(f"4x{leg}_{stroke}_{course}", stroke, 4 * leg, course, legs=4)


def _events() -> tuple[SwimEvent, ...]:
    events: list[SwimEvent] = []
    for course in ("lcm", "scm"):
        events += [_individual("free", d, course) for d in (50, 100, 200, 400, 800, 1500)]
        for stroke in ("back", "breast", "fly"):
            events += [_individual(stroke, d, course) for d in (50, 100, 200)]
        events += [
            _individual("im", d, course)
            for d in ((100, 200, 400) if course == "scm" else (200, 400))
        ]
        events += [
            _relay("free", leg, course)
            for leg in ((50, 100, 200) if course == "scm" else (100, 200))
        ]
        events += [
            _relay("medley", leg, course) for leg in ((50, 100) if course == "scm" else (100,))
        ]
    return tuple(events)


EVENTS = {event.key: event for event in _events()}
