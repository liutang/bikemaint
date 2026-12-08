# Tasks: 038 Maintenance Mileage From Ride History

- [x] T001 Tests first: `tests/db/test_mileage_at.py`, `tests/services/test_maintenance_service.py`, `tests/routers/test_maintenance.py` as in plan. Watch fail.
- [x] T002 `app/db/mileage.py`: `bike_mileage_at`, `component_mileage_at`.
- [x] T003 `maintenance_service.log_maintenance` uses them when mileage is blank.
- [x] T004 Form hint; routes contract note; update older tests that expect the current total for past dates.
- [x] T005 Suite; PR; merge; confirm publish.
- [x] T087 Branch 087 (FR-087-1, FR-087-2): reproduction tests in `tests/routers/test_edit_form_decimals.py`; round the pre-filled figures and keep the stored value when unchanged.
