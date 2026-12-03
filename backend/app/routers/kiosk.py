import logging
import uuid
from dataclasses import dataclass, field
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

import pytz
from fastapi import Response, APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.database import get_db
from app.models.card import Card
from app.models.guest_visit import GuestVisit
from app.models.member import Member
from app.models.membership import Membership
from app.models.membership_freeze import MembershipFreeze
from app.models.pending_terminal_payment import PendingTerminalPayment
from app.models.plan import Plan, PlanType
from app.models.pool_schedule import PoolSchedule, ScheduleOverride, ScheduleType
from app.models.saved_card import SavedCard
from app.models.transaction import PaymentMethod, Transaction, TransactionType
from datetime import timedelta
from datetime import datetime
from app.services.item_sale_service import clean_description, is_item_plan, resolve_item_amount, sale_note
from app.schemas.kiosk import (
    AccountHistoryRequest,
    BillingChoice,
    AccountPaymentRequest,
    KioskClientErrorRequest,
    KioskPresenceRequest,
    KioskQuoteRequest,
    AutoChargeDisableRequest,
    AutoChargeRequest,
    CardPaymentRequest,
    CashPaymentRequest,
    CreditPaymentRequest,
    GuestCardPaymentRequest,
    GuestSplitPaymentRequest,
    GuestVisitRequest,
    GuestVisitResponse,
    HostedPaymentSessionResponse,
    KioskCheckinRequest,
    KioskCheckinResponse,
    KioskFreezeRequest,
    KioskSignupRequest,
    KioskUnfreezeRequest,
    ManualCardPaymentRequest,
    MemberStatus,
    ActiveMembershipInfo,
    PaymentResponse,
    PinVerifyRequest,
    SavedCardDetailResponse,
    SavedCardRequest,
    SavedCardResponse,
    SavedCardUpdateRequest,
    ScanRequest,
    SearchRequest,
    SetDefaultCardRequest,
    SplitPaymentRequest,
    TokenizeCardRequest,
    TokenizeFullCardRequest,
    TokenizeTrackDataRequest,
    KioskUpdateProfileRequest,
    TerminalPaymentRequest,
    TerminalPaymentInitResponse,
    TerminalPaymentStatusResponse,
    TerminalInfoResponse,
    TopUpCardRequest,
    TopUpCashRequest,
    TopUpManualCardRequest,
    TopUpResponse,
)
from app.services.auto_charge_service import (
    charge_saved_card_now,
    disable_auto_charge,
    enable_auto_charge,
)
from app.services.checkin_service import perform_checkin
from app.services.membership_service import create_membership, freeze_membership, unfreeze_membership
from app.services.notification_service import notify_checkin, send_change_notification
from app.services.payment_service import get_payment_adapter, process_card_payment, process_cash_payment
from app.services.activity_service import log_activity
from app.services.auth_service import hash_pin
from app.services.billing_service import DEFAULT_BILLING_DAY, BillingMode, quote_membership, quote_to_dict
from app.services.member_service import assign_card
from app.services.pin_service import verify_member_pin
from app.services.rate_limit import limiter
from app.services.settings_service import get_setting
from app.services import swipe_service
from app.models.swipe import SwipeOutcome, SwipeSource

router = APIRouter()


def _get_local_today(db: Session) -> date:
    """Get today's date in the configured local timezone."""
    tz_name = get_setting(db, "timezone", "America/New_York")
    try:
        local_tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        local_tz = pytz.timezone("America/New_York")
    return datetime.now(local_tz).date()


@router.post("/scan", response_model=MemberStatus)
@limiter.limit("30/minute")
def scan_card(data: ScanRequest, request: Request, db: Session = Depends(get_db)):
    card = db.query(Card).filter(Card.rfid_uid == data.rfid_uid, Card.is_active.is_(True)).first()
    if not card:
        logger.info("Card scan — unrecognized: rfid=%s", data.rfid_uid)
        swipe_service.record_swipe(db, SwipeOutcome.unknown_card, card_uid=data.rfid_uid)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not recognized")
    member = db.query(Member).filter(Member.id == card.member_id, Member.is_active.is_(True)).first()
    if not member:
        logger.warning("Card scan — member inactive: rfid=%s, member=%s", data.rfid_uid, card.member_id)
        inactive = db.query(Member).filter(Member.id == card.member_id).first()
        swipe_service.record_swipe(db, SwipeOutcome.inactive_member, member=inactive, card_uid=data.rfid_uid)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found or inactive")
    logger.info("Card scanned: rfid=%s, member=%s %s", data.rfid_uid, member.first_name, member.last_name)
    member_status = _build_member_status(db, member)
    outcome = _record_presence(db, member, member_status, SwipeSource.card, data.rfid_uid)
    member_status.swipe_outcome = outcome.value if outcome else None
    return member_status


def _record_presence(db: Session, member: Member, member_status: MemberStatus, source: SwipeSource, card_uid: str | None = None):
    outcome = swipe_service.outcome_for_member(
        db, member, has_usable_plan=member_status.active_membership is not None, is_frozen=member_status.is_frozen,
    )
    swipe_service.record_swipe(db, outcome, member=member, card_uid=card_uid, source=source)
    return outcome


@router.post("/client-error", status_code=204)
@limiter.limit("10/minute")
def kiosk_client_error(data: KioskClientErrorRequest, request: Request, db: Session = Depends(get_db)):
    """The kiosk reports a problem on its side (crash, hung request) so admins can see it."""
    message = data.message.strip()[:1000]
    if not message:
        return Response(status_code=204)
    logger.error("Kiosk client error: screen=%s, url=%s, message=%s", data.screen, data.url, message)
    log_activity(
        db, None, "kiosk.client_error", "kiosk",
        after={"screen": data.screen, "url": data.url, "user_agent": (data.user_agent or "")[:300]},
        note=message,
    )
    return Response(status_code=204)


@router.post("/presence", response_model=MemberStatus)
@limiter.limit("30/minute")
def kiosk_presence(data: KioskPresenceRequest, request: Request, db: Session = Depends(get_db)):
    """A member opened their account from a name search — log it like a card swipe."""
    member = db.query(Member).filter(Member.id == data.member_id, Member.is_active.is_(True)).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found or inactive")
    member_status = _build_member_status(db, member)
    _record_presence(db, member, member_status, SwipeSource.search)
    return member_status


@router.get("/members", response_model=list[MemberStatus])
@limiter.limit("30/minute")
def list_all_members(request: Request, db: Session = Depends(get_db)):
    members = (
        db.query(Member)
        .filter(Member.is_active.is_(True))
        .order_by(Member.first_name, Member.last_name)
        .all()
    )
    return [_build_member_status(db, m) for m in members]


@router.post("/search", response_model=list[MemberStatus])
@limiter.limit("15/minute")
def search_members(data: SearchRequest, request: Request, db: Session = Depends(get_db)):
    from sqlalchemy import or_
    pattern = f"%{data.query}%"
    members = (
        db.query(Member)
        .filter(
            Member.is_active.is_(True),
            or_(
                Member.first_name.ilike(pattern),
                Member.last_name.ilike(pattern),
                Member.phone.ilike(pattern),
            ),
        )
        .limit(10)
        .all()
    )
    return [_build_member_status(db, m) for m in members]


@router.post("/verify-pin")
@limiter.limit("15/minute")
def verify_pin_endpoint(data: PinVerifyRequest, request: Request, db: Session = Depends(get_db)):
    verify_member_pin(db, data.member_id, data.pin)
    return {"valid": True}


@router.post("/check-card")
@limiter.limit("30/minute")
def check_card_available(data: ScanRequest, request: Request, db: Session = Depends(get_db)):
    """Check if an RFID card is available for assignment (not already in use)."""
    existing_card = db.query(Card).filter(Card.rfid_uid == data.rfid_uid).first()
    if existing_card and existing_card.is_active:
        # Get the member name for a helpful error message
        member = db.query(Member).filter(Member.id == existing_card.member_id).first()
        member_name = f"{member.first_name} {member.last_name}" if member else "another member"
        return {
            "available": False,
            "message": f"This card is already assigned to {member_name}",
            "member_id": str(existing_card.member_id) if existing_card.member_id else None,
        }
    return {"available": True, "message": "Card is available"}


@router.post("/signup", response_model=MemberStatus)
@limiter.limit("10/minute")
def kiosk_signup(data: KioskSignupRequest, request: Request, db: Session = Depends(get_db)):
    # Check if phone already exists
    existing = db.query(Member).filter(Member.phone == data.phone, Member.is_active.is_(True)).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this phone number already exists",
        )

    # Validate PIN
    if len(data.pin) != 4 or not data.pin.isdigit():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PIN must be exactly 4 digits",
        )

    # Create member
    member = Member(
        first_name=data.first_name,
        last_name=data.last_name,
        phone=data.phone,
        email=data.email,
        pin_hash=hash_pin(data.pin),
        date_of_birth=data.date_of_birth,
        is_senior=data.is_senior,
        gender=data.gender,
    )
    db.add(member)
    db.commit()
    db.refresh(member)
    logger.info("Kiosk signup: member=%s, name=%s %s", member.id, member.first_name, member.last_name)

    # Assign NFC card if one was scanned during signup
    if data.rfid_uid:
        try:
            assign_card(db, member.id, data.rfid_uid)
        except HTTPException:
            logger.warning("Kiosk signup: card assignment failed for rfid=%s, member=%s", data.rfid_uid, member.id)

    return _build_member_status(db, member)


@router.post("/profile", response_model=MemberStatus)
@limiter.limit("20/minute")
def kiosk_update_profile(data: KioskUpdateProfileRequest, request: Request, db: Session = Depends(get_db)):
    """Update member profile from kiosk."""
    # Verify PIN
    verify_member_pin(db, data.member_id, data.pin)
    
    # Get member
    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    
    # Check if phone is being changed and if it's already taken
    if data.phone and data.phone != member.phone:
        existing = db.query(Member).filter(
            Member.phone == data.phone, 
            Member.id != data.member_id,
            Member.is_active.is_(True)
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This phone number is already registered to another member"
            )
    
    # Update fields
    if data.first_name:
        member.first_name = data.first_name
    if data.last_name:
        member.last_name = data.last_name
    if data.phone:
        member.phone = data.phone
    member.email = data.email  # Can be None to clear email
    if data.date_of_birth is not None:
        member.date_of_birth = data.date_of_birth
    if data.is_senior is not None:
        member.is_senior = data.is_senior
    if data.gender is not None:
        member.gender = data.gender

    pin_changed = False
    if data.new_pin is not None:
        pin_length = int(get_setting(db, "pin_length", "4"))
        if not data.new_pin.isdigit() or len(data.new_pin) != pin_length:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"PIN must be exactly {pin_length} digits",
            )
        if data.new_pin == data.pin:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New PIN must be different from your current PIN")
        member.pin_hash = hash_pin(data.new_pin)
        pin_changed = True

    db.commit()
    db.refresh(member)
    if pin_changed:
        # No admin user — the member changed it themselves at the kiosk
        log_activity(db, None, "member.pin_changed", "member", member.id, note="PIN changed by member at kiosk")
    logger.info("Kiosk profile update: member=%s, name=%s %s, pin_changed=%s", member.id, member.first_name, member.last_name, pin_changed)
    return _build_member_status(db, member)


def _get_current_schedule_restrictions(db: Session) -> tuple[ScheduleType | None, str | None]:
    """
    Get current schedule restrictions based on active override or regular schedule.
    Returns (schedule_type, restriction_message) or (None, None) if no restrictions.
    """
    # Use configured timezone for schedule evaluation
    tz_name = get_setting(db, "timezone", "America/New_York")
    try:
        local_tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        local_tz = pytz.timezone("America/New_York")

    # Get current time in local timezone
    local_now = datetime.now(local_tz)
    current_day = local_now.weekday()  # 0=Monday
    current_time = local_now.time()

    # For override comparison, use naive datetime in local timezone
    now = local_now.replace(tzinfo=None)

    # First check for active schedule overrides
    active_override = (
        db.query(ScheduleOverride)
        .filter(
            ScheduleOverride.is_active == True,
            ScheduleOverride.start_datetime <= now,
            ScheduleOverride.end_datetime > now,
        )
        .first()
    )

    if active_override:
        if active_override.schedule_type == ScheduleType.men_only:
            return (ScheduleType.men_only, f"{active_override.name} - Men's Hours Only")
        elif active_override.schedule_type == ScheduleType.women_only:
            return (ScheduleType.women_only, f"{active_override.name} - Women's Hours Only")
        elif active_override.schedule_type in [ScheduleType.closed, ScheduleType.maintenance]:
            return (active_override.schedule_type, f"{active_override.name} - Pool Closed")
        return (None, None)

    # Check regular schedule
    current_block = (
        db.query(PoolSchedule)
        .filter(
            PoolSchedule.is_active == True,
            PoolSchedule.day_of_week == current_day,
            PoolSchedule.start_time <= current_time,
            PoolSchedule.end_time > current_time,
        )
        .order_by(PoolSchedule.priority.desc())
        .first()
    )

    if current_block:
        if current_block.schedule_type == ScheduleType.men_only:
            return (ScheduleType.men_only, f"{current_block.name} - Men's Hours Only")
        elif current_block.schedule_type == ScheduleType.women_only:
            return (ScheduleType.women_only, f"{current_block.name} - Women's Hours Only")
        elif current_block.schedule_type in [ScheduleType.closed, ScheduleType.maintenance]:
            return (current_block.schedule_type, f"{current_block.name} - Pool Closed")

    return (None, None)


@router.post("/checkin", response_model=KioskCheckinResponse)
@limiter.limit("60/minute")
def kiosk_checkin(data: KioskCheckinRequest, request: Request, db: Session = Depends(get_db)):
    # Validate guest count is non-negative
    if data.guest_count < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Guest count cannot be negative",
        )

    max_guests = int(get_setting(db, "family_max_guests", "5"))
    if data.guest_count > max_guests:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum {max_guests} guests allowed",
        )

    # Check schedule restrictions
    schedule_type, restriction_message = _get_current_schedule_restrictions(db)

    if schedule_type in [ScheduleType.closed, ScheduleType.maintenance]:
        swipe_service.mark_checkin_failed(db, data.member_id, SwipeOutcome.outside_hours)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=restriction_message or "Pool is currently closed"
        )

    # Check gender-based restrictions
    if schedule_type in [ScheduleType.men_only, ScheduleType.women_only]:
        member = db.query(Member).filter(Member.id == data.member_id).first()
        if member:
            member_gender = (member.gender or "").lower()

            if schedule_type == ScheduleType.men_only and member_gender not in ["male", "m"]:
                if member_gender in ["female", "f"]:
                    swipe_service.mark_checkin_failed(db, data.member_id, SwipeOutcome.outside_hours)
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Sorry, this is currently Men's Hours. Please come back during Women's Hours or Open Swim times."
                    )
                elif not member_gender:
                    # Gender not set - allow but warn (or require gender)
                    logger.warning("Check-in during men_only hours without gender set: member=%s", data.member_id)

            elif schedule_type == ScheduleType.women_only and member_gender not in ["female", "f"]:
                if member_gender in ["male", "m"]:
                    swipe_service.mark_checkin_failed(db, data.member_id, SwipeOutcome.outside_hours)
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Sorry, this is currently Women's Hours. Please come back during Men's Hours or Open Swim times."
                    )
                elif not member_gender:
                    # Gender not set - allow but warn (or require gender)
                    logger.warning("Check-in during women_only hours without gender set: member=%s", data.member_id)

    try:
        checkin = perform_checkin(db, data.member_id, data.guest_count)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_402_PAYMENT_REQUIRED:
            swipe_service.mark_checkin_failed(db, data.member_id, SwipeOutcome.no_plan)
        raise
    swipe_service.mark_checked_in(db, checkin)

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if member:
        notify_checkin(
            db,
            member_name=f"{member.first_name} {member.last_name}",
            member_id=str(member.id),
            checkin_type=checkin.checkin_type.value,
            guest_count=checkin.guest_count,
        )

    guests_msg = f" + {checkin.guest_count} guest(s)" if checkin.guest_count > 0 else ""
    logger.info("Kiosk check-in: member=%s, guests=%d", data.member_id, checkin.guest_count)
    return KioskCheckinResponse(
        checkin_id=checkin.id,
        checkin_type=checkin.checkin_type,
        guest_count=checkin.guest_count,
        message=f"Checked in successfully{guests_msg}!",
    )



KIOSK_MAX_START_DAYS_AHEAD = 62


@dataclass
class Purchase:
    """What a kiosk purchase costs and what it creates.

    Membership plans create a membership (``membership_kwargs`` go to
    ``create_membership``). Item plans create nothing: ``description`` says what the
    one-time charge was for and is written into every transaction note.
    """
    amount: Decimal
    membership_kwargs: dict = field(default_factory=dict)
    description: str | None = None

    @property
    def is_item(self) -> bool:
        return self.description is not None

    def fulfill(self, db: Session, member_id: uuid.UUID, plan_id: uuid.UUID) -> Membership | None:
        """Create the membership (None for item sales). Call once payment is secured."""
        if self.is_item:
            return None
        return create_membership(db, member_id, plan_id, **self.membership_kwargs)

    def note(self, base: str | None = None) -> str | None:
        return sale_note(self.description, base)

    def processor_description(self, plan: Plan) -> str:
        return f"{plan.name}: {self.description}" if self.is_item else f"Purchase: {plan.name}"


def _mid(membership: Membership | None) -> uuid.UUID | None:
    return membership.id if membership else None


def resolve_purchase(
    db: Session,
    plan: Plan,
    member_id: uuid.UUID,
    options=None,
    start_date: date | None = None,
) -> Purchase:
    """Price and what-to-create for a kiosk purchase.

    ``options`` carries the request's billing_mode / start_date (monthly-type plans)
    and description / amount (item plans). Monthly-type plans are either full price
    starting on the chosen date (billing follows that date), or prorated to the
    standard billing day. Items are the plan price or the entered amount. Other
    plans are always the plan price.
    """
    from app.services.pricing_service import get_member_price

    billing_mode = getattr(options, "billing_mode", None) or BillingMode.full
    start_date = start_date or getattr(options, "start_date", None)
    price = get_member_price(db, member_id, plan.id)

    if is_item_plan(plan):
        description = clean_description(getattr(options, "description", None))
        amount = resolve_item_amount(plan, getattr(options, "amount", None), list_price=price)
        return Purchase(amount=amount, description=description)

    if plan.plan_type != PlanType.monthly:
        return Purchase(amount=price)

    today = _get_local_today(db)
    start = start_date or today
    if start < today or start > today + timedelta(days=KIOSK_MAX_START_DAYS_AHEAD):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Start date must be between today and two months from now",
        )

    quote = quote_membership(price, plan.duration_months, start, billing_mode, DEFAULT_BILLING_DAY)
    kwargs = {"start_date": start}
    if billing_mode == BillingMode.prorate:
        kwargs["billing_day"] = DEFAULT_BILLING_DAY
    return Purchase(amount=quote.amount, membership_kwargs=kwargs)


@router.get("/plans")
@limiter.limit("30/minute")
def get_kiosk_plans(request: Request, db: Session = Depends(get_db), is_senior: bool = None, member_id: str = None):
    from app.services.pricing_service import get_member_price_overrides

    local_today = _get_local_today(db)

    query = db.query(Plan).filter(Plan.is_active.is_(True))

    # Filter by senior status
    if is_senior is False:
        query = query.filter(Plan.is_senior_plan == False)

    plans = query.order_by(Plan.display_order, Plan.name).all()

    # Get member-specific price overrides if member_id provided
    overrides = {}
    account_member = None
    if member_id:
        try:
            overrides = get_member_price_overrides(db, uuid.UUID(member_id))
            account_member = db.query(Member).filter(Member.id == uuid.UUID(member_id)).first()
        except (ValueError, AttributeError):
            pass

    result = []
    for p in plans:
        price = overrides.get(str(p.id), p.price)
        result.append({
            "id": str(p.id),
            "name": p.name,
            "plan_type": p.plan_type.value,
            "price": str(price),
            "regular_price": str(p.price) if str(p.id) in overrides else None,
            "swim_count": p.swim_count,
            "duration_days": p.duration_days,
            "duration_months": p.duration_months,
            "is_senior_plan": p.is_senior_plan,
            "billing_options": {
                mode.value: quote_to_dict(quote_membership(price, p.duration_months, local_today, mode, DEFAULT_BILLING_DAY))
                for mode in BillingMode
            } if p.plan_type == PlanType.monthly else None,
            "allow_charge_to_account": bool(p.allow_charge_to_account and account_member and account_member.charge_to_account_enabled),
            "open_amount": p.open_amount,
            "min_amount": str(p.min_amount) if p.min_amount is not None else None,
            "max_amount": str(p.max_amount) if p.max_amount is not None else None,
        })
    return result


def _kiosk_sound_config(db: Session) -> dict:
    from app.services.kiosk_sound_service import kiosk_sound_config
    try:
        return kiosk_sound_config(db)
    except Exception:  # sounds must never break the kiosk settings call
        logger.exception("kiosk sound config failed")
        return {"enabled": False, "events": {}}


@router.get("/sound-test")
@limiter.limit("60/minute")
def kiosk_sound_test(request: Request, db: Session = Depends(get_db)):
    """Polled by the kiosk: the latest "Test on kiosk" request from the admin."""
    from app.services.kiosk_sound_service import pending_test
    return pending_test(db)


@router.get("/settings")
@limiter.limit("60/minute")
def get_kiosk_settings(request: Request, db: Session = Depends(get_db)):
    """Public endpoint for kiosk display settings."""
    pool_name = get_setting(db, "pool_name", "Pool")
    currency = get_setting(db, "currency_symbol", "$")
    return {
        "poolName": pool_name,
        "pool_name": pool_name,
        "currency": currency,
        "timezone": get_setting(db, "timezone", "America/New_York"),
        "checkin_return_seconds": get_setting(db, "checkin_return_seconds", "8"),
        "inactivity_timeout_seconds": get_setting(db, "inactivity_timeout_seconds", "30"),
        "inactivity_warning_seconds": get_setting(db, "inactivity_warning_seconds", "10"),
        "family_max_guests": get_setting(db, "family_max_guests", "5"),
        "guest_visit_enabled": get_setting(db, "guest_visit_enabled", "true"),
        # Guest visit screen text
        "guest_welcome_title": get_setting(db, "guest_welcome_title", "Welcome, Guest!"),
        "guest_welcome_subtitle": get_setting(db, "guest_welcome_subtitle", "Enter your details to get started"),
        "guest_instructions": get_setting(db, "guest_instructions", ""),
        # Cash payment success message (used for all cash payments - guest, member, split)
        "cash_success_message": get_setting(db, "cash_success_message", "Place {amount} in the cash box."),
        "split_payment_enabled": get_setting(db, "split_payment_enabled", "true"),
        # Kiosk display settings
        "kiosk_welcome_title": get_setting(db, "kiosk_welcome_title", "Welcome to {pool_name}"),
        "kiosk_welcome_subtitle": get_setting(db, "kiosk_welcome_subtitle", "Scan your membership card to get started"),
        "kiosk_card_instruction": get_setting(db, "kiosk_card_instruction", "Hold your card near the reader"),
        "kiosk_help_text": get_setting(db, "kiosk_help_text", "Need help? Please ask a staff member."),
        "kiosk_overlay_enabled": get_setting(db, "kiosk_overlay_enabled", "false"),
        "kiosk_overlay_text": get_setting(db, "kiosk_overlay_text", ""),
        "kiosk_locked": get_setting(db, "kiosk_locked", "false"),
        "kiosk_lock_message": get_setting(db, "kiosk_lock_message", "Kiosk is currently unavailable. Please see staff."),
        "kiosk_bg_type": get_setting(db, "kiosk_bg_type", "gradient"),
        "kiosk_bg_color": get_setting(db, "kiosk_bg_color", "#0284c7"),
        "kiosk_bg_image": get_setting(db, "kiosk_bg_image", ""),
        "kiosk_bg_image_mode": get_setting(db, "kiosk_bg_image_mode", "cover"),
        "staff_exit_pin": get_setting(db, "staff_exit_pin", "0000"),
        "senior_age_threshold": get_setting(db, "senior_age_threshold", "65"),
        "kiosk_ui_scale": get_setting(db, "kiosk_ui_scale", "normal"),
        "kiosk_reload_interval_seconds": get_setting(db, "kiosk_reload_interval_seconds", "30"),
        # Add Money: max per top-up and the message shown above it (admin-editable)
        "kiosk_sounds": _kiosk_sound_config(db),
        "kiosk_topup_max": get_setting(db, "kiosk_topup_max", "500"),
        "kiosk_topup_limit_message": get_setting(
            db, "kiosk_topup_limit_message",
            "Amounts over {limit} can't be added at the kiosk. Please contact support.",
        ),
    }


@router.post("/pay/cash", response_model=PaymentResponse)
@limiter.limit("20/minute")
def pay_cash(data: CashPaymentRequest, request: Request, db: Session = Depends(get_db)):
    verify_member_pin(db, data.member_id, data.pin)
    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    from app.services.pricing_service import get_member_price
    local_today = _get_local_today(db)
    credit_used = Decimal("0.00")
    purchase = resolve_purchase(db, plan, data.member_id, data)
    base_price = purchase.amount
    effective_price = base_price

    # Apply account credit if requested
    if data.use_credit and member.credit_balance > 0:
        credit_used = min(member.credit_balance, base_price)
        effective_price = base_price - credit_used
        member.credit_balance -= credit_used

    # If credit covers entire amount, no cash needed
    if effective_price <= 0:
        membership = purchase.fulfill(db, data.member_id, data.plan_id)
        credit_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.payment,
            payment_method=PaymentMethod.credit,
            amount=credit_used,
            plan_id=data.plan_id,
            membership_id=_mid(membership),
            notes=purchase.note("Paid with account credit"),
        )
        db.add(credit_tx)
        db.commit()
        db.refresh(credit_tx)
        logger.info("Kiosk credit-only payment: member=%s, plan=%s, credit=$%s", data.member_id, data.plan_id, credit_used)
        return PaymentResponse(
            success=True,
            transaction_id=credit_tx.id,
            membership_id=_mid(membership),
            credit_used=credit_used,
            message=f"Paid ${credit_used} with account credit.",
        )

    # Validate cash amount covers remaining price
    if data.amount_tendered < effective_price:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum ${effective_price} required (after ${credit_used} credit applied)",
        )

    # Create membership
    membership = purchase.fulfill(db, data.member_id, data.plan_id)

    # Handle cash payment for remaining amount
    change_due = Decimal("0.00")
    credit_added = Decimal("0.00")
    overpayment = data.amount_tendered - effective_price

    if overpayment > 0:
        if data.wants_change:
            change_due = overpayment
        else:
            member.credit_balance += overpayment
            credit_added = overpayment

    # Create cash transaction first
    cash_tx = Transaction(
        member_id=data.member_id,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.cash,
        amount=data.amount_tendered,
        plan_id=data.plan_id,
        membership_id=_mid(membership),
        notes=purchase.note("Cash portion of payment" if credit_used > 0 else None),
    )
    db.add(cash_tx)
    db.flush()  # Get ID for linking

    # Record credit transaction if credit was used (linked to cash tx)
    if credit_used > 0:
        credit_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.payment,
            payment_method=PaymentMethod.credit,
            amount=credit_used,
            plan_id=data.plan_id,
            membership_id=_mid(membership),
            notes=purchase.note("Credit portion of payment"),
            related_transaction_id=cash_tx.id,
        )
        db.add(credit_tx)

    # Record credit_add transaction if overpayment was added to account (linked to cash tx)
    if credit_added > 0:
        credit_add_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.credit_add,
            payment_method=PaymentMethod.cash,
            amount=credit_added,
            notes="Overpayment added as credit",
            related_transaction_id=cash_tx.id,
        )
        db.add(credit_add_tx)

    db.commit()
    db.refresh(cash_tx)

    if credit_used > 0:
        msg = f"Payment recorded: ${credit_used} credit + ${data.amount_tendered} cash."
    elif change_due > 0:
        msg = f"Payment recorded. ${change_due} change due."
    elif credit_added > 0:
        msg = f"Payment recorded. ${credit_added} added to your account credit."
    else:
        msg = "Payment recorded successfully."

    logger.info("Kiosk cash payment: member=%s, plan=%s, cash=$%s, credit=$%s", data.member_id, data.plan_id, data.amount_tendered, credit_used)
    return PaymentResponse(
        success=True,
        transaction_id=cash_tx.id,
        membership_id=_mid(membership),
        change_due=change_due,
        credit_added=credit_added,
        credit_used=credit_used,
        message=msg,
    )


@router.post("/pay/card", response_model=PaymentResponse)
@limiter.limit("20/minute")
def pay_card(data: CardPaymentRequest, request: Request, db: Session = Depends(get_db)):
    verify_member_pin(db, data.member_id, data.pin)

    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    from app.services.pricing_service import get_member_price
    local_today = _get_local_today(db)
    credit_used = Decimal("0.00")
    purchase = resolve_purchase(db, plan, data.member_id, data)
    base_price = purchase.amount
    effective_price = base_price

    # Apply account credit if requested
    if data.use_credit and member.credit_balance > 0:
        credit_used = min(member.credit_balance, base_price)
        effective_price = base_price - credit_used
        member.credit_balance -= credit_used

    # If credit covers entire amount, no card charge needed
    if effective_price <= 0:
        membership = purchase.fulfill(db, data.member_id, data.plan_id)
        credit_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.payment,
            payment_method=PaymentMethod.credit,
            amount=credit_used,
            plan_id=data.plan_id,
            membership_id=_mid(membership),
            notes=purchase.note("Paid with account credit"),
        )
        db.add(credit_tx)
        db.commit()
        db.refresh(credit_tx)
        logger.info("Kiosk credit-only payment: member=%s, plan=%s, credit=$%s", data.member_id, data.plan_id, credit_used)
        return PaymentResponse(
            success=True,
            transaction_id=credit_tx.id,
            membership_id=_mid(membership),
            credit_used=credit_used,
            message=f"Paid ${credit_used} with account credit.",
        )

    # Process card payment for remaining amount
    if data.saved_card_id:
        # Use saved card - note: charge_saved_card_now handles membership creation
        tx = charge_saved_card_now(
            db, data.saved_card_id, data.plan_id, data.member_id,
            amount_override=effective_price, description=purchase.description, **purchase.membership_kwargs,
        )

        # If credit was used, record credit transaction (linked to card tx)
        if credit_used > 0:
            credit_tx = Transaction(
                member_id=data.member_id,
                transaction_type=TransactionType.payment,
                payment_method=PaymentMethod.credit,
                amount=credit_used,
                plan_id=data.plan_id,
                membership_id=tx.membership_id,
                notes=purchase.note("Credit portion of payment"),
                related_transaction_id=tx.id,
            )
            db.add(credit_tx)
            db.commit()

        logger.info("Kiosk card payment: member=%s, plan=%s, card=$%s, credit=$%s", data.member_id, data.plan_id, effective_price, credit_used)
        return PaymentResponse(
            success=True,
            transaction_id=tx.id,
            membership_id=tx.membership_id,
            credit_used=credit_used,
            message=f"Payment processed: ${credit_used} credit + ${effective_price} card." if credit_used > 0 else "Saved card payment processed successfully.",
        )

    # New card payment
    tx = process_card_payment(db, data.member_id, data.plan_id, amount=effective_price,
                              description=purchase.description, **purchase.membership_kwargs)

    # If credit was used, record credit transaction (linked to card tx)
    if credit_used > 0:
        credit_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.payment,
            payment_method=PaymentMethod.credit,
            amount=credit_used,
            plan_id=data.plan_id,
            membership_id=tx.membership_id,
            notes=purchase.note("Credit portion of payment"),
            related_transaction_id=tx.id,
        )
        db.add(credit_tx)

    if data.save_card and data.card_last4:
        adapter = get_payment_adapter(db)
        token = adapter.tokenize_card(data.card_last4, data.card_brand or "", str(data.member_id))
        friendly = data.friendly_name or f"{data.card_brand or 'Card'} ending {data.card_last4}"
        card = SavedCard(
            member_id=data.member_id,
            processor_token=token,
            card_last4=data.card_last4,
            card_brand=data.card_brand,
            friendly_name=friendly,
        )
        db.add(card)

    db.commit()

    logger.info("Kiosk card payment: member=%s, plan=%s, card=$%s, credit=$%s", data.member_id, data.plan_id, effective_price, credit_used)
    return PaymentResponse(
        success=True,
        transaction_id=tx.id,
        membership_id=tx.membership_id,
        credit_used=credit_used,
        message=f"Payment processed: ${credit_used} credit + ${effective_price} card." if credit_used > 0 else "Card payment processed successfully.",
    )


@router.post("/pay/card/manual", response_model=PaymentResponse)
@limiter.limit("10/minute")
def pay_card_manual(data: ManualCardPaymentRequest, request: Request, db: Session = Depends(get_db)):
    """
    Process a card-not-present payment with manual card entry.

    Use this when the terminal is not available and card details must be entered manually.
    Requires full card number, expiration, and CVV.
    """
    verify_member_pin(db, data.member_id, data.pin)

    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    # Validate card number format (basic validation)
    card_number = data.card_number.replace(" ", "").replace("-", "")
    if not card_number.isdigit() or len(card_number) < 13 or len(card_number) > 19:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid card number format"
        )

    # Validate expiration format (MMYY) and check if card is expired
    if not data.exp_date.isdigit() or len(data.exp_date) != 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expiration must be in MMYY format"
        )

    exp_month = int(data.exp_date[:2])
    exp_year = int(data.exp_date[2:])
    if exp_month < 1 or exp_month > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid expiration month")

    exp_year_full = 2000 + exp_year
    now = datetime.now()
    if exp_year_full < now.year or (exp_year_full == now.year and exp_month < now.month):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Card has expired")

    # Validate CVV format
    if not data.cvv.isdigit() or len(data.cvv) < 3 or len(data.cvv) > 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CVV must be 3-4 digits"
        )

    from app.services.pricing_service import get_member_price
    local_today = _get_local_today(db)
    credit_used = Decimal("0.00")
    purchase = resolve_purchase(db, plan, data.member_id, data)
    base_price = purchase.amount
    effective_price = base_price

    # Apply account credit if requested
    if data.use_credit and member.credit_balance > 0:
        credit_used = min(member.credit_balance, base_price)
        effective_price = base_price - credit_used
        member.credit_balance -= credit_used

    # If credit covers entire amount, no card charge needed
    if effective_price <= 0:
        membership = purchase.fulfill(db, data.member_id, data.plan_id)
        credit_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.payment,
            payment_method=PaymentMethod.credit,
            amount=credit_used,
            plan_id=data.plan_id,
            membership_id=_mid(membership),
            notes=purchase.note("Paid with account credit"),
        )
        db.add(credit_tx)
        db.commit()
        db.refresh(credit_tx)
        logger.info("Kiosk credit-only payment: member=%s, plan=%s, credit=$%s", data.member_id, data.plan_id, credit_used)
        return PaymentResponse(
            success=True,
            transaction_id=credit_tx.id,
            membership_id=_mid(membership),
            credit_used=credit_used,
            message=f"Paid ${credit_used} with account credit.",
        )

    # Process manual card payment
    adapter = get_payment_adapter(db)

    # Check if adapter supports manual card entry
    if not hasattr(adapter, 'process_manual_card_sale'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Manual card entry not supported by current payment processor"
        )

    customer_name = f"{member.first_name} {member.last_name}"
    charge_result = adapter.process_manual_card_sale(
        card_number=card_number,
        exp_date=data.exp_date,
        cvv=data.cvv,
        amount=effective_price,
        member_id=str(data.member_id),
        description=purchase.processor_description(plan),
        save_card=data.save_card,
        customer_name=customer_name,
    )

    if not charge_result.success:
        # Restore credit if payment failed
        if credit_used > 0:
            member.credit_balance += credit_used
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=charge_result.message or "Card payment declined"
        )

    # Create membership
    membership = purchase.fulfill(db, data.member_id, data.plan_id)

    # Record card payment transaction first
    card_last4 = card_number[-4:]
    card_tx = Transaction(
        member_id=data.member_id,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.card,
        amount=effective_price,
        plan_id=data.plan_id,
        membership_id=_mid(membership),
        reference_id=charge_result.reference_id,
        notes=purchase.note(f"Manual card entry - ****{card_last4}"),
    )
    db.add(card_tx)
    db.flush()  # Get ID for linking

    # Record credit transaction if credit was used (linked to card tx)
    if credit_used > 0:
        credit_tx = Transaction(
            member_id=data.member_id,
            transaction_type=TransactionType.payment,
            payment_method=PaymentMethod.credit,
            amount=credit_used,
            plan_id=data.plan_id,
            membership_id=_mid(membership),
            notes=purchase.note("Credit portion of payment"),
            related_transaction_id=card_tx.id,
        )
        db.add(credit_tx)

    # Save the card if requested and we got a token back
    if data.save_card and charge_result.card_token:
        # Detect card brand from first digit
        card_brand = _detect_card_brand(card_number)
        friendly = f"{card_brand} ending {card_last4}"
        saved_card = SavedCard(
            member_id=data.member_id,
            processor_token=charge_result.card_token,
            card_last4=card_last4,
            card_brand=card_brand,
            friendly_name=friendly,
        )
        db.add(saved_card)

    db.commit()
    db.refresh(card_tx)

    logger.info(
        "Kiosk manual card payment: member=%s, plan=%s, card=$%s, credit=$%s",
        data.member_id, data.plan_id, effective_price, credit_used
    )

    msg = "Card payment processed successfully."
    if credit_used > 0:
        msg = f"Payment processed: ${credit_used} credit + ${effective_price} card."
    if data.save_card and charge_result.card_token:
        msg += " Card saved for future use."

    return PaymentResponse(
        success=True,
        transaction_id=card_tx.id,
        membership_id=_mid(membership),
        credit_used=credit_used,
        message=msg,
    )


def _detect_card_brand(card_number: str) -> str:
    """Detect card brand from card number prefix."""
    if card_number.startswith("4"):
        return "Visa"
    elif card_number.startswith(("51", "52", "53", "54", "55")) or (
        len(card_number) >= 4 and 2221 <= int(card_number[:4]) <= 2720
    ):
        return "Mastercard"
    elif card_number.startswith(("34", "37")):
        return "Amex"
    elif card_number.startswith(("6011", "65")) or (
        len(card_number) >= 6 and 644 <= int(card_number[:3]) <= 649
    ):
        return "Discover"
    else:
        return "Card"


@router.post("/pay/split", response_model=PaymentResponse)
@limiter.limit("10/minute")
def pay_split(data: SplitPaymentRequest, request: Request, db: Session = Depends(get_db)):
    split_enabled = get_setting(db, "split_payment_enabled", "true")
    if split_enabled != "true":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Split payments are disabled")

    verify_member_pin(db, data.member_id, data.pin)

    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    purchase = resolve_purchase(db, plan, data.member_id, data)
    plan_price = purchase.amount

    if data.cash_amount >= plan_price:
        tx, change_due, credit_added = process_cash_payment(
            db, data.member_id, data.plan_id, data.cash_amount,
            amount_override=plan_price, description=purchase.description, **purchase.membership_kwargs,
        )
        return PaymentResponse(
            success=True,
            transaction_id=tx.id,
            membership_id=tx.membership_id,
            credit_added=credit_added,
            message="Full amount covered by cash.",
        )

    if data.cash_amount <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cash amount must be greater than zero for split payment",
        )

    card_amount = plan_price - data.cash_amount

    # Charge the card portion
    adapter = get_payment_adapter(db)
    if data.saved_card_id:
        saved_card = db.query(SavedCard).filter(
            SavedCard.id == data.saved_card_id, SavedCard.member_id == data.member_id
        ).first()
        if not saved_card:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved card not found")
        customer_name = f"{member.first_name} {member.last_name}"
        charge_result = adapter.charge_saved_card(
            token=saved_card.processor_token,
            amount=card_amount,
            member_id=str(data.member_id),
            description=f"Split payment (card portion): {purchase.processor_description(plan)}",
            customer_name=customer_name,
        )
        if not charge_result.success:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=charge_result.message or "Card charge failed",
            )
        card_reference = charge_result.reference_id
    else:
        session = adapter.initiate_payment(card_amount, str(data.member_id), f"Split payment (card portion): {purchase.processor_description(plan)}")
        card_reference = session.session_id

    # Create the membership once
    membership = purchase.fulfill(db, data.member_id, data.plan_id)

    # Record cash transaction first
    cash_tx = Transaction(
        member_id=data.member_id,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.cash,
        amount=data.cash_amount,
        plan_id=data.plan_id,
        membership_id=_mid(membership),
        notes=purchase.note("Split payment (cash portion)"),
    )
    db.add(cash_tx)
    db.flush()  # Get ID for linking

    # Record card transaction linked to cash transaction
    card_tx = Transaction(
        member_id=data.member_id,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.card,
        amount=card_amount,
        plan_id=data.plan_id,
        membership_id=_mid(membership),
        reference_id=card_reference,
        notes=purchase.note("Split payment (card portion)"),
        related_transaction_id=cash_tx.id,
    )
    db.add(card_tx)

    db.commit()
    db.refresh(cash_tx)

    logger.info("Kiosk split payment: member=%s, plan=%s, cash=$%s, card=$%s", data.member_id, data.plan_id, data.cash_amount, card_amount)
    return PaymentResponse(
        success=True,
        transaction_id=cash_tx.id,
        membership_id=_mid(membership),
        message=f"Split payment: ${data.cash_amount} cash + ${card_amount} card.",
    )


# ==================== ADD MONEY (top-up) ====================
# Credit is only added after a real payment. The old /add-credit endpoint credited any typed
# amount with no payment at all and was removed on 2026-11-15.

def _topup_member(db: Session, member_id: uuid.UUID, pin: str) -> Member:
    verify_member_pin(db, member_id, pin)
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    return member


def _topup_response(member: Member, tx: Transaction, amount: Decimal, how: str, card_saved: bool = False) -> TopUpResponse:
    paid_debt = member.credit_balance - amount < 0
    msg = (f"${amount:.2f} paid toward your balance ({how})." if paid_debt
           else f"${amount:.2f} added to your account ({how}).")
    if card_saved:
        msg += " Card saved for future use."
    return TopUpResponse(success=True, transaction_id=tx.id, amount_added=amount,
                         credit_balance=member.credit_balance, card_saved=card_saved, message=msg)


@router.post("/topup/cash", response_model=TopUpResponse)
@limiter.limit("10/minute")
def topup_cash_endpoint(data: TopUpCashRequest, request: Request, db: Session = Depends(get_db)):
    from app.services.topup_service import topup_cash
    member = _topup_member(db, data.member_id, data.pin)
    tx, added = topup_cash(db, member, data.amount, data.description, data.amount_tendered)
    return _topup_response(member, tx, added, "cash")


@router.post("/topup/card", response_model=TopUpResponse)
@limiter.limit("10/minute")
def topup_card_endpoint(data: TopUpCardRequest, request: Request, db: Session = Depends(get_db)):
    from app.services.topup_service import topup_saved_card
    member = _topup_member(db, data.member_id, data.pin)
    tx = topup_saved_card(db, member, data.amount, data.description, data.saved_card_id)
    return _topup_response(member, tx, tx.amount, "card")


@router.post("/topup/card/manual", response_model=TopUpResponse)
@limiter.limit("10/minute")
def topup_manual_card_endpoint(data: TopUpManualCardRequest, request: Request, db: Session = Depends(get_db)):
    from app.services.topup_service import topup_manual_card
    member = _topup_member(db, data.member_id, data.pin)
    tx, saved = topup_manual_card(db, member, data.amount, data.description, data.card_number,
                                  data.exp_date, data.cvv, data.save_card)
    return _topup_response(member, tx, tx.amount, "card", card_saved=saved)


@router.post("/pay/credit", response_model=PaymentResponse)
@limiter.limit("20/minute")
def pay_credit(data: CreditPaymentRequest, request: Request, db: Session = Depends(get_db)):
    """Pay for a plan using account credit balance."""
    verify_member_pin(db, data.member_id, data.pin)

    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    if member.credit_balance <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No credit balance available")

    purchase = resolve_purchase(db, plan, data.member_id, data)
    effective_plan_price = purchase.amount
    credit_to_use = min(member.credit_balance, effective_plan_price)
    remaining = effective_plan_price - credit_to_use

    if remaining > 0:
        # Partial credit - return the remaining amount needed
        return PaymentResponse(
            success=False,
            credit_used=credit_to_use,
            remaining_due=remaining,
            message=f"Credit of ${credit_to_use} will be applied. ${remaining} remaining to pay.",
        )

    # Full credit payment - deduct credit and create membership
    member.credit_balance -= credit_to_use
    membership = purchase.fulfill(db, data.member_id, data.plan_id)

    # Record credit transaction
    credit_tx = Transaction(
        member_id=data.member_id,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.credit,
        amount=credit_to_use,
        plan_id=data.plan_id,
        membership_id=_mid(membership),
        notes=purchase.note("Paid with account credit"),
    )
    db.add(credit_tx)
    db.commit()
    db.refresh(credit_tx)

    logger.info("Kiosk credit payment: member=%s, plan=%s, credit=$%s", data.member_id, data.plan_id, credit_to_use)
    return PaymentResponse(
        success=True,
        transaction_id=credit_tx.id,
        membership_id=_mid(membership),
        credit_used=credit_to_use,
        message=f"Paid ${credit_to_use} with account credit." + ("" if purchase.is_item else " Enjoy your swim!"),
    )


@router.post("/quote")
@limiter.limit("60/minute")
def quote_purchase(data: KioskQuoteRequest, request: Request, db: Session = Depends(get_db)):
    """Price and dates for a monthly-type plan with the chosen billing mode and start date."""
    plan = db.query(Plan).filter(Plan.id == data.plan_id, Plan.is_active.is_(True)).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    purchase = resolve_purchase(db, plan, data.member_id, data)
    amount, kwargs = purchase.amount, purchase.membership_kwargs
    if plan.plan_type != PlanType.monthly:
        return {"amount": str(amount), "quote": None}

    from app.services.pricing_service import get_member_price
    quote = quote_membership(
        get_member_price(db, data.member_id, plan.id), plan.duration_months,
        kwargs["start_date"], data.billing_mode, DEFAULT_BILLING_DAY,
    )
    return {"amount": str(amount), "quote": quote_to_dict(quote)}


@router.post("/pay/account", response_model=PaymentResponse)
@limiter.limit("20/minute")
def pay_on_account(data: AccountPaymentRequest, request: Request, db: Session = Depends(get_db)):
    """Buy a plan on account: the member checks in normally and owes the amount."""
    verify_member_pin(db, data.member_id, data.pin)

    plan = db.query(Plan).filter(Plan.id == data.plan_id, Plan.is_active.is_(True)).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).with_for_update().first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    if not (plan.allow_charge_to_account and member.charge_to_account_enabled):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Charging to account is not available for this plan. Please see staff.",
        )

    purchase = resolve_purchase(db, plan, data.member_id, data)
    amount = purchase.amount
    new_balance = member.credit_balance - amount
    limit = member.charge_to_account_limit
    if limit is not None and new_balance < -limit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your account limit has been reached. Please see staff.",
        )

    member.credit_balance = new_balance
    membership = purchase.fulfill(db, data.member_id, data.plan_id)
    tx = Transaction(
        member_id=data.member_id,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.credit,
        amount=amount,
        plan_id=data.plan_id,
        membership_id=_mid(membership),
        notes=purchase.note(f"Charged to account — balance after: ${new_balance}"),
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)

    logger.info("Kiosk charge to account: member=%s, plan=%s, amount=$%s, balance=$%s",
                data.member_id, plan.name, amount, new_balance)
    return PaymentResponse(
        success=True,
        transaction_id=tx.id,
        membership_id=_mid(membership),
        message=f"${amount} was added to your account." + ("" if purchase.is_item else " Enjoy your swim!"),
    )


@router.post("/notify/change")
@limiter.limit("10/minute")
def notify_change(request: Request, member_id: uuid.UUID = None, amount: str = "0", db: Session = Depends(get_db)):
    member = db.query(Member).filter(Member.id == member_id).first() if member_id else None
    name = f"{member.first_name} {member.last_name}" if member else "Guest"
    sent = send_change_notification(db, name, amount)
    return {"notification_sent": sent}


@router.post("/freeze")
@limiter.limit("10/minute")
def kiosk_freeze(data: KioskFreezeRequest, request: Request, db: Session = Depends(get_db)):
    verify_member_pin(db, data.member_id, data.pin)
    membership = (
        db.query(Membership)
        .filter(Membership.member_id == data.member_id, Membership.is_active.is_(True))
        .first()
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active membership found")
    freeze = freeze_membership(db, membership.id, freeze_days=data.freeze_days, freeze_end=data.freeze_end)
    end_str = str(freeze.freeze_end) if freeze.freeze_end else "until further notice"
    return {"message": f"Membership frozen until {end_str}", "freeze_end": str(freeze.freeze_end)}


@router.post("/unfreeze")
@limiter.limit("10/minute")
def kiosk_unfreeze(data: KioskUnfreezeRequest, request: Request, db: Session = Depends(get_db)):
    verify_member_pin(db, data.member_id, data.pin)
    membership = (
        db.query(Membership)
        .filter(Membership.member_id == data.member_id, Membership.is_active.is_(True))
        .first()
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active membership found")
    unfreeze_membership(db, membership.id)
    return {"message": "Membership unfrozen. Welcome back!"}


@router.get("/saved-cards", response_model=list[SavedCardDetailResponse])
@limiter.limit("15/minute")
def list_saved_cards(
    request: Request,
    member_id: uuid.UUID = None,
    pin: str = None,
    db: Session = Depends(get_db),
):
    if not member_id or not pin:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="member_id and pin required")
    verify_member_pin(db, member_id, pin)
    cards = db.query(SavedCard).filter(SavedCard.member_id == member_id).all()
    result = []
    for c in cards:
        plan_name = None
        if c.auto_charge_plan_id:
            plan = db.query(Plan).filter(Plan.id == c.auto_charge_plan_id).first()
            plan_name = plan.name if plan else None
        result.append(SavedCardDetailResponse(
            id=c.id,
            card_last4=c.card_last4,
            card_brand=c.card_brand,
            friendly_name=c.friendly_name,
            is_default=c.is_default,
            auto_charge_enabled=c.auto_charge_enabled,
            auto_charge_plan_name=plan_name,
            next_charge_date=c.next_charge_date,
        ))
    return result


@router.post("/saved-cards", response_model=SavedCardResponse, status_code=201)
@limiter.limit("10/minute")
def save_card(data: SavedCardRequest, request: Request, member_id: uuid.UUID = None, db: Session = Depends(get_db)):
    if not member_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="member_id required")
    friendly = data.friendly_name or f"{data.card_brand or 'Card'} ending {data.card_last4}"
    card = SavedCard(
        member_id=member_id,
        processor_token=data.processor_token,
        card_last4=data.card_last4,
        card_brand=data.card_brand,
        friendly_name=friendly,
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return card


@router.post("/saved-cards/tokenize", response_model=SavedCardResponse, status_code=201)
@limiter.limit("10/minute")
def tokenize_and_save_card(data: TokenizeCardRequest, request: Request, db: Session = Depends(get_db)):
    verify_member_pin(db, data.member_id, data.pin)
    adapter = get_payment_adapter(db)
    token = adapter.tokenize_card(data.card_last4, data.card_brand or "", str(data.member_id))
    friendly = data.friendly_name or f"{data.card_brand or 'Card'} ending {data.card_last4}"
    card = SavedCard(
        member_id=data.member_id,
        processor_token=token,
        card_last4=data.card_last4,
        card_brand=data.card_brand,
        friendly_name=friendly,
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return card


@router.post("/saved-cards/tokenize-swipe", response_model=SavedCardResponse, status_code=201)
@limiter.limit("10/minute")
def tokenize_card_from_swipe(data: TokenizeTrackDataRequest, request: Request, db: Session = Depends(get_db)):
    """
    Tokenize a card from magnetic stripe track data (card reader swipe).
    Parses Track 1 or Track 2 data and creates a real token via the payment processor.
    """
    if data.pin:
        verify_member_pin(db, data.member_id, data.pin)

    # Verify member exists
    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    adapter = get_payment_adapter(db)

    # Check if adapter supports track data tokenization
    if not hasattr(adapter, 'tokenize_from_track_data'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current payment processor does not support card reader tokenization"
        )

    try:
        token, last4, card_brand = adapter.tokenize_from_track_data(data.track_data, str(data.member_id))
    except ValueError as e:
        logger.warning("Failed to parse track data: member=%s, error=%s", data.member_id, e)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except RuntimeError as e:
        logger.error("Failed to tokenize card: member=%s, error=%s", data.member_id, e)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    friendly = data.friendly_name or f"{card_brand or 'Card'} ending {last4}"
    card = SavedCard(
        member_id=data.member_id,
        processor_token=token,
        card_last4=last4,
        card_brand=card_brand,
        friendly_name=friendly,
    )
    db.add(card)
    db.commit()
    db.refresh(card)

    logger.info("Card tokenized from swipe: member=%s, last4=%s, brand=%s", data.member_id, last4, card_brand)
    return card


@router.post("/saved-cards/tokenize-full", response_model=SavedCardResponse, status_code=201)
@limiter.limit("10/minute")
def tokenize_card_from_full_details(data: TokenizeFullCardRequest, request: Request, db: Session = Depends(get_db)):
    """
    Tokenize a card from full card details (typically from hosted payment page callback).
    Creates a real token via the payment processor.
    """
    if data.pin:
        verify_member_pin(db, data.member_id, data.pin)

    # Verify member exists
    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    adapter = get_payment_adapter(db)

    # Check if adapter supports full card tokenization
    if not hasattr(adapter, 'generate_card_token'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current payment processor does not support card tokenization"
        )

    try:
        token, last4, card_brand = adapter.generate_card_token(data.card_number, data.exp_date, str(data.member_id), cvv=data.cvv or "")
    except RuntimeError as e:
        logger.error("Failed to tokenize card: member=%s, error=%s", data.member_id, e)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    friendly = data.friendly_name or f"{card_brand or 'Card'} ending {last4}"
    card = SavedCard(
        member_id=data.member_id,
        processor_token=token,
        card_last4=last4,
        card_brand=card_brand,
        friendly_name=friendly,
    )
    db.add(card)
    db.commit()
    db.refresh(card)

    logger.info("Card tokenized from full details: member=%s, last4=%s, brand=%s", data.member_id, last4, card_brand)
    return card


@router.get("/hosted-payment-session", response_model=HostedPaymentSessionResponse)
@limiter.limit("20/minute")
def get_hosted_payment_session(request: Request, db: Session = Depends(get_db)):
    """
    Get hosted payment page configuration for PayWithConverge.js lightbox.
    Only available when using HiTech/Converge payment processor.
    """
    adapter = get_payment_adapter(db)

    if not hasattr(adapter, 'get_hosted_payment_session'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current payment processor does not support hosted payment pages"
        )

    session_data = adapter.get_hosted_payment_session()
    return HostedPaymentSessionResponse(**session_data)


@router.put("/saved-cards/{card_id}", response_model=SavedCardResponse)
@limiter.limit("10/minute")
def update_saved_card(card_id: uuid.UUID, data: SavedCardUpdateRequest, request: Request, db: Session = Depends(get_db)):
    card = db.query(SavedCard).filter(SavedCard.id == card_id).first()
    if not card:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
    card.friendly_name = data.friendly_name
    db.commit()
    db.refresh(card)
    return card


@router.delete("/saved-cards/{card_id}")
@limiter.limit("10/minute")
def delete_saved_card(
    card_id: uuid.UUID,
    request: Request,
    member_id: uuid.UUID = None,
    pin: str = None,
    db: Session = Depends(get_db),
):
    if not member_id or not pin:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="member_id and pin required")
    verify_member_pin(db, member_id, pin)
    card = db.query(SavedCard).filter(SavedCard.id == card_id, SavedCard.member_id == member_id).first()
    if not card:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
    db.delete(card)
    db.commit()
    return {"message": "Card removed"}


@router.put("/saved-cards/{card_id}/default")
@limiter.limit("10/minute")
def set_default_card(
    card_id: uuid.UUID,
    data: SetDefaultCardRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    verify_member_pin(db, data.member_id, data.pin)
    card = db.query(SavedCard).filter(SavedCard.id == card_id, SavedCard.member_id == data.member_id).first()
    if not card:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
    # Clear default on all other cards
    db.query(SavedCard).filter(
        SavedCard.member_id == data.member_id, SavedCard.id != card_id
    ).update({"is_default": False})
    card.is_default = True
    db.commit()
    return {"message": "Default card updated"}


@router.post("/saved-cards/{card_id}/auto-charge")
@limiter.limit("10/minute")
def enable_auto_charge_endpoint(
    card_id: uuid.UUID,
    data: AutoChargeRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    verify_member_pin(db, data.member_id, data.pin)
    card = enable_auto_charge(db, card_id, data.plan_id, data.member_id)
    return {"message": "Auto-charge enabled", "next_charge_date": str(card.next_charge_date)}


@router.delete("/saved-cards/{card_id}/auto-charge")
@limiter.limit("10/minute")
def disable_auto_charge_endpoint(
    card_id: uuid.UUID,
    data: AutoChargeDisableRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    verify_member_pin(db, data.member_id, data.pin)
    disable_auto_charge(db, card_id, data.member_id)
    return {"message": "Auto-charge disabled"}


def _guest_pricing(plan: Plan, data) -> tuple[Decimal, str | None]:
    """(amount due, item description or None) for a guest purchase."""
    if is_item_plan(plan):
        return resolve_item_amount(plan, data.amount), clean_description(data.description)
    return plan.price, None


def _guest_item_sale(db: Session, plan: Plan, name: str, phone: str | None, description: str, amount: Decimal,
                     parts: list[tuple[PaymentMethod, Decimal, str | None, str | None]], message: str) -> GuestVisitResponse:
    """Record a guest's item purchase: one payment transaction per part, no guest visit.

    The guest's phone goes on the transaction so the Item Sales page can show it,
    the way Guest Visits shows it for swims.
    """
    first = None
    phone = (phone or "").strip() or None
    for method, part_amount, reference, base_note in parts:
        tx = Transaction(
            member_id=None,
            guest_name=name,
            phone=phone,
            transaction_type=TransactionType.payment,
            payment_method=method,
            amount=part_amount,
            plan_id=plan.id,
            reference_id=reference,
            notes=sale_note(description, base_note),
            related_transaction_id=first.id if first else None,
        )
        db.add(tx)
        db.flush()
        first = first or tx
    db.commit()
    logger.info("Guest item sale: name=%s, plan=%s, amount=$%s, for=%s", name, plan.name, amount, description)
    return GuestVisitResponse(visit_id=None, amount_paid=amount, message=message)


@router.post("/guest", response_model=GuestVisitResponse)
@limiter.limit("15/minute")
def guest_visit(data: GuestVisitRequest, request: Request, db: Session = Depends(get_db)):
    guest_enabled = get_setting(db, "guest_visit_enabled", "true")
    if guest_enabled != "true":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Guest visits are disabled")

    plan = db.query(Plan).filter(Plan.id == data.plan_id, Plan.is_active.is_(True)).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    price, item_description = _guest_pricing(plan, data)

    # Calculate overpayment for cash
    overpayment = Decimal("0.00")
    if data.payment_method == "cash" and data.cash_tendered:
        overpayment = data.cash_tendered - price
        if overpayment < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cash amount is less than plan price")

    if item_description:
        method = PaymentMethod.cash if data.payment_method == "cash" else PaymentMethod.card
        paid = data.cash_tendered if data.cash_tendered else price
        note = f"Guest: {data.name}" + (f" (Overpaid: ${overpayment:.2f} - no change given)" if overpayment > 0 else "")
        if data.payment_method == "cash":
            currency = get_setting(db, "currency_symbol", "$")
            cash_msg = get_setting(db, "cash_success_message", "Place {amount} in the cash box.")
            message = f"Thank you, {data.name}! " + cash_msg.replace("{amount}", f"{currency}{price:.2f}")
        else:
            message = f"Thank you, {data.name}!"
        return _guest_item_sale(db, plan, data.name, data.phone, item_description, price, [(method, paid, None, note)], message)

    visit = GuestVisit(
        name=data.name,
        phone=data.phone,
        payment_method=data.payment_method,
        amount_paid=data.cash_tendered if data.cash_tendered else plan.price,
        plan_id=plan.id,
        plan_name=plan.name,
        plan_price=plan.price,
    )
    db.add(visit)

    # Create a transaction record for revenue tracking
    payment_method_enum = PaymentMethod.cash if data.payment_method == "cash" else PaymentMethod.card
    notes = f"Guest visit: {data.name} - {plan.name}"
    if overpayment > 0:
        notes += f" (Overpaid: ${overpayment:.2f} - no change given)"

    transaction = Transaction(
        member_id=None,  # Guest visit, no member
        transaction_type=TransactionType.payment,
        payment_method=payment_method_enum,
        amount=data.cash_tendered if data.cash_tendered else plan.price,
        notes=notes,
    )
    db.add(transaction)

    db.commit()
    db.refresh(visit)
    logger.info("Guest visit: name=%s, plan=%s, amount=$%s", data.name, plan.name, plan.price)

    # Use cash success message for cash payments
    if data.payment_method == "cash":
        currency = get_setting(db, "currency_symbol", "$")
        cash_msg = get_setting(db, "cash_success_message", "Place {amount} in the cash box.")
        cash_msg = cash_msg.replace("{amount}", f"{currency}{plan.price:.2f}")
        return GuestVisitResponse(visit_id=visit.id, amount_paid=plan.price, message=f"Welcome, {data.name}! {cash_msg}")

    return GuestVisitResponse(visit_id=visit.id, amount_paid=plan.price, message=f"Welcome, {data.name}! Enjoy your swim.")


@router.post("/guest/pay/card", response_model=GuestVisitResponse)
@limiter.limit("10/minute")
def guest_pay_card(data: GuestCardPaymentRequest, request: Request, db: Session = Depends(get_db)):
    """
    Process a card payment for a guest visit with manual card entry.
    """
    guest_enabled = get_setting(db, "guest_visit_enabled", "true")
    if guest_enabled != "true":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Guest visits are disabled")

    plan = db.query(Plan).filter(Plan.id == data.plan_id, Plan.is_active.is_(True)).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    price, item_description = _guest_pricing(plan, data)

    # Validate card number format
    card_number = data.card_number.replace(" ", "").replace("-", "")
    if not card_number.isdigit() or len(card_number) < 13 or len(card_number) > 19:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid card number format")

    # Validate expiration format (MMYY) and check if card is expired
    if not data.exp_date.isdigit() or len(data.exp_date) != 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Expiration must be in MMYY format")

    exp_month = int(data.exp_date[:2])
    exp_year = int(data.exp_date[2:])
    if exp_month < 1 or exp_month > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid expiration month")

    # Convert 2-digit year to 4-digit (assume 20xx)
    exp_year_full = 2000 + exp_year
    now = datetime.now()
    # Card expires at the end of the expiration month
    if exp_year_full < now.year or (exp_year_full == now.year and exp_month < now.month):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Card has expired")

    # Validate CVV format
    if not data.cvv.isdigit() or len(data.cvv) < 3 or len(data.cvv) > 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CVV must be 3-4 digits")

    # Process card payment
    adapter = get_payment_adapter(db)
    if not hasattr(adapter, 'process_manual_card_sale'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Manual card entry not supported by current payment processor"
        )

    charge_result = adapter.process_manual_card_sale(
        card_number=card_number,
        exp_date=data.exp_date,
        cvv=data.cvv,
        amount=price,
        member_id=None,
        description=f"Guest {'purchase' if item_description else 'visit'}: {data.name} - {plan.name}",
        save_card=False,
        customer_name=data.name,
    )

    if not charge_result.success:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=charge_result.message or "Card payment declined"
        )

    card_last4 = card_number[-4:]
    if item_description:
        return _guest_item_sale(
            db, plan, data.name, data.phone, item_description, price,
            [(PaymentMethod.card, price, charge_result.reference_id, f"Guest: {data.name} (****{card_last4})")],
            f"Thank you, {data.name}!",
        )

    # Create guest visit record
    visit = GuestVisit(
        name=data.name,
        phone=data.phone,
        payment_method="card",
        amount_paid=plan.price,
        plan_id=plan.id,
        plan_name=plan.name,
        plan_price=plan.price,
    )
    db.add(visit)

    # Create transaction record
    transaction = Transaction(
        member_id=None,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.card,
        amount=plan.price,
        reference_id=charge_result.reference_id,
        notes=f"Guest visit: {data.name} - {plan.name} (****{card_last4})",
    )
    db.add(transaction)

    db.commit()
    db.refresh(visit)
    logger.info("Guest card payment: name=%s, plan=%s, amount=$%s, card=****%s", data.name, plan.name, plan.price, card_last4)

    return GuestVisitResponse(visit_id=visit.id, amount_paid=plan.price, message=f"Welcome, {data.name}! Enjoy your swim.")


@router.post("/guest/pay/split", response_model=GuestVisitResponse)
@limiter.limit("10/minute")
def guest_pay_split(data: GuestSplitPaymentRequest, request: Request, db: Session = Depends(get_db)):
    """
    Process a split payment (cash + card) for a guest visit.
    """
    guest_enabled = get_setting(db, "guest_visit_enabled", "true")
    if guest_enabled != "true":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Guest visits are disabled")

    split_enabled = get_setting(db, "split_payment_enabled", "true")
    if split_enabled != "true":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Split payments are disabled")

    plan = db.query(Plan).filter(Plan.id == data.plan_id, Plan.is_active.is_(True)).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    price, item_description = _guest_pricing(plan, data)

    # Validate cash amount
    if data.cash_amount <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cash amount must be greater than zero")
    if data.cash_amount >= price:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cash amount must be less than plan price for split payment")

    card_amount = price - data.cash_amount

    # Validate card number format
    card_number = data.card_number.replace(" ", "").replace("-", "")
    if not card_number.isdigit() or len(card_number) < 13 or len(card_number) > 19:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid card number format")

    # Validate expiration format (MMYY) and check if card is expired
    if not data.exp_date.isdigit() or len(data.exp_date) != 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Expiration must be in MMYY format")

    exp_month = int(data.exp_date[:2])
    exp_year = int(data.exp_date[2:])
    if exp_month < 1 or exp_month > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid expiration month")

    exp_year_full = 2000 + exp_year
    now = datetime.now()
    if exp_year_full < now.year or (exp_year_full == now.year and exp_month < now.month):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Card has expired")

    # Validate CVV format
    if not data.cvv.isdigit() or len(data.cvv) < 3 or len(data.cvv) > 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CVV must be 3-4 digits")

    # Process card portion of payment
    adapter = get_payment_adapter(db)
    if not hasattr(adapter, 'process_manual_card_sale'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Manual card entry not supported by current payment processor"
        )

    charge_result = adapter.process_manual_card_sale(
        card_number=card_number,
        exp_date=data.exp_date,
        cvv=data.cvv,
        amount=card_amount,
        member_id=None,
        description=f"Guest split visit: {data.name} - {plan.name} (card portion)",
        save_card=False,
        customer_name=data.name,
    )

    if not charge_result.success:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=charge_result.message or "Card payment declined"
        )

    card_last4 = card_number[-4:]
    if item_description:
        currency = get_setting(db, "currency_symbol", "$")
        cash_msg = get_setting(db, "cash_success_message", "Place {amount} in the cash box.")
        cash_msg = cash_msg.replace("{amount}", f"{currency}{data.cash_amount:.2f}")
        return _guest_item_sale(
            db, plan, data.name, data.phone, item_description, price,
            [
                (PaymentMethod.cash, data.cash_amount, None, f"Guest split (cash): {data.name}"),
                (PaymentMethod.card, card_amount, charge_result.reference_id, f"Guest split (card): {data.name} (****{card_last4})"),
            ],
            f"Thank you, {data.name}! {cash_msg}",
        )

    # Create guest visit record
    visit = GuestVisit(
        name=data.name,
        phone=data.phone,
        payment_method="split",
        amount_paid=plan.price,
        plan_id=plan.id,
        plan_name=plan.name,
        plan_price=plan.price,
    )
    db.add(visit)

    # Create cash transaction record
    cash_tx = Transaction(
        member_id=None,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.cash,
        amount=data.cash_amount,
        notes=f"Guest split visit (cash): {data.name} - {plan.name}",
    )
    db.add(cash_tx)

    # Create card transaction record
    card_tx = Transaction(
        member_id=None,
        transaction_type=TransactionType.payment,
        payment_method=PaymentMethod.card,
        amount=card_amount,
        reference_id=charge_result.reference_id,
        notes=f"Guest split visit (card): {data.name} - {plan.name} (****{card_last4})",
    )
    db.add(card_tx)

    db.commit()
    db.refresh(visit)

    currency = get_setting(db, "currency_symbol", "$")
    cash_msg = get_setting(db, "cash_success_message", "Place {amount} in the cash box.")
    cash_msg = cash_msg.replace("{amount}", f"{currency}{data.cash_amount:.2f}")

    logger.info(
        "Guest split payment: name=%s, plan=%s, cash=$%s, card=$%s",
        data.name, plan.name, data.cash_amount, card_amount
    )

    return GuestVisitResponse(
        visit_id=visit.id,
        amount_paid=plan.price,
        message=f"Welcome, {data.name}! {cash_msg}"
    )


def _build_member_status(db: Session, member: Member) -> MemberStatus:
    today = _get_local_today(db)
    active_info = None
    is_frozen = False
    frozen_until = None

    memberships = (
        db.query(Membership)
        .filter(Membership.member_id == member.id, Membership.is_active.is_(True))
        .all()
    )

    for m in memberships:
        freeze = (
            db.query(MembershipFreeze)
            .filter(
                MembershipFreeze.membership_id == m.id,
                MembershipFreeze.freeze_end.isnot(None),
                MembershipFreeze.freeze_end >= today,
                MembershipFreeze.freeze_start <= today,
            )
            .first()
        )
        open_freeze = (
            db.query(MembershipFreeze)
            .filter(MembershipFreeze.membership_id == m.id, MembershipFreeze.freeze_end.is_(None))
            .first()
        )

        if freeze or open_freeze:
            is_frozen = True
            frozen_until = freeze.freeze_end if freeze else None
            continue

        if m.plan_type == PlanType.monthly and m.valid_from and m.valid_until:
            if m.valid_from <= today <= m.valid_until:
                active_info = ActiveMembershipInfo(
                    membership_id=m.id,
                    plan_name=m.plan.name if m.plan else "Monthly",
                    plan_type=m.plan_type,
                    valid_until=m.valid_until,
                )
                break
        elif m.plan_type in (PlanType.swim_pass, PlanType.single):
            remaining = (m.swims_total or 0) - m.swims_used
            if remaining > 0:
                active_info = ActiveMembershipInfo(
                    membership_id=m.id,
                    plan_name=m.plan.name if m.plan else ("Swim Pass" if m.plan_type == PlanType.swim_pass else "Single Swim"),
                    plan_type=m.plan_type,
                    swims_remaining=remaining,
                )
                break

    return MemberStatus(
        member_id=member.id,
        first_name=member.first_name,
        last_name=member.last_name,
        phone=member.phone,
        email=member.email,
        gender=member.gender,
        credit_balance=member.credit_balance,
        has_pin=member.pin_hash is not None,
        date_of_birth=member.date_of_birth,
        is_senior=member.is_senior,
        is_unlimited=member.is_unlimited,
        charge_to_account_enabled=member.charge_to_account_enabled,
        charge_to_account_limit=member.charge_to_account_limit,
        active_membership=active_info,
        is_frozen=is_frozen,
        frozen_until=frozen_until,
    )


# ==================== TERMINAL PAYMENT ENDPOINTS ====================

# Terminal payment expiry time (10 minutes)
TERMINAL_PAYMENT_EXPIRY_MINUTES = 10


@router.get("/terminal/info", response_model=TerminalInfoResponse)
@limiter.limit("30/minute")
def get_terminal_info(request: Request, db: Session = Depends(get_db)):
    """Check if a physical payment terminal is configured."""
    adapter = get_payment_adapter(db)

    # Check if adapter supports terminals (has has_terminal method)
    has_terminal = False
    if hasattr(adapter, "has_terminal"):
        has_terminal = adapter.has_terminal()

    return TerminalInfoResponse(
        has_terminal=has_terminal,
        terminal_name="Castles MP200" if has_terminal else None,
    )


@router.post("/terminal/pay", response_model=TerminalPaymentInitResponse)
@limiter.limit("10/minute")
def initiate_terminal_payment(
    data: TerminalPaymentRequest, request: Request, db: Session = Depends(get_db)
):
    """
    Initiate a card payment on the physical terminal.

    The terminal will prompt the customer to tap/insert their card.
    Poll /terminal/status/{request_key} for the result.
    """
    verify_member_pin(db, data.member_id, data.pin)

    plan = db.query(Plan).filter(Plan.id == data.plan_id).first()
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")

    member = db.query(Member).filter(Member.id == data.member_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    adapter = get_payment_adapter(db)
    if not hasattr(adapter, "initiate_terminal_payment"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Terminal payments not supported by current payment processor",
        )

    if not adapter.has_terminal():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No payment terminal configured",
        )

    # Calculate effective price (apply credit if requested)
    purchase = resolve_purchase(db, plan, data.member_id, data)
    base_price = purchase.amount
    credit_used = Decimal("0.00")
    effective_price = base_price

    if data.use_credit and member.credit_balance > 0:
        credit_used = min(member.credit_balance, base_price)
        effective_price = base_price - credit_used

    if effective_price <= 0:
        # Credit covers entire amount - no terminal payment needed
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account credit covers entire purchase. Use credit payment instead.",
        )

    # Initiate payment on terminal
    result = adapter.initiate_terminal_payment(
        amount=effective_price,
        member_id=str(data.member_id),
        description=purchase.processor_description(plan),
        save_card=data.save_card,
    )

    if result.error:
        logger.warning(
            "Terminal payment init failed: member=%s, plan=%s, error=%s",
            data.member_id, plan.name, result.error
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result.error,
        )

    # Store pending payment in database for multi-worker support
    # First, clean up any expired pending payments
    db.query(PendingTerminalPayment).filter(
        PendingTerminalPayment.expires_at < datetime.utcnow()
    ).delete()

    pending = PendingTerminalPayment(
        request_key=result.request_key,
        member_id=data.member_id,
        plan_id=data.plan_id,
        billing_mode=data.billing_mode.value,
        start_date=data.start_date,
        credit_used=credit_used,
        save_card=data.save_card,
        item_description=purchase.description,
        item_amount=purchase.amount if purchase.is_item else None,
        expires_at=datetime.utcnow() + timedelta(minutes=TERMINAL_PAYMENT_EXPIRY_MINUTES),
    )
    db.add(pending)
    db.commit()

    logger.info(
        "Terminal payment initiated: member=%s, plan=%s, amount=$%s, request_key=%s",
        data.member_id, plan.name, effective_price, result.request_key
    )

    return TerminalPaymentInitResponse(
        request_key=result.request_key,
        status=result.status,
        amount=effective_price,
    )


@router.get("/terminal/status/{request_key}", response_model=TerminalPaymentStatusResponse)
@limiter.limit("60/minute")
def check_terminal_payment_status(
    request_key: str, request: Request, db: Session = Depends(get_db)
):
    """
    Check the status of a terminal payment.

    Poll this endpoint until 'complete' is True.
    """
    adapter = get_payment_adapter(db)
    if not hasattr(adapter, "check_terminal_payment_status"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Terminal payments not supported",
        )

    result = adapter.check_terminal_payment_status(request_key)

    response = TerminalPaymentStatusResponse(
        request_key=request_key,
        status=result.status,
        complete=result.complete,
        approved=result.approved,
        card_last4=result.card_last4,
        card_brand=result.card_brand,
        error=result.error,
    )

    # If payment is complete and approved, finalize the transaction
    if result.complete and result.approved:
        pending = db.query(PendingTerminalPayment).filter(
            PendingTerminalPayment.request_key == request_key,
            PendingTerminalPayment.completed == False,
        ).first()

        if pending:
            try:
                # Create membership and transaction
                member = db.query(Member).filter(Member.id == pending.member_id).first()
                plan = db.query(Plan).filter(Plan.id == pending.plan_id).first()

                if member and plan:
                    # Create membership
                    purchase = resolve_purchase(
                        db, plan, pending.member_id,
                        BillingChoice(
                            billing_mode=BillingMode(pending.billing_mode or BillingMode.full.value),
                            description=pending.item_description,
                            amount=pending.item_amount,
                        ),
                        start_date=max(pending.start_date, _get_local_today(db)) if pending.start_date else None,
                    )
                    purchase_price = purchase.amount
                    membership = purchase.fulfill(db, pending.member_id, pending.plan_id)

                    # Create card payment transaction first
                    effective_price = purchase_price - pending.credit_used
                    tx = Transaction(
                        member_id=pending.member_id,
                        transaction_type=TransactionType.payment,
                        payment_method=PaymentMethod.card,
                        amount=effective_price,
                        plan_id=pending.plan_id,
                        membership_id=_mid(membership),
                        reference_id=result.transaction_key,
                        notes=purchase.note(f"Terminal payment - {result.card_brand or 'Card'} ****{result.card_last4 or '????'}"),
                    )
                    db.add(tx)
                    db.flush()  # Get ID for linking

                    # Apply credit if used (linked to card tx)
                    if pending.credit_used > 0:
                        member.credit_balance -= pending.credit_used
                        credit_tx = Transaction(
                            member_id=pending.member_id,
                            transaction_type=TransactionType.credit_use,
                            payment_method=PaymentMethod.credit,
                            amount=pending.credit_used,
                            notes="Applied to terminal payment",
                            related_transaction_id=tx.id,
                        )
                        db.add(credit_tx)

                    # Mark pending payment as completed and delete it
                    db.delete(pending)
                    db.commit()

                    response.transaction_id = tx.id
                    response.membership_id = _mid(membership)

                    logger.info(
                        "Terminal payment completed: member=%s, plan=%s, tx=%s",
                        pending.member_id, plan.name, tx.id
                    )

            except Exception as exc:
                logger.exception("Failed to finalize terminal payment: request_key=%s", request_key)
                response.error = f"Payment approved but failed to create membership: {exc}"

    return response


@router.delete("/terminal/cancel/{request_key}")
@limiter.limit("10/minute")
def cancel_terminal_payment(
    request_key: str, request: Request, db: Session = Depends(get_db)
):
    """Cancel a pending terminal payment."""
    adapter = get_payment_adapter(db)
    if not hasattr(adapter, "cancel_terminal_payment"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Terminal payments not supported",
        )

    success = adapter.cancel_terminal_payment(request_key)

    # Clean up pending payment from database
    db.query(PendingTerminalPayment).filter(
        PendingTerminalPayment.request_key == request_key
    ).delete()
    db.commit()

    if success:
        logger.info("Terminal payment cancelled: request_key=%s", request_key)
        return {"status": "cancelled"}
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to cancel payment",
        )


# ==================== MEMBER ACCOUNT HISTORY ("My History") ====================

@router.post("/account-history")
@limiter.limit("15/minute")
def account_history(data: AccountHistoryRequest, request: Request, db: Session = Depends(get_db)):
    """Plans, upcoming auto-charges, visits and payments for one member. PIN required.

    POST (not GET) so the PIN travels in the body and never lands in access/perf logs.
    """
    from app.services.account_history_service import build_account_history

    verify_member_pin(db, data.member_id, data.pin)
    result = build_account_history(db, data.member_id)
    logger.info(
        "[KIOSK HISTORY] member=%s plans=%d upcoming_charges=%d visits=%d payments=%d",
        data.member_id, len(result["plans"]), len(result["upcoming_charges"]),
        len(result["visits"]), len(result["payments"]),
    )
    return result
