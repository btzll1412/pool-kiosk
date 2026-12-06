"""One rule for which plan a member uses: swipe screen and check-in must always agree.

Monthly-type first, then swim pass, then single; oldest first within a type; frozen plans skipped.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.models.card import Card
from app.models.membership import Membership
from app.models.membership_freeze import MembershipFreeze
from app.models.plan import Plan, PlanType
from app.services.time_service import local_today


@pytest.fixture()
def plans(db):
    monthly = Plan(name="Monthly Membership", plan_type=PlanType.monthly, price=Decimal("145"), duration_months=1, is_active=True)
    swim = Plan(name="swim pass", plan_type=PlanType.swim_pass, price=Decimal("200"), swim_count=10, is_active=True)
    single = Plan(name="single swim", plan_type=PlanType.single, price=Decimal("25"), swim_count=1, is_active=True)
    db.add_all([monthly, swim, single]); db.commit()
    return {"monthly": monthly, "swim": swim, "single": single}


@pytest.fixture()
def card(db, member_with_pin):
    db.add(Card(member_id=member_with_pin.id, rfid_uid="3411360700", is_active=True)); db.commit()
    return "3411360700"


def _add(db, member, plan, *, created_offset=0, used=0, start_in=0, frozen=False):
    today = local_today(db)
    m = Membership(member_id=member.id, plan_id=plan.id, plan_type=plan.plan_type, is_active=True,
                   created_at=datetime.utcnow() + timedelta(seconds=created_offset))
    if plan.plan_type == PlanType.monthly:
        m.valid_from = today + timedelta(days=start_in)
        m.valid_until = m.valid_from + timedelta(days=29)
    else:
        m.swims_total, m.swims_used = plan.swim_count, used
    db.add(m); db.flush()
    if frozen:
        db.add(MembershipFreeze(membership_id=m.id, freeze_start=today - timedelta(days=1), freeze_end=today + timedelta(days=10), days_extended=0))
    db.commit()
    return m


def _scan(client, uid):
    return client.post("/api/kiosk/scan", json={"rfid_uid": uid}).json()


def _checkin(client, member):
    return client.post("/api/kiosk/checkin", json={"member_id": str(member.id), "guest_count": 0})


def _assert_agree(client, db, member, uid, expected):
    status = _scan(client, uid)
    assert status["active_membership"]["membership_id"] == str(expected.id), status["active_membership"]
    r = _checkin(client, member)
    assert r.status_code == 200, r.text
    db.refresh(expected)
    return status


@pytest.mark.parametrize("swim_first", [True, False])
def test_monthly_beats_swim_pass_in_either_order(client, db, seed_settings, member_with_pin, plans, card, swim_first):
    if swim_first:  # exactly the owner's test on 2026-12-06: swim pass created 20 s before the monthly
        swim = _add(db, member_with_pin, plans["swim"], created_offset=-20)
        monthly = _add(db, member_with_pin, plans["monthly"])
    else:
        monthly = _add(db, member_with_pin, plans["monthly"], created_offset=-20)
        swim = _add(db, member_with_pin, plans["swim"])
    status = _assert_agree(client, db, member_with_pin, card, monthly)
    assert status["active_membership"]["plan_type"] == "monthly"
    db.refresh(swim)
    assert swim.swims_used == 0  # no swim taken


def test_two_swim_passes_use_the_older_first(client, db, seed_settings, member_with_pin, plans, card):
    newer = _add(db, member_with_pin, plans["swim"], created_offset=0)
    older = _add(db, member_with_pin, plans["swim"], created_offset=-3600, used=8)
    _assert_agree(client, db, member_with_pin, card, older)
    db.refresh(older); db.refresh(newer)
    assert older.swims_used == 9 and newer.swims_used == 0


def test_used_up_swim_pass_is_skipped(client, db, seed_settings, member_with_pin, plans, card):
    _add(db, member_with_pin, plans["swim"], created_offset=-3600, used=10)
    fresh = _add(db, member_with_pin, plans["swim"])
    _assert_agree(client, db, member_with_pin, card, fresh)


def test_frozen_monthly_falls_back_to_swim_pass(client, db, seed_settings, member_with_pin, plans, card):
    _add(db, member_with_pin, plans["monthly"], created_offset=-20, frozen=True)
    swim = _add(db, member_with_pin, plans["swim"])
    status = _assert_agree(client, db, member_with_pin, card, swim)
    assert status["is_frozen"] is False  # a usable plan wins, so the member can check in
    db.refresh(swim)
    assert swim.swims_used == 1


def test_only_plan_frozen_is_refused_with_clear_message(client, db, seed_settings, member_with_pin, plans, card):
    _add(db, member_with_pin, plans["monthly"], frozen=True)
    status = _scan(client, card)
    assert status["is_frozen"] is True and status["active_membership"] is None and status["swipe_outcome"] == "frozen"
    r = _checkin(client, member_with_pin)
    assert r.status_code == 402 and "on hold" in r.json()["detail"]


def test_monthly_not_started_yet_uses_swim_pass(client, db, seed_settings, member_with_pin, plans, card):
    _add(db, member_with_pin, plans["monthly"], start_in=5)
    swim = _add(db, member_with_pin, plans["swim"])
    _assert_agree(client, db, member_with_pin, card, swim)


def test_swim_pass_beats_single(client, db, seed_settings, member_with_pin, plans, card):
    _add(db, member_with_pin, plans["single"], created_offset=-3600)
    swim = _add(db, member_with_pin, plans["swim"])
    _assert_agree(client, db, member_with_pin, card, swim)


def test_no_plan(client, db, seed_settings, member_with_pin, card):
    status = _scan(client, card)
    assert status["active_membership"] is None and status["swipe_outcome"] == "no_plan"
    r = _checkin(client, member_with_pin)
    assert r.status_code == 402 and "No active membership" in r.json()["detail"]
