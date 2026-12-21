# =====================================================
# IMPORTS
# =====================================================

import csv
import secrets
import traceback
import uuid
from calendar import monthrange
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from io import BytesIO
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Sum, Value, When
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from .forms import (
    ClientSignupForm,
    AdminSignupForm,
    LoanRequestForm,
)
from .models import (
    SavingsCard,
    Transaction,
    LoanRequest,
    WithdrawalRequest,
    News,
    MonthlyReport,
    Notification,
    Expense,
)
from .receipt_check import analyze_receipt, ReceiptError
from .receipt_reader import read_text, find_reference, reader_flags

User = get_user_model()


# =====================================================
# SETTINGS FOR THIS FILE
# =====================================================

WHATSAPP_NUMBER = "2347076479800"

WHATSAPP_TOPICS = {
    "support": "Hello RescueJah, I need help with my account.",
    "advisor": "Hello RescueJah, I would like to speak with a financial advisor.",
    "review": "Hello RescueJah, I would like to share a review about your service.",
}

# Minimum amount, commission and allowed duration for each savings plan.
PLAN_RULES = {
    "daily": {"rate": Decimal("0.0322"), "min": Decimal("500"), "unit": "days", "max": 31},
    "weekly": {"rate": Decimal("0.04"), "min": Decimal("5000"), "unit": "weeks", "max": 5},
    "monthly": {"rate": Decimal("0.05"), "min": Decimal("10000"), "unit": "months", "max": 12},
}

COMMISSION_RATES = {plan: rule["rate"] for plan, rule in PLAN_RULES.items()}

MAX_RECEIPT_BYTES = 5 * 1024 * 1024
HISTORY_LIMIT = 60          # newest records shown per list on the client dashboard
QUEUE_LIMIT = 150           # newest records shown per queue on owner / admin dashboards
CLIENT_RECORD_LIMIT = 50    # records shown per client inside the admin dashboard
LEDGER_LIMIT = 300          # statement rows shown on the owner Finance tab

# Fee charged (as a % of the saving) when a client unlocks a saving early.
# Change it by adding UNLOCK_FEE_PERCENT = 5 to settings.py, or leave it at 5.
UNLOCK_FEE_PERCENT = Decimal(str(getattr(settings, "UNLOCK_FEE_PERCENT", 5)))

# Longest lock a client can choose, in months.
MAX_LOCK_MONTHS = 12

# The account clients pay into. A real receipt should show this number.
COMPANY_ACCOUNT = "1030444628"

# Old password-reset-code notifications are hidden from every notification list.
HIDDEN_NOTE_WORD = "password reset"


# =====================================================
# SHARED HELPERS
# =====================================================

def is_owner(user):
    return user.is_authenticated and user.is_superuser


def is_admin_or_owner(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def today_date():
    """Today's date. Works whether USE_TZ is on or off in settings."""
    if settings.USE_TZ:
        return timezone.localdate()

    return timezone.now().date()


def local_date(value):
    """Date of a stored datetime. Works whether USE_TZ is on or off in settings."""
    if settings.USE_TZ and timezone.is_aware(value):
        return timezone.localtime(value).date()

    return value.date()


def total_of(queryset, field="amount"):
    """Sum of a field, or 0.00 when there are no rows."""
    return queryset.aggregate(total=Sum(field))["total"] or Decimal("0.00")


def plan_of(tx):
    """daily / weekly / monthly for a savings transaction."""
    plan = (tx.plan_type or "").lower()

    if not plan and tx.card:
        plan = (tx.card.frequency or "").lower()

    return plan


def commission_for(plan, amount):
    rate = COMMISSION_RATES.get((plan or "").lower())

    if not rate:
        return Decimal("0.00")

    return (amount * rate).quantize(Decimal("0.01"))


def duration_text(tx, empty="-"):
    """'3 Days', '1 Week', '6 Months' for a savings transaction."""
    plan = plan_of(tx)

    if plan == "daily":
        count, word = tx.days or 1, "Day"
    elif plan == "weekly":
        count, word = tx.weeks or 1, "Week"
    elif plan == "monthly":
        count, word = tx.months or 1, "Month"
    else:
        return empty

    return f"{count} {word}{'s' if count != 1 else ''}"


# ---------- savings lock ----------

def add_months(start, months):
    """
    The same day of the month, `months` later.
    Month ends are handled safely (Jan 31 + 1 month = Feb 28).
    """
    index = start.month - 1 + months

    year = start.year + index // 12
    month = index % 12 + 1
    day = min(start.day, monthrange(year, month)[1])

    return start.replace(year=year, month=month, day=day)


def unlock_date_for(tx, start):
    """
    The date a savings payment unlocks, counted from the day it is approved.

    New savings: only locked when the client chose a lock, and the lock is
    counted in months (lock_months).
    Older savings (made before month locks) still use their days / weeks / months.
    """
    if tx.lock_months:
        return add_months(start, tx.lock_months)

    # no lock chosen and no older duration: this saving is not locked
    if not (tx.days or tx.weeks or tx.months):
        return None

    plan = plan_of(tx)

    if plan == "daily":
        return start + timedelta(days=tx.days or 1)

    if plan == "weekly":
        return start + timedelta(weeks=tx.weeks or 1)

    if plan == "monthly":
        return add_months(start, tx.months or 1)

    return None


def savings_position(user, plan, today):
    """
    One plan's savings balance split into locked money and money that can
    be withdrawn today.

    A saving is locked while its unlock_date is still in the future.
    Savings with no unlock_date are not locked.
    Unlock fees paid by the client are taken off the balance like a withdrawal.
    """
    approved = Transaction.objects.filter(
        user=user,
        txn_type="saving",
        plan_type=plan,
        status="approved",
    )

    saved = total_of(approved)

    withdrawn = total_of(
        Transaction.objects.filter(
            user=user,
            txn_type__in=["withdraw", "unlock_fee"],
            plan_type=plan,
            status="approved",
        )
    )

    balance = max(saved - withdrawn, Decimal("0.00"))

    still_locked = approved.filter(unlock_date__gt=today)

    locked = min(total_of(still_locked), balance)

    next_unlock = (
        still_locked
        .order_by("unlock_date")
        .values_list("unlock_date", flat=True)
        .first()
    )

    return {
        "balance": balance,
        "locked": locked,
        "available": balance - locked,
        "next_unlock": next_unlock,
    }


def to_amount(value):
    """Money from form text (2 decimals), or None when it is not a valid number."""
    try:
        amount = Decimal(str(value).strip())

        if not amount.is_finite():
            return None

        return amount.quantize(Decimal("0.01"))

    except (InvalidOperation, TypeError, ValueError):
        return None


def to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def adjust_wallet(user_id, delta):
    """
    Adds (or subtracts) money from a client's wallet safely.
    The row is locked so two requests cannot overwrite each other.
    """
    with transaction.atomic():
        person = User.objects.select_for_update().get(pk=user_id)
        person.wallet_balance = (person.wallet_balance or Decimal("0.00")) + delta
        person.save(update_fields=["wallet_balance"])

    return person


def notify_staff(title, message):
    """One notification for each active admin / owner."""
    staff = User.objects.filter(is_staff=True, is_active=True)

    Notification.objects.bulk_create([
        Notification(user=person, title=title, message=message)
        for person in staff
    ])


def visible_notifications(user):
    """A person's own notifications, without old password-reset-code notices."""
    return (
        Notification.objects
        .filter(user=user)
        .exclude(title__icontains=HIDDEN_NOTE_WORD)
        .order_by("-created_at")
    )


def safe_back(request, default):
    """Go back to the page the person came from, only if it is on this site."""
    target = request.META.get("HTTP_REFERER", "")

    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}
    ):
        return redirect(target)

    return redirect(default)


def back_to_dashboard(request):
    """Owner goes back to the owner dashboard, admin to the admin dashboard."""

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


def post_only(view):
    """
    Actions that change money or records must be sent as a POST form
    (protected by the CSRF token). A plain link or an opened URL does nothing.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):

        if request.method != "POST":
            messages.info(request, "Please use the buttons on the dashboard to do that.")
            return back_to_dashboard(request)

        return view(request, *args, **kwargs)

    return wrapper


def can_manage(actor, target):
    """Owner can manage anyone except owners / themselves. Admins can manage clients only."""

    if target.pk == actor.pk or target.is_superuser:
        return False

    if actor.is_superuser:
        return True

    return target.role == "client" and not target.is_staff


def action_first(queryset, urgent_statuses, flagged_first=False):
    """
    Rows that need action come first (newest first inside each group),
    then everything else. Used for the owner / admin queues.
    """
    order = [
        Case(
            When(status__in=urgent_statuses, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ]

    if flagged_first:
        order.append("-receipt_flagged")

    order.append("-created_at")

    return queryset.order_by(*order)


def refund_withdrawal(withdrawal):
    """
    A withdrawal takes the money from the client's wallet the moment it is
    requested. If it is rejected before being paid, the money goes back and the
    matching withdrawal record is voided so the savings balance is correct again.

    Call this inside transaction.atomic() with the withdrawal row locked.
    Returns True when money was returned. Never refunds a paid withdrawal.
    """
    if withdrawal.status not in ("pending", "approved"):
        return False

    adjust_wallet(withdrawal.user_id, withdrawal.amount)

    record = (
        Transaction.objects
        .filter(
            user_id=withdrawal.user_id,
            txn_type="withdraw",
            amount=withdrawal.amount,
            plan_type=withdrawal.withdrawal_type,
            status="approved",
            reference__startswith="WD-",
        )
        .order_by("-created_at")
        .first()
    )

    if record:
        record.status = "rejected"
        record.save(update_fields=["status"])

    return True


def attach_activity(user, savings_list, withdrawal_list, loan_list, today):
    """
    Works out a client's latest activity and pending items.
    Lists must be newest first. Returns True when the client was active today.
    """
    latest_time = None
    latest_type = ""
    latest_status = ""
    pending = 0
    notes = []

    groups = (
        ("Savings", savings_list, "💰 Savings awaiting approval"),
        ("Withdrawal", withdrawal_list, "💸 Withdrawal awaiting approval"),
        ("Loan", loan_list, "🏦 Loan awaiting approval"),
    )

    for label, items, note in groups:

        if not items:
            continue

        newest = items[0]

        if latest_time is None or newest.created_at > latest_time:
            latest_time = newest.created_at
            latest_type = label
            latest_status = newest.status

        waiting = sum(1 for item in items if (item.status or "").lower() == "pending")

        if waiting:
            pending += waiting
            notes.append(note)

    user.latest_activity = latest_type
    user.latest_activity_time = latest_time
    user.latest_activity_status = latest_status
    user.pending_actions = pending
    user.activity_notifications = notes
    user.active_today = (
        latest_time is not None
        and local_date(latest_time) == today
    )

    return user.active_today


def attach_client_records(clients, today):
    """
    Loads every client's records in three queries (instead of three per client),
    attaches them and works out activity. Returns how many clients were active today.
    """
    savings_by = defaultdict(list)
    withdrawals_by = defaultdict(list)
    loans_by = defaultdict(list)

    for tx in (
        Transaction.objects
        .filter(txn_type="saving", user__role="client")
        .select_related("card")
        .order_by("-created_at")
    ):
        tx.duration_display = duration_text(tx)
        savings_by[tx.user_id].append(tx)

    for w in (
        WithdrawalRequest.objects
        .filter(user__role="client")
        .select_related("user")
        .order_by("-created_at")
    ):
        withdrawals_by[w.user_id].append(w)

    for loan in LoanRequest.objects.filter(user__role="client").order_by("-created_at"):
        loans_by[loan.user_id].append(loan)

    active_today = 0

    for client in clients:

        s = savings_by.get(client.id, [])
        w = withdrawals_by.get(client.id, [])
        l = loans_by.get(client.id, [])

        if attach_activity(client, s, w, l, today):
            active_today += 1

        client.savings_records = s[:CLIENT_RECORD_LIMIT]
        client.withdrawal_records = w[:CLIENT_RECORD_LIMIT]
        client.loan_records = l[:CLIENT_RECORD_LIMIT]

    clients.sort(
        key=lambda c: (
            -c.pending_actions,
            not c.active_today,
            -(c.latest_activity_time.timestamp() if c.latest_activity_time else 0),
        )
    )

    return active_today


def financial_totals():
    """Platform totals used by the owner and admin dashboards."""

    approved_savings = Transaction.objects.filter(txn_type="saving", status="approved")

    total_savings = total_of(approved_savings)
    total_commission = total_of(approved_savings, "commission")

    total_withdrawals = total_of(
        WithdrawalRequest.objects.filter(status__in=["approved", "paid"])
    )

    # money only reaches a client's wallet when a loan is disbursed
    total_loans = total_of(LoanRequest.objects.filter(status="disbursed"))

    return {
        "total_savings": total_savings,
        "total_commission": total_commission,
        "total_withdrawals": total_withdrawals,
        "total_loans": total_loans,
        "total_balance": (
            total_savings + total_loans - total_withdrawals - total_commission
        ),
    }


# ---------- finance statement (owner and admin) ----------

def parse_day(text, fallback):
    """A date from 'YYYY-MM-DD' text, or the fallback when it is empty / wrong."""
    try:
        return datetime.strptime((text or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return fallback


def finance_period(request):
    """The From / To dates picked on the Finance tab (default: this month so far)."""
    today = today_date()

    start = parse_day(request.GET.get("from"), today.replace(day=1))
    end = parse_day(request.GET.get("to"), today)

    if end < start:
        start, end = end, start

    return start, end


def finance_summary(start, end, with_expenses):
    """
    Money in, money out, income and profit for a period.

    Money in   = approved savings payments.
    Money out  = withdrawals paid + loans disbursed (+ expenses, owner only).
    Income     = commission on approved savings + unlock fees kept.
    Net profit = income - expenses (a negative number is a loss).
    """
    span = (start, end)

    savings = Transaction.objects.filter(
        txn_type="saving", status="approved", created_at__date__range=span
    )

    savings_in = total_of(savings)
    commission = total_of(savings, "commission")

    unlock_fees = total_of(
        Transaction.objects.filter(
            txn_type="unlock_fee", status="approved", created_at__date__range=span
        )
    )

    withdrawals_out = total_of(
        WithdrawalRequest.objects.filter(status="paid", created_at__date__range=span)
    )

    loans_out = total_of(
        LoanRequest.objects.filter(status="disbursed", created_at__date__range=span)
    )

    expenses = Decimal("0.00")

    if with_expenses:
        expenses = total_of(Expense.objects.filter(created_at__date__range=span))

    money_in = savings_in
    money_out = withdrawals_out + loans_out + expenses
    income = commission + unlock_fees

    return {
        "savings_in": savings_in,
        "withdrawals_out": withdrawals_out,
        "loans_out": loans_out,
        "expenses": expenses,
        "money_in": money_in,
        "money_out": money_out,
        "net_cash": money_in - money_out,
        "commission": commission,
        "unlock_fees": unlock_fees,
        "income": income,
        "net_profit": income - expenses,
    }


def finance_ledger(start, end, with_expenses):
    """Every money movement in the period as statement rows, newest first."""
    span = (start, end)
    rows = []

    for tx in (
        Transaction.objects
        .filter(txn_type="saving", status="approved", created_at__date__range=span)
        .select_related("user", "card")
    ):
        rows.append({
            "date": local_date(tx.created_at),
            "kind": "Savings",
            "description": f"{tx.user.username} · {(plan_of(tx) or 'saving').title()} savings",
            "money_in": tx.amount,
            "money_out": None,
        })

    for w in WithdrawalRequest.objects.filter(
        status="paid", created_at__date__range=span
    ).select_related("user"):
        rows.append({
            "date": local_date(w.created_at),
            "kind": "Withdrawal",
            "description": f"{w.user.username} · {w.bank_name or '-'}",
            "money_in": None,
            "money_out": w.amount,
        })

    for loan in LoanRequest.objects.filter(
        status="disbursed", created_at__date__range=span
    ).select_related("user"):
        rows.append({
            "date": local_date(loan.created_at),
            "kind": "Loan",
            "description": f"{loan.user.username} · loan paid out",
            "money_in": None,
            "money_out": loan.amount,
        })

    for fee in Transaction.objects.filter(
        txn_type="unlock_fee", status="approved", created_at__date__range=span
    ).select_related("user"):
        rows.append({
            "date": local_date(fee.created_at),
            "kind": "Unlock fee",
            "description": f"{fee.user.username} · fee kept as income: ₦{fee.amount:,.2f}",
            "money_in": None,
            "money_out": None,
        })

    if with_expenses:
        for e in Expense.objects.filter(created_at__date__range=span):
            rows.append({
                "date": local_date(e.created_at),
                "kind": "Expense",
                "description": f"{e.category + ' · ' if e.category else ''}{e.description}",
                "money_in": None,
                "money_out": e.amount,
            })

    rows.sort(key=lambda r: r["date"], reverse=True)

    return rows


def queue_data():
    """The three approval queues plus the counts shown on the sidebar badges."""

    savings = Transaction.objects.filter(txn_type="saving").select_related("user", "card")
    withdrawals = WithdrawalRequest.objects.select_related("user")
    loans = LoanRequest.objects.select_related("user")

    savings_queue = list(action_first(savings, ["pending"], flagged_first=True)[:QUEUE_LIMIT])

    for tx in savings_queue:
        tx.duration_display = duration_text(tx)

    return {
        "savings_queue": savings_queue,
        "withdrawal_queue": list(action_first(withdrawals, ["pending", "approved"])[:QUEUE_LIMIT]),
        "loan_queue": list(action_first(loans, ["pending", "approved"])[:QUEUE_LIMIT]),

        "pending_savings_count": savings.filter(status="pending").count(),
        "flagged_savings_count": savings.filter(status="pending", receipt_flagged=True).count(),
        "pending_withdrawals_count": withdrawals.filter(status="pending").count(),
        "approved_withdrawals_count": withdrawals.filter(status="approved").count(),
        "pending_loans_count": loans.filter(status="pending").count(),
        "approved_loans_count": loans.filter(status="approved").count(),
    }


# ---------- savings approval (shared by admin and owner) ----------

def approve_saving_payment(tx_id, approver, title):
    """
    Approves a pending savings payment: sets commission, credits the wallet,
    starts the savings lock (if the client chose one) and notifies the client.
    The row is locked so it can only be credited once.
    Returns (True, text) or (False, text).
    """
    with transaction.atomic():

        tx = (
            Transaction.objects
            .select_for_update(of=("self",))
            .filter(pk=tx_id, txn_type="saving")
            .first()
        )

        if tx is None:
            return False, "Savings payment not found."

        if tx.status != "pending":
            return False, f"This payment is already {tx.status}."

        commission = commission_for(plan_of(tx), tx.amount)
        net_amount = tx.amount - commission

        # the lock starts today, the day the admin approves
        unlock_on = unlock_date_for(tx, today_date())

        tx.commission = commission
        tx.status = "approved"
        tx.is_verified = True
        tx.approved_by = approver
        tx.approved_at = timezone.now()
        tx.unlock_date = unlock_on
        tx.save()

        adjust_wallet(tx.user_id, net_amount)

        lock_note = ""

        if unlock_on:
            lock_note = (
                f"\n\n🔒 Locked until: {unlock_on:%b %d, %Y}\n"
                f"You can withdraw this saving from that date."
            )

        Notification.objects.create(
            user_id=tx.user_id,
            title=title,
            message=(
                f"Your savings payment of ₦{tx.amount:,.2f} has been approved.\n\n"
                f"Commission Deducted: ₦{commission:,.2f}\n"
                f"Wallet Credited: ₦{net_amount:,.2f}"
                f"{lock_note}"
            ),
        )

    return True, "Savings approved successfully."


def reject_saving_payment(tx_id, title, text):
    with transaction.atomic():

        tx = (
            Transaction.objects
            .select_for_update(of=("self",))
            .filter(pk=tx_id, txn_type="saving")
            .first()
        )

        if tx is None:
            return False, "Savings payment not found."

        if tx.status != "pending":
            return False, f"Only a pending payment can be rejected. This one is {tx.status}."

        tx.status = "rejected"
        tx.save()

        Notification.objects.create(user_id=tx.user_id, title=title, message=text)

    return True, "Savings rejected."


def delete_rejected_saving(tx_id):
    tx = Transaction.objects.filter(pk=tx_id, txn_type="saving").first()

    if tx is None:
        return False, "Savings record not found."

    if tx.status != "rejected":
        return False, "Only a rejected savings record can be deleted."

    name, amount = tx.user.username, tx.amount
    tx.delete()

    return True, f"Savings record of ₦{amount:,.2f} for {name} was deleted."


# ---------- receipt reading ----------

def read_receipt(upload, amount=None, exclude_id=None):
    """
    Reads a receipt and returns (check, reference).

    The client no longer types the Session ID / Transaction No. The words on
    the receipt image are read (receipt_reader.py) and the bank reference found
    there goes through the usual checks (reused reference, made-up reference,
    impossible session-ID date).

    The receipt is also flagged for staff when the reader finds no reference,
    the amount does not match, or the Rescue Jah account number is missing.
    With no OCR_SPACE_API_KEY set the reader is off and nothing extra is flagged.
    """
    text = read_text(upload)

    reference = find_reference(text or "")

    if exclude_id is None:
        check = analyze_receipt(upload, reference)
    else:
        check = analyze_receipt(upload, reference, exclude_id=exclude_id)

    check["soft"].extend(reader_flags(text, amount, reference, COMPANY_ACCOUNT))

    return check, (reference or None)


# =====================================================
# 👑 ONE-TIME OWNER SETUP
# =====================================================

def owner_setup(request, setup_key):
    """
    One-time owner account creation.

    The setup key comes from Render Environment Variables.
    This page becomes unusable once a superuser exists.
    """

    configured_key = getattr(settings, "OWNER_SETUP_KEY", "")

    if not configured_key or not secrets.compare_digest(str(setup_key), str(configured_key)):
        return render(
            request,
            "savings/owner_setup_error.html",
            {"message": "Invalid or expired setup link."},
            status=403,
        )

    if User.objects.filter(is_superuser=True).exists():
        return render(
            request,
            "savings/owner_setup_error.html",
            {"message": "Owner account has already been created."},
            status=403,
        )

    if request.method == "POST":

        username = request.POST.get("username", "").strip()
        email = request.POST.get("email", "").strip()
        phone_number = request.POST.get("phone_number", "").strip()
        password = request.POST.get("password", "")
        password_confirm = request.POST.get("password_confirm", "")

        error = None

        if not username:
            error = "Username is required."
        elif not password:
            error = "Password is required."
        elif password != password_confirm:
            error = "Passwords do not match."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        elif User.objects.filter(username=username).exists():
            error = "That username already exists."

        if error:
            messages.error(request, error)
            return render(request, "savings/owner_setup.html")

        try:
            with transaction.atomic():

                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                )

                user.role = "owner"
                user.is_superuser = True
                user.is_staff = True
                user.is_active = True

                if phone_number:
                    user.phone_number = phone_number

                user.save()

            messages.success(request, "Owner account created successfully.")

            return redirect("login")

        except Exception as e:
            messages.error(request, f"Could not create owner account: {e}")

    return render(request, "savings/owner_setup.html")


# =====================================================
# 🌍 PUBLIC PAGES
# =====================================================

def home(request):

    cards = SavingsCard.objects.filter(active=True)

    return render(request, "savings/home.html", {"cards": cards})


def about(request):
    return render(request, "savings/about.html")


def news(request):
    return render(request, "savings/news.html", {"news_list": News.objects.all()})


def news_detail(request, pk):

    article = get_object_or_404(News, pk=pk)

    return render(request, "savings/news_detail.html", {"article": article})


def contact_whatsapp(request):
    """
    Opens WhatsApp with a ready message.
    Use  ?topic=advisor  or  ?topic=review  (anything else opens general support).
    """

    topic = request.GET.get("topic", "support")

    text = WHATSAPP_TOPICS.get(topic, WHATSAPP_TOPICS["support"])

    if request.user.is_authenticated:
        text += f" My username is {request.user.username}."

    return redirect(f"https://wa.me/{WHATSAPP_NUMBER}?text={quote(text)}")


# =====================================================
# 🔐 AUTHENTICATION SYSTEM
# =====================================================

def client_signup(request):

    if request.method == "POST":

        form = ClientSignupForm(request.POST)

        if form.is_valid():

            user = form.save(commit=False)
            user.role = "client"
            user.is_active = True
            user.is_staff = False
            user.save()

            messages.success(request, "Signup successful. Please login.")

            return redirect("login")

    else:
        form = ClientSignupForm()

    return render(request, "savings/signup.html", {"form": form})


def admin_signup(request):

    form = AdminSignupForm(request.POST or None)

    if request.method == "POST" and form.is_valid():

        admin = form.save(commit=False)

        # SECURITY: WAIT FOR OWNER APPROVAL
        admin.role = "admin"
        admin.is_staff = False
        admin.is_superuser = False
        admin.is_active = False
        admin.is_verified = False
        admin.save()

        notify_staff(
            "🛡️ New admin request",
            f"{admin.username} asked to become an admin and is waiting for approval.",
        )

        messages.success(
            request,
            "Admin registration submitted. Wait for owner verification before login.",
        )

        return redirect("admin_pending")

    return render(request, "savings/admin_signup.html", {"form": form})


def admin_pending(request):
    return render(request, "savings/admin_pending.html")


def login_view(request):

    if request.user.is_authenticated:

        if request.user.is_superuser:
            return redirect("owner_dashboard")

        if request.user.role == "admin":
            return redirect("admin_dashboard")

        if request.user.role == "client":
            return redirect("dashboard")

        return redirect("home")

    form = AuthenticationForm(request, data=request.POST or None)

    if request.method == "POST":

        # Brute-force protection: 5 wrong passwords locks that username for 15 minutes
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")
        key = "loginfail:" + request.POST.get("username", "").strip().lower() + ":" + ip

        if cache.get(key, 0) >= 5:
            messages.error(
                request,
                "Too many failed attempts. Please try again in 15 minutes.",
            )
            return render(request, "savings/login.html", {"form": form})

        valid = form.is_valid()

        if valid:
            cache.delete(key)
        else:
            cache.set(key, cache.get(key, 0) + 1, 900)

        if valid:

            user = form.get_user()

            # OWNER
            if user.is_superuser:

                if user.role != "owner":
                    user.role = "owner"
                    user.save(update_fields=["role"])

                login(request, user)
                messages.success(request, "Welcome Owner.")

                return redirect("owner_dashboard")

            # ADMIN
            if user.role == "admin":

                if not user.is_active:
                    messages.warning(request, "Your admin account is currently inactive.")
                    return redirect("login")

                if not user.is_staff:
                    messages.warning(
                        request,
                        "Your admin account does not have admin access.",
                    )
                    return redirect("login")

                login(request, user)
                messages.success(request, "Welcome Admin.")

                return redirect("admin_dashboard")

            # CLIENT
            if user.role == "client":

                if not user.is_active:
                    messages.error(request, "Your account is currently inactive.")
                    return redirect("login")

                login(request, user)

                response = redirect("dashboard")

                # remembered so the Forgot Password page can fill in the username
                response.set_cookie(
                    "rj_last_user",
                    user.username,
                    max_age=60 * 60 * 24 * 180,
                    secure=True,
                    httponly=True,
                    samesite="Lax",
                )

                return response

            messages.error(request, "Your account does not have a valid role.")

            return redirect("login")

    return render(request, "savings/login.html", {"form": form})


@login_required
def logout_view(request):

    logout(request)

    return redirect("login")


# =====================================================
# 🔔 CLIENT REMINDERS
# =====================================================

# plan, days in one unit, duration field, how long after the end we keep reminding
REMINDER_PLANS = (
    ("daily", 1, "days", 14),
    ("weekly", 7, "weeks", 21),
    ("monthly", 30, "months", 45),
)


def build_reminders(user, today):
    """
    Useful reminders for a client:
      - a payment waiting for approval (or one that needs a real receipt)
      - a savings plan whose paid period has ended, so it is time to save again
    Each reminder has a key so the client can mark it as read.
    """
    items = []
    pending_plans = set()

    pending = (
        Transaction.objects
        .filter(user=user, txn_type="saving", status="pending")
        .select_related("card")
        .order_by("-created_at")[:10]
    )

    for tx in pending:

        plan = plan_of(tx) or "savings"
        pending_plans.add(plan)

        if tx.receipt_flagged:
            message = (
                f"Your {plan} payment of ₦{tx.amount:,.2f} needs a real receipt. "
                f"Open History to upload it."
            )
        else:
            message = (
                f"Your {plan} savings payment of ₦{tx.amount:,.2f} "
                f"is waiting for approval."
            )

        items.append({
            "key": f"pending-{tx.id}-{int(bool(tx.receipt_flagged))}",
            "message": message,
            "created_at": tx.created_at,
        })

    approved = list(
        Transaction.objects
        .filter(
            user=user,
            txn_type="saving",
            status="approved",
            created_at__date__gte=today - timedelta(days=450),
        )
        .select_related("card")
    )

    for plan, unit_days, field, window in REMINDER_PLANS:

        if plan in pending_plans:
            continue

        ends = []

        for tx in approved:

            if plan_of(tx) != plan:
                continue

            start = local_date(tx.created_at)
            count = getattr(tx, field) or 1

            ends.append(start + timedelta(days=unit_days * count - 1))

        if not ends:
            continue

        end = max(ends)
        late = (today - end).days

        if 0 < late <= window:
            items.append({
                "key": f"{plan}-due-{end.isoformat()}",
                "message": (
                    f"Your {plan} savings period ended on {end:%b %d}. "
                    f"Tap Start savings to continue."
                ),
                "created_at": None,
            })

    return items


# =====================================================
# 📊 CLIENT DASHBOARD
# =====================================================

@login_required
def dashboard(request):

    user = request.user

    # staff accounts have their own dashboards
    if user.is_superuser:
        return redirect("owner_dashboard")

    if user.is_staff:
        return redirect("admin_dashboard")

    today = today_date()

    # ---------- records ----------

    all_savings = (
        Transaction.objects
        .filter(user=user, txn_type="saving")
        .select_related("card")
        .order_by("-created_at")
    )

    withdrawal_qs = WithdrawalRequest.objects.filter(user=user).order_by("-created_at")
    loan_qs = LoanRequest.objects.filter(user=user).order_by("-created_at")

    savings_transactions = list(all_savings[:HISTORY_LIMIT])
    withdrawal_transactions = list(withdrawal_qs[:HISTORY_LIMIT])
    loan_transactions = list(loan_qs[:HISTORY_LIMIT])

    for tx in savings_transactions:

        tx.duration_display = duration_text(tx)

        # an approved saving is locked until its unlock date
        tx.is_locked = (
            tx.status == "approved"
            and tx.unlock_date is not None
            and tx.unlock_date > today
        )

        tx.days_left = (tx.unlock_date - today).days if tx.is_locked else 0

    # ---------- notifications ----------

    notification_qs = visible_notifications(user)

    unread_notifications = notification_qs.filter(is_read=False).count()

    notifications = list(notification_qs[:50])

    latest_payout = (
        Transaction.objects
        .filter(user=user, txn_type="saving", status="paid")
        .order_by("-approved_at")
        .first()
    )

    # ---------- balances ----------

    approved_savings = all_savings.filter(status="approved")

    # each plan's balance, split into locked money and money that can be withdrawn
    positions = {plan: savings_position(user, plan, today) for plan in PLAN_RULES}

    plan_balances = {plan: positions[plan]["balance"] for plan in PLAN_RULES}

    locked_total = sum((p["locked"] for p in positions.values()), Decimal("0.00"))
    available_total = sum((p["available"] for p in positions.values()), Decimal("0.00"))

    # an approved saving that is not locked can be locked, as long as that
    # plan still has this much money available
    for tx in savings_transactions:

        plan = plan_of(tx)

        tx.can_lock = (
            tx.status == "approved"
            and not tx.is_locked
            and plan in positions
            and positions[plan]["available"] >= tx.amount
        )

    total_savings = total_of(approved_savings)

    total_withdrawn = total_of(withdrawal_qs.filter(status__in=["approved", "paid"]))

    total_borrowed = total_of(loan_qs.filter(status="disbursed"))

    # the same balance the Withdraw button checks against
    wallet_balance = user.wallet_balance or Decimal("0.00")

    # ---------- reminders ----------

    read_keys = set(request.session.get("read_reminders", []))

    reminders = [r for r in build_reminders(user, today) if r["key"] not in read_keys]

    # ---------- monthly daily-savings progress ----------

    days_in_month = monthrange(today.year, today.month)[1]

    daily_this_month = approved_savings.filter(
        plan_type="daily",
        created_at__year=today.year,
        created_at__month=today.month,
    )

    saved_days = (
        (daily_this_month.aggregate(n=Sum("days"))["n"] or 0)
        + daily_this_month.filter(days__isnull=True).count()
    )

    saved_days = min(saved_days, days_in_month)

    progress = int((saved_days / days_in_month) * 100) if days_in_month else 0

    if not approved_savings.filter(plan_type="daily").exists():
        monthly_status = ""
    elif saved_days >= days_in_month:
        monthly_status = "Completed"
    elif saved_days >= today.day:
        monthly_status = "Active"
    else:
        monthly_status = "Behind"

    context = {
        "savings_transactions": savings_transactions,
        "withdrawal_transactions": withdrawal_transactions,
        "loan_transactions": loan_transactions,

        "notifications": notifications,
        "unread_notifications": unread_notifications,
        "latest_payout": latest_payout,

        "wallet_balance": wallet_balance,

        "saved_days": saved_days,
        "days_in_month": days_in_month,
        "progress": progress,
        "monthly_status": monthly_status,

        "total_savings": total_savings,
        "daily_savings": plan_balances["daily"],
        "weekly_savings": plan_balances["weekly"],
        "monthly_savings": plan_balances["monthly"],

        # savings lock
        "daily_pos": positions["daily"],
        "weekly_pos": positions["weekly"],
        "monthly_pos": positions["monthly"],
        "locked_total": locked_total,
        "available_total": available_total,
        "unlock_fee_percent": format(UNLOCK_FEE_PERCENT, "f"),
        "locked_savings": [
            {
                "plan": plan_of(t),
                "amount": t.amount,
                "until_text": f"{t.unlock_date:%b %d, %Y}",
            }
            for t in (
                Transaction.objects
                .filter(
                    user=user,
                    txn_type="saving",
                    status="approved",
                    unlock_date__gt=today,
                )
                .select_related("card")
                .order_by("unlock_date", "id")
            )
        ],

        "total_withdrawn": total_withdrawn,
        "total_borrowed": total_borrowed,

        "reminders": reminders,
        "reminder_count": len(reminders),
    }

    return render(request, "savings/dashboard_user.html", context)


# =====================================================
# 🔔 NOTIFICATIONS / REMINDERS
# =====================================================

@login_required
def mark_notifications_read(request):

    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)

    return safe_back(request, "dashboard")


@login_required
def mark_reminders_read(request):

    read = set(request.session.get("read_reminders", []))

    for reminder in build_reminders(request.user, today_date()):
        read.add(reminder["key"])

    # keep the session small
    request.session["read_reminders"] = list(read)[-200:]
    request.session.modified = True

    return safe_back(request, "dashboard")


# =====================================================
# 💰 SAVINGS SYSTEM
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def create_savings_plan(request):

    if request.method != "POST":
        return redirect("dashboard")

    name = request.POST.get("name", "").strip()
    frequency = request.POST.get("frequency", "")
    amount = to_amount(request.POST.get("amount", "0"))

    if not name or frequency not in PLAN_RULES or amount is None or amount <= 0:
        messages.error(request, "Enter a name, a valid plan type and an amount.")
        return back_to_dashboard(request)

    SavingsCard.objects.create(
        name=name,
        amount=amount,
        frequency=frequency,
        active=True,
    )

    messages.success(request, "Savings plan created successfully.")

    return back_to_dashboard(request)


@login_required
def start_saving(request, card_id):

    card = get_object_or_404(SavingsCard, id=card_id, active=True)

    if request.method == "POST":

        screenshot = request.FILES.get("screenshot")

        if not screenshot:
            messages.error(request, "Please upload payment receipt screenshot.")
            return redirect("start_saving", card_id=card.id)

        if screenshot.size > MAX_RECEIPT_BYTES:
            messages.error(request, "Receipt is too large. Maximum size is 5MB.")
            return redirect("start_saving", card_id=card.id)

        amount = to_amount(request.POST.get("amount"))

        if amount is None:
            messages.error(request, "Invalid amount entered.")
            return redirect("start_saving", card_id=card.id)

        if amount != card.amount:
            messages.error(
                request,
                f"Wrong amount. This plan requires ₦{card.amount:,.2f}",
            )
            return redirect("start_saving", card_id=card.id)

        commission = commission_for(card.frequency, amount)

        bank_reference = request.POST.get("bank_reference", "").strip()

        try:
            check = analyze_receipt(screenshot, bank_reference)
        except ReceiptError as e:
            messages.error(request, str(e))
            return redirect("start_saving", card_id=card.id)

        if check["hard"]:
            messages.error(
                request,
                " ".join(check["hard"]) + " Upload your own real receipt.",
            )
            return redirect("start_saving", card_id=card.id)

        new_txn = Transaction.objects.create(
            user=request.user,
            card=card,
            txn_type="saving",
            amount=amount,
            plan_type=card.frequency,
            commission=commission,
            screenshot=screenshot,
            bank_reference=bank_reference or None,
            receipt_hash=check["sha"],
            receipt_phash=check["phash"],
            receipt_flagged=bool(check["soft"]),
            receipt_flag_reasons="\n".join(check["soft"]),
            status="pending",
            reference=str(uuid.uuid4()),
            notes=f"Savings plan: {card.name}",
        )

        flag_note = " ⚠️ Receipt flagged." if check["soft"] else ""

        notify_staff(
            "💰 New Savings Payment",
            f"{request.user.username} submitted ₦{amount:,.2f} "
            f"{card.frequency} savings payment.{flag_note}",
        )

        messages.success(
            request,
            "Payment submitted successfully. Waiting for approval.",
        )

        return redirect(reverse("payment_process") + f"?txn={new_txn.reference}")

    return render(request, "savings/start_saving.html", {"card": card})


@login_required
def payment_process(request):
    """
    Confirmation page after a payment is submitted.
    It never changes a payment's status, so an approved payment can't be reset.
    """

    txn = Transaction.objects.filter(
        reference=request.GET.get("txn"),
        user=request.user,
        txn_type="saving",
    ).first()

    if request.method == "POST":

        messages.success(request, "Payment submitted successfully.")

        return redirect("dashboard")

    return render(request, "savings/payment_process.html", {"txn": txn})


@login_required
def request_pay(request, card_id):
    """
    Old withdrawal page. It did not check the balance or take the money out,
    so withdrawals now go only through the Withdraw form on the dashboard.
    """

    messages.info(request, "Please use the Withdraw button on your dashboard.")

    return redirect("dashboard")


@login_required
def request_loan(request):

    if request.user.is_staff:
        return back_to_dashboard(request)

    already_open = LoanRequest.objects.filter(
        user=request.user,
        status__in=["pending", "approved"],
    ).exists()

    if already_open:
        messages.warning(
            request,
            "You already have a loan request in progress. Please wait for it to be completed.",
        )
        return redirect("dashboard")

    form = LoanRequestForm(request.POST or None)

    if request.method == "POST" and form.is_valid():

        loan = form.save(commit=False)
        loan.user = request.user
        loan.status = "pending"
        loan.save()

        Transaction.objects.create(
            user=request.user,
            txn_type="loan",
            amount=loan.amount,
            status="pending",
            reference=str(uuid.uuid4()),
            notes="Loan request",
        )

        notify_staff(
            "🏦 New Loan Request",
            f"{request.user.username} requested a loan of ₦{loan.amount:,.2f}.",
        )

        messages.success(request, "Loan request submitted.")

        return redirect("dashboard")

    return render(request, "savings/request_loan.html", {"form": form})


# =====================================================
# 💰 REQUEST DEPOSIT (client savings form)
# =====================================================

@login_required
def request_deposit(request):

    if request.method != "POST":
        return redirect("dashboard")

    plan_type = request.POST.get("plan_type")
    rule = PLAN_RULES.get(plan_type)

    if rule is None:
        messages.error(request, "Please choose a savings plan.")
        return redirect("dashboard")

    screenshot = request.FILES.get("screenshot")

    # ---------- amount ----------

    amount = to_amount(request.POST.get("amount"))

    if amount is None:
        messages.error(request, "Invalid amount.")
        return redirect("dashboard")

    if amount < rule["min"]:
        messages.error(
            request,
            f"The minimum for the {plan_type} plan is ₦{rule['min']:,.0f}.",
        )
        return redirect("dashboard")

    # ---------- optional lock (months) ----------

    lock_months = None

    if request.POST.get("lock_enabled") == "yes":

        lock_months = to_int(request.POST.get("lock_months"))

        if lock_months is None or not 1 <= lock_months <= MAX_LOCK_MONTHS:
            messages.error(request, "Please choose how many months to lock this saving.")
            return redirect("dashboard")

    # ---------- confirmation ----------

    if request.POST.get("payment_confirmed") != "yes":
        messages.error(request, "Please confirm payment before submitting.")
        return redirect("dashboard")

    if request.POST.get("receipt_confirmed") != "yes":
        messages.error(request, "Please confirm that your receipt is real.")
        return redirect("dashboard")

    # ---------- receipt ----------

    if not screenshot:
        messages.error(request, "Upload your payment receipt.")
        return redirect("dashboard")

    if screenshot.size > MAX_RECEIPT_BYTES:
        messages.error(request, "Receipt is too large. Maximum size is 5MB.")
        return redirect("dashboard")

    # the Session ID / Transaction No. is read from the receipt itself
    try:
        check, bank_reference = read_receipt(screenshot, amount)
    except ReceiptError as e:
        messages.error(request, str(e))
        return redirect("dashboard")

    if check["hard"]:
        messages.error(
            request,
            " ".join(check["hard"]) + " Upload your own real receipt.",
        )
        return redirect("dashboard")

    # ---------- save ----------

    try:
        Transaction.objects.create(
            user=request.user,
            txn_type="saving",
            amount=amount,
            plan_type=plan_type,
            commission=commission_for(plan_type, amount),
            lock_months=lock_months,
            screenshot=screenshot,
            bank_reference=bank_reference,
            receipt_hash=check["sha"],
            receipt_phash=check["phash"],
            receipt_flagged=bool(check["soft"]),
            receipt_flag_reasons="\n".join(check["soft"]),
            status="pending",
            reference=str(uuid.uuid4()),
        )

    except Exception as e:

        traceback.print_exc()

        messages.error(request, f"Payment upload failed: {e}")

        return redirect("dashboard")

    # ---------- notify staff ----------

    flag_note = " ⚠️ Receipt flagged." if check["soft"] else ""

    lock_note = f" Locked for {lock_months} month(s)." if lock_months else ""

    notify_staff(
        "💰 New Savings Payment",
        f"{request.user.username} submitted ₦{amount:,.2f} "
        f"{plan_type} savings payment.{lock_note}{flag_note}",
    )

    messages.success(
        request,
        "Savings payment submitted and awaiting verification.",
    )

    return redirect("dashboard")


# =====================================================
# 🔒 LOCK / UNLOCK A SAVING (client)
# =====================================================

@login_required
def lock_saving(request, pk):
    """Locks an approved saving for 1 to 12 months, counted from today."""

    if request.method != "POST":
        return redirect("dashboard")

    if request.user.is_staff:
        return back_to_dashboard(request)

    months = to_int(request.POST.get("lock_months"))

    if months is None or not 1 <= months <= MAX_LOCK_MONTHS:
        messages.error(request, "Please choose how many months to lock.")
        return redirect("dashboard")

    today = today_date()
    error = None
    unlock_on = None

    with transaction.atomic():

        # lock the client row so two requests cannot change the same savings
        person = User.objects.select_for_update().get(pk=request.user.pk)

        tx = (
            Transaction.objects
            .select_for_update(of=("self",))
            .filter(pk=pk, user=person, txn_type="saving", status="approved")
            .first()
        )

        if tx is None:
            error = "Savings record not found."

        elif tx.unlock_date and tx.unlock_date > today:
            error = "This saving is already locked."

        else:

            position = savings_position(person, plan_of(tx), today)

            if position["available"] < tx.amount:
                error = "This money is no longer available to lock."
            else:
                unlock_on = add_months(today, months)

                tx.lock_months = months
                tx.unlock_date = unlock_on
                tx.save(update_fields=["lock_months", "unlock_date"])

    if error:
        messages.error(request, error)
        return redirect("dashboard")

    messages.success(
        request,
        f"Saving locked for {months} month{'s' if months != 1 else ''}. "
        f"It unlocks on {unlock_on:%b %d, %Y}.",
    )

    return redirect("dashboard")


@login_required
def unlock_saving(request, pk):
    """
    Unlocks a locked saving before its unlock date.
    A fee (UNLOCK_FEE_PERCENT of the saving) is taken from the client's wallet
    and kept by the company as income.
    """

    if request.method != "POST":
        return redirect("dashboard")

    if request.user.is_staff:
        return back_to_dashboard(request)

    today = today_date()
    error = None
    fee = Decimal("0.00")
    plan = ""

    with transaction.atomic():

        person = User.objects.select_for_update().get(pk=request.user.pk)

        tx = (
            Transaction.objects
            .select_for_update(of=("self",))
            .filter(pk=pk, user=person, txn_type="saving", status="approved")
            .first()
        )

        if tx is None:
            error = "Savings record not found."

        elif not (tx.unlock_date and tx.unlock_date > today):
            error = "This saving is not locked."

        else:

            plan = plan_of(tx)

            fee = (tx.amount * UNLOCK_FEE_PERCENT / Decimal("100")).quantize(Decimal("0.01"))

            position = savings_position(person, plan, today)

            wallet = person.wallet_balance or Decimal("0.00")

            if fee > wallet or fee > position["balance"]:
                error = "You do not have enough balance to pay the unlock fee."

            else:

                tx.unlock_date = today
                tx.save(update_fields=["unlock_date"])

                Transaction.objects.create(
                    user=person,
                    txn_type="unlock_fee",
                    amount=fee,
                    plan_type=plan,
                    reference=(
                        f"UF-{timezone.now().strftime('%Y%m%d%H%M%S')}"
                        f"-{person.id}-{uuid.uuid4().hex[:6]}"
                    ),
                    status="approved",
                    is_verified=True,
                    notes=f"Unlock fee for saving #{tx.pk}",
                )

                person.wallet_balance = wallet - fee
                person.save(update_fields=["wallet_balance"])

                Notification.objects.create(
                    user=person,
                    title="🔓 Savings Unlocked",
                    message=(
                        f"Your {plan} saving of ₦{tx.amount:,.2f} is now unlocked.\n\n"
                        f"Unlock fee ({format(UNLOCK_FEE_PERCENT, 'f')}%): ₦{fee:,.2f}"
                    ),
                )

    if error:
        messages.error(request, error)
        return redirect("dashboard")

    notify_staff(
        "🔓 Savings Unlocked Early",
        f"{request.user.username} unlocked a {plan} saving early. "
        f"Fee collected: ₦{fee:,.2f}.",
    )

    messages.success(
        request,
        f"Saving unlocked. A fee of ₦{fee:,.2f} was deducted.",
    )

    return redirect("dashboard")


# =====================================================
# 🧾 REPLACE A FLAGGED RECEIPT
# =====================================================

@login_required
def replace_receipt(request, pk):

    tx = get_object_or_404(
        Transaction, pk=pk, user=request.user, txn_type="saving", status="pending"
    )

    if request.method != "POST":
        return redirect("dashboard")

    f = request.FILES.get("screenshot")

    if not f:
        messages.error(request, "Please choose the receipt image to upload.")
        return redirect("dashboard")

    if f.size > MAX_RECEIPT_BYTES:
        messages.error(request, "Receipt is too large. Maximum size is 5MB.")
        return redirect("dashboard")

    if request.POST.get("receipt_confirmed") != "yes":
        messages.error(request, "Please confirm that your receipt is real.")
        return redirect("dashboard")

    try:
        check, ref = read_receipt(f, tx.amount, exclude_id=tx.pk)
    except ReceiptError as e:
        messages.error(request, str(e))
        return redirect("dashboard")

    if check["hard"]:
        messages.error(request, " ".join(check["hard"]))
        return redirect("dashboard")

    tx.screenshot = f
    tx.bank_reference = ref or tx.bank_reference
    tx.receipt_hash = check["sha"]
    tx.receipt_phash = check["phash"]
    tx.receipt_flagged = bool(check["soft"])
    tx.receipt_flag_reasons = "\n".join(check["soft"])
    tx.save()

    notify_staff(
        "🧾 Receipt replaced",
        f"{request.user.username} uploaded a new receipt for a pending "
        f"₦{tx.amount:,.2f} savings payment.",
    )

    messages.success(request, "Receipt replaced. Waiting for verification.")

    return redirect("dashboard")


# =====================================================
# 💸 CLIENT WITHDRAWAL
# =====================================================

@login_required
def withdraw_view(request):

    if request.method != "POST":
        return redirect("dashboard")

    user = request.user

    amount = to_amount(request.POST.get("amount"))

    if amount is None:
        messages.error(request, "Invalid amount.")
        return redirect("dashboard")

    if amount < Decimal("100"):
        messages.error(request, "The minimum withdrawal is ₦100.")
        return redirect("dashboard")

    withdrawal_type = request.POST.get("withdrawal_type")

    if withdrawal_type not in PLAN_RULES:
        messages.error(request, "Please select a withdrawal type.")
        return redirect("dashboard")

    bank_name = request.POST.get("bank", "").strip()
    account_number = request.POST.get("account", "").strip()
    phone_number = request.POST.get("phone_number", "").strip()

    if not bank_name:
        messages.error(request, "Enter your bank name.")
        return redirect("dashboard")

    if not (account_number.isdigit() and len(account_number) == 10):
        messages.error(request, "Account number must be exactly 10 digits.")
        return redirect("dashboard")

    if not phone_number:
        messages.error(request, "Enter your phone number.")
        return redirect("dashboard")

    unlock_early = request.POST.get("unlock_early") == "yes"

    error = None
    today = today_date()
    plan_name = withdrawal_type.title()
    fee = Decimal("0.00")

    with transaction.atomic():

        # lock the wallet so two requests cannot both spend the same money
        person = User.objects.select_for_update().get(pk=user.pk)

        # this plan's balance, split into locked money and money that can be withdrawn
        position = savings_position(person, withdrawal_type, today)

        wallet = person.wallet_balance or Decimal("0.00")

        to_unlock = []

        if amount > position["balance"]:
            error = f"Insufficient {plan_name} savings balance."

        elif amount > position["available"]:

            unlock = position["next_unlock"]

            if not unlock_early:

                hint = (
                    f" Use the Unlock & withdraw button to withdraw early "
                    f"with a {format(UNLOCK_FEE_PERCENT, 'f')}% unlock fee."
                )

                if position["available"] > 0:
                    error = (
                        f"Only ₦{position['available']:,.2f} of your {plan_name} savings "
                        f"can be withdrawn now. The rest unlocks from {unlock:%b %d, %Y}."
                        + hint
                    )
                else:
                    error = (
                        f"Your {plan_name} savings are locked until {unlock:%b %d, %Y}."
                        + hint
                    )

            else:

                # unlock the saving(s) closest to their unlock date, just enough
                # to cover the amount. The fee is charged on what is unlocked.
                shortfall = amount - position["available"]

                locked_rows = list(
                    Transaction.objects
                    .select_for_update(of=("self",))
                    .filter(
                        user=person,
                        txn_type="saving",
                        plan_type=withdrawal_type,
                        status="approved",
                        unlock_date__gt=today,
                    )
                    .order_by("unlock_date", "id")
                )

                covered = Decimal("0.00")

                for row in locked_rows:

                    if covered >= shortfall:
                        break

                    to_unlock.append(row)
                    covered += row.amount

                fee = (covered * UNLOCK_FEE_PERCENT / Decimal("100")).quantize(Decimal("0.01"))

                still_locked = max(position["locked"] - covered, Decimal("0.00"))

                if covered < shortfall:
                    error = "Your locked savings are not enough to cover this amount."

                elif amount + fee > position["balance"] - still_locked:
                    error = (
                        f"Not enough savings to cover ₦{amount:,.2f} plus the "
                        f"unlock fee of ₦{fee:,.2f}."
                    )

                elif amount + fee > wallet:
                    error = "Insufficient available wallet balance to cover the amount and the unlock fee."

        elif amount > wallet:
            error = "Insufficient available wallet balance."

        if error is None:

            if to_unlock:

                for row in to_unlock:
                    row.unlock_date = today
                    row.save(update_fields=["unlock_date"])

                Transaction.objects.create(
                    user=person,
                    txn_type="unlock_fee",
                    amount=fee,
                    plan_type=withdrawal_type,
                    reference=(
                        f"UF-{timezone.now().strftime('%Y%m%d%H%M%S')}"
                        f"-{person.id}-{uuid.uuid4().hex[:6]}"
                    ),
                    status="approved",
                    is_verified=True,
                    notes=(
                        "Unlock fee for withdrawal. Saving(s) #"
                        + ", #".join(str(r.pk) for r in to_unlock)
                    ),
                )

                wallet -= fee

            WithdrawalRequest.objects.create(
                user=person,
                amount=amount,
                withdrawal_type=withdrawal_type,
                bank_name=bank_name,
                account_number=account_number,
                phone_number=phone_number,
                status="pending",
            )

            Transaction.objects.create(
                user=person,
                txn_type="withdraw",
                amount=amount,
                plan_type=withdrawal_type,
                reference=(
                    f"WD-{timezone.now().strftime('%Y%m%d%H%M%S')}"
                    f"-{person.id}-{uuid.uuid4().hex[:6]}"
                ),
                status="approved",
                is_verified=True,
            )

            person.wallet_balance = wallet - amount
            person.save(update_fields=["wallet_balance"])

    if error:
        messages.error(request, error)
        return redirect("dashboard")

    notify_staff(
        "💸 New Withdrawal Request",
        f"{user.username} requested a withdrawal of ₦{amount:,.2f} "
        f"from {withdrawal_type} savings."
        + (f" Locked savings were unlocked early. Fee collected: ₦{fee:,.2f}." if fee else ""),
    )

    if fee:
        messages.success(
            request,
            f"Withdrawal request submitted. Locked savings were unlocked and a "
            f"fee of ₦{fee:,.2f} was deducted.",
        )
        return redirect("dashboard")

    messages.success(request, "Withdrawal request submitted successfully.")

    return redirect("dashboard")


# =====================================================
# 📊 ADMIN DASHBOARD
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def admin_dashboard(request):

    today = today_date()

    # ---------- clients with their records ----------

    clients = list(User.objects.filter(role="client"))

    active_clients_today = attach_client_records(clients, today)

    # ---------- this person's own notifications ----------

    notification_qs = visible_notifications(request.user)

    unread_notifications = notification_qs.filter(is_read=False).count()

    notifications = list(notification_qs[:100])

    # ---------- finance summary for the Reports tab (no expenses or profit) ----------

    fin_start, fin_end = finance_period(request)

    context = {
        "users": clients,
        "total_users": len(clients),
        "active_clients_today": active_clients_today,

        "notifications": notifications,
        "unread_notifications": unread_notifications,

        "fin": finance_summary(fin_start, fin_end, with_expenses=False),
        "fin_from": fin_start.isoformat(),
        "fin_to": fin_end.isoformat(),
    }

    context.update(financial_totals())
    context.update(queue_data())

    return render(request, "savings/admin_dashboard.html", context)


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def admin_verify_transaction(request, pk):

    ok, text = approve_saving_payment(pk, request.user, "✅ Savings Approved")

    (messages.success if ok else messages.warning)(request, text)

    return redirect("admin_dashboard")


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def admin_reject_transaction(request, pk):

    ok, text = reject_saving_payment(
        pk, "❌ Savings Rejected", "Your savings payment was rejected."
    )

    (messages.warning if ok else messages.error)(request, text)

    return redirect("admin_dashboard")


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def admin_delete_transaction(request, pk):

    ok, text = delete_rejected_saving(pk)

    (messages.success if ok else messages.error)(request, text)

    return redirect("admin_dashboard")


# =====================================================
# 👑 OWNER SYSTEM
# =====================================================

def owner_logout(request):

    logout(request)

    return redirect("login")


@login_required
@user_passes_test(is_owner)
def owner_dashboard(request):

    today = today_date()

    # ---------- people ----------

    clients = list(User.objects.filter(role="client"))

    active_clients_today = attach_client_records(clients, today)

    admin_users = list(User.objects.filter(role="admin").order_by("-date_joined"))

    pending_admins = [a for a in admin_users if not a.is_active]

    # ---------- finance tab ----------

    fin_start, fin_end = finance_period(request)

    context = {
        "clients": clients,
        "admin_users": admin_users,
        "pending_admins": pending_admins,

        "total_clients": len(clients),
        "total_admins": len(admin_users),
        "active_clients_today": active_clients_today,

        "total_unlock_fees": total_of(
            Transaction.objects.filter(txn_type="unlock_fee", status="approved")
        ),

        "fin": finance_summary(fin_start, fin_end, with_expenses=True),
        "fin_from": fin_start.isoformat(),
        "fin_to": fin_end.isoformat(),
        "ledger": finance_ledger(fin_start, fin_end, with_expenses=True)[:LEDGER_LIMIT],
    }

    context.update(financial_totals())
    context.update(queue_data())

    return render(request, "savings/owner_dashboard.html", context)


@login_required
@user_passes_test(is_owner)
@post_only
def approve_saving(request, id):

    ok, text = approve_saving_payment(id, request.user, "✅ Payment Verified")

    (messages.success if ok else messages.warning)(request, text)

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
@post_only
def reject_saving(request, id):

    ok, text = reject_saving_payment(
        id, "❌ Deposit Rejected", "Your savings deposit was rejected."
    )

    (messages.warning if ok else messages.error)(request, text)

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
@post_only
def delete_saving(request, id):

    ok, text = delete_rejected_saving(id)

    (messages.success if ok else messages.error)(request, text)

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
@post_only
def approve_admin(request, user_id):

    admin = get_object_or_404(User, id=user_id, role="admin")

    admin.is_staff = True
    admin.is_active = True
    admin.save()

    Notification.objects.create(
        user=admin,
        title="Admin Account Approved",
        message="Your admin account has been verified. You can now login.",
    )

    messages.success(request, "Admin verified successfully.")

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
def owner_pay_client(request, user_id):

    user = get_object_or_404(User, id=user_id)

    if request.method == "POST":

        amount = to_amount(request.POST.get("amount", "0"))

        if amount is None or amount <= 0:
            messages.error(request, "Enter a valid amount.")
            return redirect("owner_dashboard")

        with transaction.atomic():

            adjust_wallet(user.pk, amount)

            Transaction.objects.create(
                user=user,
                txn_type="owner_credit",
                amount=amount,
                status="approved",
                reference=str(uuid.uuid4()),
                notes="Owner credit",
            )

        messages.success(request, "Client credited.")

        return redirect("owner_dashboard")

    return render(request, "savings/owner_pay_client.html", {"user": user})


@login_required
@user_passes_test(is_owner)
def owner_pay_admin(request, user_id):

    user = get_object_or_404(User, id=user_id)

    if request.method == "POST":

        amount = to_amount(request.POST.get("amount", "0"))

        if amount is None or amount <= 0:
            messages.error(request, "Enter a valid amount.")
            return redirect("owner_dashboard")

        with transaction.atomic():

            adjust_wallet(user.pk, amount)

            Transaction.objects.create(
                user=user,
                txn_type="owner_admin_pay",
                amount=amount,
                status="approved",
                reference=str(uuid.uuid4()),
                notes="Owner payment to admin",
            )

        messages.success(request, "Admin paid.")

        return redirect("owner_dashboard")

    return render(request, "savings/owner_pay_admin.html", {"user": user})


@login_required
@user_passes_test(is_owner)
def owner_send_notification(request):

    if request.method == "POST":

        text = request.POST.get("message", "").strip()
        target = request.POST.get("recipient", "")

        if target == "admin":
            roles = ["admin"]
        elif target == "client":
            roles = ["client"]
        elif target == "all":
            roles = ["admin", "client"]
        else:
            messages.error(request, "Please choose who should receive the notification.")
            return redirect("owner_dashboard")

        if not text:
            messages.error(request, "Please write a message.")
            return redirect("owner_dashboard")

        if len(text) > 1000:
            messages.error(request, "Message is too long. Keep it under 1000 characters.")
            return redirect("owner_dashboard")

        recipients = list(User.objects.filter(role__in=roles, is_active=True))

        Notification.objects.bulk_create([
            Notification(user=person, title="📢 Owner Notice", message=text)
            for person in recipients
        ])

        messages.success(
            request,
            f"Notification sent to {len(recipients)} user(s).",
        )

        return redirect("owner_dashboard")

    return render(request, "savings/owner_notify.html")


@login_required
@user_passes_test(is_owner)
@post_only
def owner_add_expense(request):
    """Records a business expense so it shows in the owner's finance statement."""

    category = request.POST.get("category", "").strip()[:50]
    description = request.POST.get("description", "").strip()[:255]
    amount = to_amount(request.POST.get("amount"))
    day = parse_day(request.POST.get("date"), today_date())

    if not description or amount is None or amount <= 0:
        messages.error(request, "Enter a description and a valid amount.")
        return redirect("owner_dashboard")

    Expense.objects.create(
        category=category,
        description=description,
        amount=amount,
        recorded_by=request.user,
        created_at=datetime.combine(day, timezone.now().time()),
    )

    messages.success(request, f"Expense of ₦{amount:,.2f} saved.")

    return redirect("owner_dashboard")


# =====================================================
# 👤 VIEW / BLOCK / DELETE USER
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def admin_view_user(request, user_id):

    user = get_object_or_404(User, id=user_id)

    dashboard_url = (
        "owner_dashboard" if request.user.is_superuser else "admin_dashboard"
    )

    return render(
        request,
        "savings/admin_view_user.html",
        {"user": user, "dashboard_url": dashboard_url},
    )


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def admin_block_user(request, user_id):
    """Blocks an active account and unblocks a blocked one."""

    user = get_object_or_404(User, id=user_id)

    if not can_manage(request.user, user):
        messages.error(request, "You cannot change this account.")
        return back_to_dashboard(request)

    user.is_active = not user.is_active
    user.save(update_fields=["is_active"])

    messages.success(
        request,
        f"{user.username} has been "
        f"{'unblocked' if user.is_active else 'blocked'}.",
    )

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_owner)
@post_only
def admin_delete_user(request, user_id):

    user = get_object_or_404(User, id=user_id)

    if not can_manage(request.user, user):
        messages.error(request, "You cannot delete this account.")
        return back_to_dashboard(request)

    balance = user.wallet_balance or Decimal("0.00")

    if balance > 0:
        messages.error(
            request,
            f"{user.username} still has ₦{balance:,.2f} in the wallet. "
            f"Pay it out first, or block the account instead.",
        )
        return back_to_dashboard(request)

    user.delete()

    messages.success(request, "User deleted successfully.")

    return back_to_dashboard(request)


# =====================================================
# ✅ / ❌ / 🗑 WITHDRAWALS (admin or owner)
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def withdraw_approve(request, id):

    with transaction.atomic():

        withdrawal = (
            WithdrawalRequest.objects
            .select_for_update()
            .filter(id=id)
            .first()
        )

        if withdrawal is None:
            messages.error(request, "Withdrawal not found.")
            return back_to_dashboard(request)

        if withdrawal.status != "pending":
            messages.error(request, "Only a pending withdrawal can be approved.")
            return back_to_dashboard(request)

        withdrawal.status = "approved"
        withdrawal.approved_by = request.user
        withdrawal.approved_at = timezone.now()
        withdrawal.save()

        Notification.objects.create(
            user_id=withdrawal.user_id,
            title="✅ Withdrawal Approved",
            message=(
                f"Your withdrawal of ₦{withdrawal.amount:,.2f} has been approved "
                f"and will be paid to your bank account soon."
            ),
        )

    messages.success(request, "Withdrawal approved successfully.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def withdraw_reject(request, id):

    with transaction.atomic():

        withdrawal = (
            WithdrawalRequest.objects
            .select_for_update()
            .filter(id=id)
            .first()
        )

        if withdrawal is None:
            messages.error(request, "Withdrawal not found.")
            return back_to_dashboard(request)

        if withdrawal.status == "paid":
            messages.error(request, "A withdrawal that was already paid cannot be rejected.")
            return back_to_dashboard(request)

        if withdrawal.status == "rejected":
            messages.info(request, "This withdrawal was already rejected.")
            return back_to_dashboard(request)

        refunded = refund_withdrawal(withdrawal)

        withdrawal.status = "rejected"
        withdrawal.save()

        Notification.objects.create(
            user_id=withdrawal.user_id,
            title="❌ Withdrawal Rejected",
            message=(
                f"Your withdrawal request of ₦{withdrawal.amount:,.2f} was rejected."
                + (" The money has been returned to your wallet." if refunded else "")
            ),
        )

    messages.success(
        request,
        "Withdrawal rejected and the money returned to the client's wallet."
        if refunded else "Withdrawal rejected.",
    )

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def withdraw_delete(request, id):

    withdrawal = WithdrawalRequest.objects.filter(id=id).first()

    if withdrawal is None:
        return back_to_dashboard(request)

    # Only a rejected record can be deleted. Pending, approved and paid
    # withdrawals are part of the client's money history.
    if withdrawal.status != "rejected":
        messages.error(
            request,
            "Only a rejected withdrawal can be deleted. "
            "Reject it first if it was a mistake.",
        )
        return back_to_dashboard(request)

    withdrawal.delete()

    messages.success(request, "Withdrawal deleted.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_owner)
@post_only
def withdraw_mark_paid(request, id):

    with transaction.atomic():

        withdrawal = (
            WithdrawalRequest.objects
            .select_for_update()
            .filter(id=id)
            .first()
        )

        if withdrawal is None or withdrawal.status != "approved":
            messages.error(request, "Only approved withdrawals can be marked as paid.")
            return redirect("owner_dashboard")

        withdrawal.status = "paid"
        withdrawal.save()

        Notification.objects.create(
            user_id=withdrawal.user_id,
            title="💰 Withdrawal Payment Completed",
            message=(
                f"Your withdrawal payment of ₦{withdrawal.amount:,.2f} "
                f"has been sent successfully. "
                f"Thank you for saving with Rescue Jah."
            ),
        )

    messages.success(
        request,
        "Withdrawal marked as paid and client notified successfully.",
    )

    return redirect("owner_dashboard")


# =====================================================
# 🏦 LOANS (admin or owner)
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def approve_loan(request, id):

    with transaction.atomic():

        loan = LoanRequest.objects.select_for_update().filter(id=id).first()

        if loan is None or loan.status != "pending":
            messages.error(request, "Only a pending loan can be approved.")
            return back_to_dashboard(request)

        loan.status = "approved"
        loan.approved_by = request.user
        loan.approved_at = timezone.now()
        loan.save()

        Notification.objects.create(
            user_id=loan.user_id,
            title="✅ Loan Approved",
            message=f"Your loan request of ₦{loan.amount:,.2f} has been approved.",
        )

    messages.success(request, "Loan approved successfully.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def disburse_loan(request, id):

    with transaction.atomic():

        loan = LoanRequest.objects.select_for_update().filter(id=id).first()

        if loan is None or loan.status != "approved":
            messages.error(request, "Only an approved loan can be disbursed.")
            return back_to_dashboard(request)

        adjust_wallet(loan.user_id, loan.amount)

        Transaction.objects.create(
            user_id=loan.user_id,
            txn_type="loan_disbursement",
            amount=loan.amount,
            status="approved",
            reference=str(uuid.uuid4()),
            notes="Loan disbursed",
        )

        loan.status = "disbursed"
        loan.save()

        Notification.objects.create(
            user_id=loan.user_id,
            title="🏦 Loan Disbursed",
            message=f"Your loan of ₦{loan.amount:,.2f} has been paid into your wallet.",
        )

    messages.success(
        request,
        f"Loan of ₦{loan.amount:,.2f} disbursed to {loan.user.username}.",
    )

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def reject_loan(request, id):

    with transaction.atomic():

        loan = LoanRequest.objects.select_for_update().filter(id=id).first()

        if loan is None:
            return back_to_dashboard(request)

        if loan.status == "disbursed":
            messages.error(request, "This loan was already paid out and cannot be rejected.")
            return back_to_dashboard(request)

        if loan.status == "rejected":
            messages.info(request, "This loan was already rejected.")
            return back_to_dashboard(request)

        loan.status = "rejected"
        loan.save()

        Notification.objects.create(
            user_id=loan.user_id,
            title="❌ Loan Rejected",
            message="Your loan request has been rejected.",
        )

    messages.success(request, "Loan rejected.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
@post_only
def delete_loan(request, id):

    loan = LoanRequest.objects.filter(id=id).first()

    if loan is None:
        return back_to_dashboard(request)

    # An approved or paid-out loan is part of the client's balance,
    # so only a rejected record may be deleted.
    if loan.status != "rejected":
        messages.error(
            request,
            "Only a rejected loan can be deleted. Reject it first if it was a mistake.",
        )
        return back_to_dashboard(request)

    loan.delete()

    messages.success(request, "Loan deleted.")

    return back_to_dashboard(request)


# =====================================================
# 📊 GENERATE FINANCIAL PDF REPORT
# =====================================================

def naira(value):
    # the standard PDF fonts cannot draw the ₦ sign, so the report uses NGN
    return f"NGN {value:,.2f}"


@login_required
@user_passes_test(is_admin_or_owner)
def generate_monthly_report(request):

    report_type = request.GET.get("type", "monthly").lower()

    today = today_date()

    # ---------- report period ----------

    if report_type == "daily":
        period = {"created_at__date": today}
        report_title = "Daily Financial Report"

    elif report_type == "yearly":
        period = {"created_at__year": today.year}
        report_title = "Yearly Financial Report"

    else:
        period = {
            "created_at__year": today.year,
            "created_at__month": today.month,
        }
        report_title = "Monthly Financial Report"

    # ---------- records ----------

    transactions = Transaction.objects.filter(**period)

    savings = (
        transactions
        .filter(txn_type="saving", status="approved")
        .select_related("user")
        .order_by("-created_at")
    )

    withdrawals = WithdrawalRequest.objects.filter(
        **period,
        status__in=["approved", "paid"],
    )

    loans = LoanRequest.objects.filter(**period, status="disbursed")

    # ---------- totals ----------

    total_savings = total_of(savings)
    total_commission = total_of(savings, "commission")
    total_withdrawals = total_of(withdrawals)
    total_loans = total_of(loans)

    total_balance = (
        total_savings + total_loans - total_withdrawals - total_commission
    )

    # ---------- PDF ----------

    buffer = BytesIO()

    pdf = SimpleDocTemplate(buffer, pagesize=A4)

    styles = getSampleStyleSheet()

    grid = TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ])

    content = [
        Paragraph("RESCUE JAH VENTURES", styles["Title"]),
        Spacer(1, 12),
        Paragraph(report_title, styles["Heading2"]),
        Paragraph(f"Generated Date: {today}", styles["Normal"]),
        Spacer(1, 20),
    ]

    report_data = [
        ["Category", "Amount"],
        ["Total Savings", naira(total_savings)],
        ["Total Commission", naira(total_commission)],
        ["Total Withdrawals", naira(total_withdrawals)],
        ["Total Loans Paid Out", naira(total_loans)],
        ["Available Balance", naira(total_balance)],
        ["Total Transactions", str(transactions.count())],
    ]

    table = Table(report_data)
    table.setStyle(grid)

    content.append(table)
    content.append(Spacer(1, 20))

    content.append(Paragraph("Savings Records", styles["Heading3"]))

    savings_data = [["User", "Amount", "Plan", "Date"]]

    for saving in savings:
        savings_data.append([
            saving.user.username,
            naira(saving.amount),
            saving.plan_type or "N/A",
            str(local_date(saving.created_at)),
        ])

    savings_table = Table(savings_data, repeatRows=1)
    savings_table.setStyle(grid)

    content.append(savings_table)

    pdf.build(content)

    buffer.seek(0)

    filename = f"{report_type}_report_{today}.pdf"

    response = FileResponse(buffer, content_type="application/pdf")

    response["Content-Disposition"] = f'inline; filename="{filename}"'

    return response


# =====================================================
# 📄 FINANCIAL STATEMENT DOWNLOAD (PDF or Excel CSV)
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def download_financial_statement(request):
    """
    Money in, money out, income and a full statement for the chosen dates.
    The owner's statement also has expenses and profit / loss.
    An admin's statement has no expenses or profit.
    """

    start, end = finance_period(request)

    owner = request.user.is_superuser

    fin = finance_summary(start, end, with_expenses=owner)
    ledger = finance_ledger(start, end, with_expenses=owner)

    summary_rows = [
        ("Money in (savings)", fin["money_in"]),
        ("Withdrawals paid", fin["withdrawals_out"]),
        ("Loans paid out", fin["loans_out"]),
    ]

    if owner:
        summary_rows.append(("Expenses", fin["expenses"]))

    summary_rows += [
        ("Money out", fin["money_out"]),
        ("Cash position (in - out)", fin["net_cash"]),
        ("Commission income", fin["commission"]),
        ("Unlock fee income", fin["unlock_fees"]),
    ]

    if owner:
        summary_rows.append(
            ("Net profit" if fin["net_profit"] >= 0 else "Net loss", fin["net_profit"])
        )

    filename = f"financial_statement_{start}_to_{end}"

    # ---------- Excel (CSV) ----------

    if request.GET.get("format", "csv").lower() != "pdf":

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'

        response.write("\ufeff")  # lets Excel show the text correctly

        writer = csv.writer(response)

        writer.writerow(["RESCUE JAH VENTURES - Financial statement"])
        writer.writerow(["Period", f"{start} to {end}"])
        writer.writerow([])

        writer.writerow(["Summary", "Amount (NGN)"])
        for label, value in summary_rows:
            writer.writerow([label, f"{value:.2f}"])

        writer.writerow([])
        writer.writerow(["Date", "Type", "Details", "Money in (NGN)", "Money out (NGN)"])

        for row in ledger:
            writer.writerow([
                row["date"],
                row["kind"],
                row["description"],
                f"{row['money_in']:.2f}" if row["money_in"] else "",
                f"{row['money_out']:.2f}" if row["money_out"] else "",
            ])

        return response

    # ---------- PDF ----------

    buffer = BytesIO()

    pdf = SimpleDocTemplate(buffer, pagesize=A4)

    styles = getSampleStyleSheet()

    grid = TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
    ])

    content = [
        Paragraph("RESCUE JAH VENTURES", styles["Title"]),
        Paragraph("Financial Statement", styles["Heading2"]),
        Paragraph(f"Period: {start} to {end}", styles["Normal"]),
        Paragraph(f"Generated: {today_date()}", styles["Normal"]),
        Spacer(1, 16),
    ]

    summary_table = Table(
        [["Summary", "Amount"]] + [[label, naira(value)] for label, value in summary_rows]
    )
    summary_table.setStyle(grid)

    content.append(summary_table)
    content.append(Spacer(1, 16))
    content.append(Paragraph("Statement", styles["Heading3"]))

    ledger_data = [["Date", "Type", "Details", "In", "Out"]]

    for row in ledger:
        ledger_data.append([
            str(row["date"]),
            row["kind"],
            Paragraph(row["description"], styles["BodyText"]),
            naira(row["money_in"]) if row["money_in"] else "",
            naira(row["money_out"]) if row["money_out"] else "",
        ])

    ledger_table = Table(ledger_data, repeatRows=1, colWidths=[60, 60, 190, 80, 80])
    ledger_table.setStyle(grid)

    content.append(ledger_table)

    pdf.build(content)

    buffer.seek(0)

    response = FileResponse(buffer, content_type="application/pdf")

    response["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'

    return response


# =====================================================
# 🔎 SEARCH ADMIN / AGENT SUPPORT
# =====================================================

@login_required
def search_support(request):

    query = request.GET.get("q", "").strip()

    admins = User.objects.filter(is_staff=True, is_superuser=False, is_active=True)

    if query:
        admins = admins.filter(
            Q(username__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(phone_number__icontains=query)
        )

    results = [
        {
            "name": admin.get_full_name() or admin.username,
            "phone": getattr(admin, "phone_number", None) or "No phone added",
            "role": "Admin / Agent",
        }
        for admin in admins[:10]
    ]

    return JsonResponse(results, safe=False)
