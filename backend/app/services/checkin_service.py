import logging
import uuid
from datetime import date, datetime

import pytz
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.models.checkin import Checkin, CheckinType
from app.models.member import Member
from app.models.membership import Membership
from app.models.membership_freeze import MembershipFreeze
from app.models.plan import PlanType
from app.services.settings_service import get_setting
from app.services.auto_charge_service import auto_recharge_swim_pass


def _get_local_today(db: Session) -> date:
    """Get today's date in the configured local timezone."""
    tz_name = get_setting(db, "timezone", "America/New_York")
    try:
        local_tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        local_tz = pytz.timezone("America/New_York")
    return datetime.now(local_tz).date()


def perform_checkin(
    db: Session,
    member_id: uuid.UUID,
    guest_count: int = 0,
) -> Checkin:
    member = db.query(Member).filter(Member.id == member_id, Member.is_active.is_(True)).first()
    if not member:
        logger.warning("Check-in failed — member not found or inactive: member=%s", member_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found or inactive")

    # Unlimited members always check in without needing a membership
    if member.is_unlimited:
        checkin = Checkin(
            member_id=member_id,
            checkin_type=CheckinType.membership,
            guest_count=guest_count,
            notes="Unlimited member",
        )
        db.add(checkin)
        db.commit()
        db.refresh(checkin)
        logger.info("Check-in completed (unlimited): member=%s, guests=%d, checkin=%s", member_id, guest_count, checkin.id)
        return checkin

    membership = _get_active_membership(db, member_id)
    auto_recharged = False

    if membership:
        checkin_type, deducted = _process_membership_checkin(db, membership, guest_count)

        # Check if swim pass is now depleted and auto-recharge is enabled
        if membership.plan_type == PlanType.swim_pass:
            remaining = (membership.swims_total or 0) - membership.swims_used
            if remaining == 0:
                try:
                    success, message = auto_recharge_swim_pass(db, member_id)
                    if success:
                        auto_recharged = True
                        logger.info("Auto-recharge triggered after swim pass depletion: member=%s, message=%s", member_id, message)
                    else:
                        logger.warning("Auto-recharge failed after swim pass depletion: member=%s, message=%s", member_id, message)
                except Exception as e:
                    logger.error("Auto-recharge error after swim pass depletion: member=%s, error=%s", member_id, e)
    else:
        _, is_frozen, frozen_until = pick_active_membership(db, member_id)
        if is_frozen:
            logger.warning("Check-in refused — membership frozen: member=%s, until=%s", member_id, frozen_until)
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"Your membership is on hold{f' until {frozen_until:%b %d, %Y}' if frozen_until else ''}. Please see staff.",
            )
        logger.warning("Check-in failed — no active membership: member=%s", member_id)
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="No active membership. Please purchase a plan.",
        )

    checkin = Checkin(
        member_id=member_id,
        membership_id=membership.id if membership else None,
        checkin_type=checkin_type,
        guest_count=guest_count,
        notes="Auto-recharged swim pass" if auto_recharged else None,
    )
    db.add(checkin)
    db.commit()
    db.refresh(checkin)
    logger.info("Check-in completed: member=%s, type=%s, guests=%d, checkin=%s, auto_recharged=%s",
                member_id, checkin_type.value, guest_count, checkin.id, auto_recharged)
    return checkin


_TYPE_PRIORITY = {PlanType.monthly: 0, PlanType.swim_pass: 1, PlanType.single: 2}


def _frozen_until(db: Session, membership: Membership, today: date) -> tuple[bool, date | None]:
    """(is frozen today, freeze end date or None for an open-ended freeze)."""
    dated = (
        db.query(MembershipFreeze)
        .filter(
            MembershipFreeze.membership_id == membership.id,
            MembershipFreeze.freeze_end.isnot(None),
            MembershipFreeze.freeze_end >= today,
            MembershipFreeze.freeze_start <= today,
        )
        .first()
    )
    if dated:
        return True, dated.freeze_end
    open_ended = (
        db.query(MembershipFreeze)
        .filter(MembershipFreeze.membership_id == membership.id, MembershipFreeze.freeze_end.is_(None))
        .first()
    )
    return (True, None) if open_ended else (False, None)


def _usable_today(m: Membership, today: date) -> bool:
    if m.plan_type == PlanType.monthly:
        return bool(m.valid_from and m.valid_until and m.valid_from <= today <= m.valid_until)
    if m.plan_type in (PlanType.swim_pass, PlanType.single):
        return bool(m.swims_total) and (m.swims_used or 0) < m.swims_total
    return False


def pick_active_membership(db: Session, member_id: uuid.UUID, today: date | None = None) -> tuple[Membership | None, bool, date | None]:
    """THE rule for which plan a member uses right now — shared by the kiosk swipe screen and check-in.

    Monthly-type plans (monthly / quarterly …) first, then swim passes, then single swims; within a
    type the oldest plan first, so an older swim pass is used up before a newer one. Frozen plans are
    never picked. Returns (membership or None, any plan frozen today, freeze end date).
    """
    today = today or _get_local_today(db)
    memberships = (
        db.query(Membership)
        .filter(Membership.member_id == member_id, Membership.is_active.is_(True))
        .order_by(Membership.created_at, Membership.id)
        .all()
    )
    is_frozen, frozen_until = False, None
    candidates = []
    for m in memberships:
        frozen, until = _frozen_until(db, m, today)
        if frozen:
            is_frozen, frozen_until = True, until
            continue
        if m.plan_type in _TYPE_PRIORITY and _usable_today(m, today):
            candidates.append(m)
    # stable sort: keeps the created_at order within each plan type
    candidates.sort(key=lambda m: _TYPE_PRIORITY[m.plan_type])
    chosen = candidates[0] if candidates else None
    if len(candidates) > 1:
        logger.info("[PLAN PICK] member=%s chose %s (%s) over %s", member_id, chosen.id, chosen.plan_type.value,
                    ", ".join(f"{m.plan_type.value}:{m.id}" for m in candidates[1:]))
    return chosen, is_frozen, frozen_until


def _get_active_membership(db: Session, member_id: uuid.UUID) -> Membership | None:
    """The membership to use for a check-in (see ``pick_active_membership``)."""
    membership, _, _ = pick_active_membership(db, member_id)
    return membership


def _process_membership_checkin(
    db: Session, membership: Membership, guest_count: int
) -> tuple[CheckinType, int]:
    total_swims = 1 + guest_count

    if membership.plan_type == PlanType.monthly:
        return CheckinType.membership, 0

    if membership.plan_type == PlanType.swim_pass or membership.plan_type == PlanType.single:
        remaining = (membership.swims_total or 0) - membership.swims_used
        if remaining < total_swims:
            logger.warning("Check-in failed — not enough swims: membership=%s, need=%d, remaining=%d", membership.id, total_swims, remaining)
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"Not enough swims remaining. Need {total_swims}, have {remaining}.",
            )
        membership.swims_used += total_swims
        # Mark single swim as inactive after use
        if membership.plan_type == PlanType.single and membership.swims_used >= membership.swims_total:
            membership.is_active = False
        checkin_type = CheckinType.paid_single if membership.plan_type == PlanType.single else CheckinType.swim_pass
        logger.debug("Swim deducted: membership=%s, used=%d/%d", membership.id, membership.swims_used, membership.swims_total)
        return checkin_type, total_swims

    return CheckinType.membership, 0
