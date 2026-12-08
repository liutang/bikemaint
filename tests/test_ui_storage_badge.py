"""Stored parts' usage schedules say "In storage" (specs/085 FR-087-5)."""

import re
from datetime import timedelta

import pytest

from app.services import bike_service, clock_service, component_service, schedule_service

PAGES = ["/maintenance/due", "/components/{id}/schedules"]


def _stored_chain():
    return component_service.create_component(name="Chain 1", component_type="chain")


def _badges(html):
    return re.findall(r'<span class="badge [^"]*"[^>]*>(?:\s*<svg.*?</svg>)?\s*([^<]+?)\s*</span>', html, re.S)


@pytest.mark.parametrize("page", PAGES)
def test_a_stored_parts_usage_schedule_shows_only_in_storage(signed_in_client, page):
    chain = _stored_chain()
    schedule_service.create_schedule(component_id=chain.id, name="Lube", interval_miles=200)

    html = signed_in_client.get(page.format(id=chain.id)).text

    assert _badges(html) == ["In storage"]
    assert "200 mi" in html


@pytest.mark.parametrize("page", PAGES)
def test_a_stored_parts_period_schedule_keeps_its_status(signed_in_client, page):
    chain = _stored_chain()
    schedule_service.create_schedule(component_id=chain.id, name="Check", interval_days=365)

    assert _badges(signed_in_client.get(page.format(id=chain.id)).text) == ["On track"]


def test_a_dated_status_still_shows_for_a_stored_part(signed_in_client):
    chain = _stored_chain()
    schedule_service.create_schedule(
        component_id=chain.id, name="Check", interval_days=10, interval_miles=200,
        today=clock_service.today() - timedelta(days=30),
    )

    html = signed_in_client.get(f"/components/{chain.id}/schedules").text

    assert _badges(html) == ["Overdue"]


def test_a_bike_with_no_rides_keeps_the_estimate_badges(signed_in_client):
    bike = bike_service.create_bike(name="Road Bike")
    schedule_service.create_schedule(bike_id=bike.id, name="Lube", interval_miles=200)

    assert _badges(signed_in_client.get("/maintenance/due").text) == ["No estimate yet", "Low confidence"]
