"""Edit forms must be savable as they open (specs/038 amendment, branch 087)."""

import re

import pytest

from app.db import connection
from app.db import mileage as mileage_db
from app.services import bike_service, maintenance_service

EXACT = 770.8225836123


def _bike():
    return bike_service.create_bike(name="Road Bike", manual_baseline_mileage=0)


def _value(html, name):
    return re.search(rf'<input id="{name}"[^>]*value="([^"]*)"', html).group(1)


def _entry(bike):
    return maintenance_service.log_maintenance(
        bike_id=bike.id, description="Lube/Wax", performed_at="2026-09-01", mileage_at_service=EXACT
    )


def _save_entry(client, entry, miles):
    return client.post(
        f"/maintenance/{entry.id}",
        data={"service_type": "Clean", "performed_at": "2026-09-01", "mileage_at_service": miles},
        follow_redirects=False,
    )


@pytest.mark.parametrize("typed,stored", [("770.8", EXACT), ("771.5", 771.5), ("", EXACT)])
def test_maintenance_edit_prefills_a_tenth_and_keeps_the_exact_value(signed_in_client, typed, stored):
    entry = _entry(_bike())

    page = signed_in_client.get(f"/maintenance/{entry.id}/edit").text
    assert _value(page, "mileage_at_service") == "770.8"

    assert _save_entry(signed_in_client, entry, typed).status_code == 303
    assert maintenance_service.get_entry(entry.id).mileage_at_service == stored


@pytest.mark.parametrize("typed,stored", [("12.35", 12.3456789), ("13", 13.0)])
def test_ride_edit_prefills_hundredths_and_keeps_the_exact_value(signed_in_client, typed, stored):
    bike = _bike()
    with connection.get_connection() as conn:
        mileage_db.upsert_ride_activity(
            conn, strava_activity_id=1, strava_gear_id="g", bike_id=bike.id,
            distance_miles=12.3456789, occurred_at="2026-09-01T08:00:00.000000Z",
        )
        ride_id = mileage_db.list_rides_for_bike(conn, bike.id)[0].id

    page = signed_in_client.get(f"/rides/{ride_id}/edit").text
    assert _value(page, "miles") == "12.35"

    response = signed_in_client.post(
        f"/rides/{ride_id}",
        data={"bike_id": str(bike.id), "ride_date": "2026-09-01", "ride_time": "08:00", "miles": typed},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with connection.get_connection() as conn:
        assert mileage_db.get_ride(conn, ride_id).distance_miles == stored
