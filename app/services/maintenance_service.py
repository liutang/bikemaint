"""Business logic for the maintenance log (User Story 3).

Per Constitution Principle II this module is callable without FastAPI/request objects;
`app/routers/maintenance.py` only translates HTTP concerns to/from these functions.
Entries belong to a bike or a component by id, so a component's history stays with it
when it moves between bikes (Acceptance Scenario US3-2).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.db import bikes as bikes_db
from app.db import components as components_db
from app.db import maintenance as maintenance_db
from app.db import frames
from app.db import mileage as mileage_db
from app.db import schedules as schedules_db
from app.db.connection import get_connection
from app.models.rows import MaintenanceLogEntry
from app.services import clock_service, format_service


def _require_owner_unlocked(bike_id, component_id, conn=None) -> None:
    """Maintenance of an archived bike or part can't be logged, edited or deleted (specs/079 FR-006)."""
    from app.services import archive_service

    if bike_id is not None:
        archive_service.require_unlocked("bike", bike_id, conn)
    if component_id is not None:
        archive_service.require_unlocked("component", component_id, conn)


def is_owner_locked(bike_id, component_id) -> bool:
    """Whether an entry's owner is archived, so its history shows no Edit or Delete (specs/079)."""
    from app.services import archive_service

    return (bike_id is not None and archive_service.is_locked("bike", bike_id)) or (
        component_id is not None and archive_service.is_locked("component", component_id)
    )


def get_entry(entry_id: int) -> MaintenanceLogEntry | None:
    with get_connection() as conn:
        return maintenance_db.get_by_id(conn, entry_id)


def list_for_bike(bike_id: int) -> list[MaintenanceLogEntry]:
    with get_connection() as conn:
        return maintenance_db.list_for_bike(conn, bike_id)


@dataclass(frozen=True)
class HistoryRow:
    """One line of a maintenance history: the entry and which part it belongs to (specs/048)."""

    entry: MaintenanceLogEntry
    part_id: int | None  # None on a bike's history
    part_name: str | None
    is_own: bool  # the entry belongs to the screen's own part or bike (editable there)
    part_deleted: bool = False  # the part is gone: show its name without a link


def _sort_key(row: HistoryRow):
    entry = row.entry
    # An untimed entry sorts by the local time it was recorded (specs/044, in one clock since 075).
    return (entry.performed_at, entry.performed_time or clock_service.to_local(entry.created_at)[11:16], entry.id)


def _past_rows(conn, entries: list[MaintenanceLogEntry], seen: set[int]) -> list[HistoryRow]:
    """Rows for entries of parts that were attached at the time but may not be now (specs/066)."""
    rows = []
    for entry in entries:
        if entry.id in seen:
            continue
        part = components_db.get_including_deleted(conn, entry.component_id)
        rows.append(HistoryRow(entry, part.id, part.name, False, part.is_deleted))
    return rows


def list_for_bike_rows(bike_id: int) -> list[HistoryRow]:
    """A bike's own entries plus those of every part currently attached to it, latest first."""
    with get_connection() as conn:
        rows = [HistoryRow(e, None, None, True) for e in maintenance_db.list_for_bike(conn, bike_id)]
        for part in components_db.get_tree_for_bike(conn, bike_id):
            rows += [HistoryRow(e, part.id, part.name, False) for e in maintenance_db.list_for_component(conn, part.id)]
        rows += _past_rows(conn, maintenance_db.list_past_for_bike(conn, bike_id), {r.entry.id for r in rows})
    return sorted(rows, key=_sort_key, reverse=True)


def list_for_component_tree(component_id: int) -> list[HistoryRow]:
    """A part's own entries plus those of every part currently attached to it, latest first."""
    with get_connection() as conn:
        part = components_db.get_by_id(conn, component_id)
        if part is None:
            raise LookupError(f"No component with id {component_id}")
        parts = [(part, True)] + [(p, False) for p in components_db.get_descendants(conn, component_id)]
        rows = [
            HistoryRow(entry, p.id, p.name, own)
            for p, own in parts
            for entry in maintenance_db.list_for_component(conn, p.id)
        ]
        rows += _past_rows(conn, maintenance_db.list_past_for_component(conn, component_id), {r.entry.id for r in rows})
    return sorted(rows, key=_sort_key, reverse=True)


def list_for_component(component_id: int) -> list[MaintenanceLogEntry]:
    with get_connection() as conn:
        return maintenance_db.list_for_component(conn, component_id)


def instant_for(performed_at: str, performed_time: str | None, stored: str | None = None) -> str:
    """The UTC instant of a local date and optional time; a blank time counts the whole day (specs/075).

    A timed entry whose date and minute match `stored` keeps it exactly (FR-003).
    """
    if performed_time:
        return clock_service.keep_or_convert(stored, performed_at, performed_time)
    return clock_service.end_of_day(performed_at)


def entry_moment(entry: MaintenanceLogEntry) -> str:
    """When an entry was performed, as a UTC instant (a blank time counts the whole local day)."""
    return entry.performed_instant or instant_for(entry.performed_at, entry.performed_time)


def _rebase_matching_schedules(conn, entry: MaintenanceLogEntry, *, new_cycle: bool) -> None:
    """Restart counting for this owner's active schedules of the entry's service type (specs/046).

    Only schedules whose current starting point is earlier than the entry move; a new cycle lets
    due-soon notifications fire again.
    """
    schedules = (
        schedules_db.list_active_for_bike(conn, entry.bike_id)
        if entry.bike_id is not None
        else schedules_db.list_active_for_component(conn, entry.component_id)
    )
    moment = entry_moment(entry)
    for schedule in schedules:
        if schedule.service_type != entry.description:
            continue
        if moment <= (schedule.baseline_at or clock_service.to_utc(schedule.baseline_date, "00:00")):
            continue
        args = dict(baseline_mileage=entry.mileage_at_service, baseline_date=entry.performed_at)
        if new_cycle:
            schedules_db.complete(conn, schedule.id, baseline_at=moment, **args)
        else:
            schedules_db.rebase(conn, schedule.id, baseline_at=moment, **args)


def log_maintenance(
    *,
    bike_id: int | None = None,
    component_id: int | None = None,
    description: str,
    performed_at: str,
    mileage_at_service: float | None = None,
    schedule_id: int | None = None,
    performed_time: str | None = None,
) -> MaintenanceLogEntry:
    """Record completed maintenance.

    A blank `mileage_at_service` is the item's mileage as of the date and time performed (a blank
    time counts the whole day), worked out from its ride history (specs/038).
    """
    if (bike_id is None) == (component_id is None):
        raise ValueError("Maintenance must be logged against exactly one of a bike or a component.")
    at = instant_for(performed_at, performed_time)
    _require_owner_unlocked(bike_id, component_id)
    with get_connection() as conn:
        if bike_id is not None:
            bike = bikes_db.get_by_id(conn, bike_id)
            if bike is None:
                raise LookupError(f"No bike with id {bike_id}")
            mileage_then = lambda conn: mileage_db.bike_mileage_at(conn, bike_id, at)  # noqa: E731
        else:
            component = components_db.get_by_id(conn, component_id)
            if component is None:
                raise LookupError(f"No component with id {component_id}")
            mileage_then = lambda conn: mileage_db.component_mileage_at(conn, component_id, at)  # noqa: E731
        entry = maintenance_db.create(
            conn,
            bike_id=bike_id,
            component_id=component_id,
            description=description,
            performed_at=performed_at,
            mileage_at_service=mileage_then(conn) if mileage_at_service is None else mileage_at_service,
            schedule_id=schedule_id,
            performed_time=performed_time,
            performed_instant=at,
        )
        if schedule_id is None:  # a schedule's own completion restarts itself
            _rebase_matching_schedules(conn, entry, new_cycle=True)
        return entry


def update_entry(
    entry_id: int,
    *,
    description: str,
    performed_at: str,
    mileage_at_service: float,
    performed_time: str | None = None,
) -> MaintenanceLogEntry:
    with get_connection() as conn:
        existing = maintenance_db.get_by_id(conn, entry_id)
        if existing is None:
            raise LookupError(f"No maintenance entry with id {entry_id}")
        _require_owner_unlocked(existing.bike_id, existing.component_id, conn)
        entry = maintenance_db.update(
            conn,
            entry_id,
            description=description,
            performed_at=performed_at,
            mileage_at_service=format_service.keep_if_shown(mileage_at_service, existing.mileage_at_service, 1),
            performed_time=performed_time,
            performed_instant=instant_for(performed_at, performed_time, existing.performed_instant),
        )
        _rebase_matching_schedules(conn, entry, new_cycle=False)
        return entry


def follow_zone(zone: str) -> int:
    """Keep entries in step with a newly saved zone (specs/075 US4); returns entries rewritten.

    A timed entry's instant is its truth, so its local date and time are worked out again. An
    untimed entry's date is its truth, so its whole day is worked out again in the new zone.
    """
    changed = 0
    with get_connection() as conn:
        for entry in maintenance_db.list_all(conn):
            if entry.performed_time and entry.performed_instant:
                local = frames.from_utc(entry.performed_instant, zone)
                new = (f"{local:%Y-%m-%d}", f"{local:%H:%M}", entry.performed_instant)
            else:
                new = (entry.performed_at, entry.performed_time, frames.end_of_day_utc(entry.performed_at, zone))
            if new != (entry.performed_at, entry.performed_time, entry.performed_instant):
                maintenance_db.set_moment(
                    conn, entry.id, performed_at=new[0], performed_time=new[1], performed_instant=new[2]
                )
                changed += 1
    return changed


def delete_entry(entry_id: int) -> None:
    with get_connection() as conn:
        existing = maintenance_db.get_by_id(conn, entry_id)
        if existing is None:
            raise LookupError(f"No maintenance entry with id {entry_id}")
        _require_owner_unlocked(existing.bike_id, existing.component_id, conn)
        maintenance_db.delete(conn, entry_id)
