# =====================================================
# IMPORTS
# =====================================================

import re
import uuid
import traceback
from calendar import monthrange
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.db import transaction
from django.db.models import Case, IntegerField, Q, Sum, Value, When
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from .account_recovery import NOTE_TITLE, OTP_MINUTES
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
)
from .receipt_check import analyze_receipt, ReceiptError

User = get_user_model()


# =====================================================
# SHARED HELPERS
# =====================================================

COMMISSION_RATES = {
    "daily": Decimal("0.0322"),
    "weekly": Decimal("0.04"),
    "monthly": Decimal("0.05"),
}


def is_owner(user):
    return user.is_authenticated and user.is_superuser


def is_admin_or_owner(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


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


def to_amount(value):
    """Decimal from form text, or None when it is not a valid number."""
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError):
        return None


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
    requested. If it is rejected or deleted before being paid, the money must
    go back, and the matching withdrawal record must be voided so the client's
    savings balance is correct again.

    Returns True when money was returned. Never refunds a paid withdrawal and
    never refunds twice.
    """
    if withdrawal.status not in ("pending", "approved"):
        return False

    user = withdrawal.user
    user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + withdrawal.amount
    user.save()

    record = (
        Transaction.objects
        .filter(
            user=user,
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
    Returns True when the client was active today.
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

        latest = max(items, key=lambda x: x.created_at, default=None)

        if latest is None:
            continue

        if latest_time is None or latest.created_at > latest_time:
            latest_time = latest.created_at
            latest_type = label
            latest_status = latest.status

        if latest.status.lower() == "pending":
            pending += 1
            notes.append(note)

    user.latest_activity = latest_type
    user.latest_activity_time = latest_time
    user.latest_activity_status = latest_status
    user.pending_actions = pending
    user.activity_notifications = notes
    user.active_today = (
        latest_time is not None and latest_time.date() == today
    )

    return user.active_today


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

    if not configured_key or setup_key != configured_key:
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
    return redirect("https://wa.me/2347076479800")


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

        if form.is_valid():
            cache.delete(key)
        else:
            cache.set(key, cache.get(key, 0) + 1, 900)

        if form.is_valid():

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

                return redirect("dashboard")

            messages.error(request, "Your account does not have a valid role.")

            return redirect("login")

    return render(request, "savings/login.html", {"form": form})


@login_required
def logout_view(request):

    logout(request)

    return redirect("login")


# =====================================================
# 📊 CLIENT DASHBOARD
# =====================================================

@login_required
def dashboard(request):

    user = request.user

    # ---------- records ----------

    transactions = (
        Transaction.objects
        .filter(user=user)
        .select_related("card")
        .order_by("-created_at")
    )

    savings_transactions = transactions.filter(txn_type="saving")

    withdrawal_transactions = (
        WithdrawalRequest.objects.filter(user=user).order_by("-created_at")
    )

    loan_transactions = (
        LoanRequest.objects.filter(user=user).order_by("-created_at")
    )

    # ---------- notifications ----------

    notifications = (
        Notification.objects.filter(user=user).order_by("-created_at")
    )

    unread_notifications = notifications.filter(is_read=False).count()

    latest_payout = (
        Transaction.objects
        .filter(user=user, txn_type="saving", status="paid")
        .order_by("-approved_at")
        .first()
    )

    # ---------- savings totals ----------

    approved_savings = savings_transactions.filter(status="approved")

    total_savings = total_of(approved_savings)

    withdraw_transactions = Transaction.objects.filter(
        user=user,
        txn_type="withdraw",
        status="approved",
    )

    plan_balances = {}

    for plan in ("daily", "weekly", "monthly"):

        saved = total_of(approved_savings.filter(plan_type=plan))
        withdrawn = total_of(withdraw_transactions.filter(plan_type=plan))

        plan_balances[plan] = max(saved - withdrawn, Decimal("0.00"))

    # ---------- withdrawals / loans ----------

    approved_withdrawals = withdrawal_transactions.filter(
        status__in=["approved", "paid"]
    )

    total_withdrawals = total_of(approved_withdrawals)

    approved_loans = loan_transactions.filter(status__in=["approved", "disbursed"])

    total_loans = total_of(approved_loans)

    total_commission = total_of(approved_savings, "commission")

    wallet_balance = (
        total_savings + total_loans - total_withdrawals - total_commission
    )

    # ---------- reminders ----------

    reminders = []

    read_reminders = request.session.get("read_reminders", [])

    for tx in savings_transactions:

        if str(tx.id) in read_reminders:
            continue

        plan = tx.plan_type

        if not plan and tx.card:
            plan = tx.card.frequency

        if tx.status == "approved":
            reminders.append({
                "id": tx.id,
                "message": f"Your {plan} savings of ₦{tx.amount} is active.",
            })

        elif tx.status == "pending":
            reminders.append({
                "id": tx.id,
                "message": (
                    f"Your {plan} savings payment of ₦{tx.amount} "
                    f"is waiting for approval."
                ),
            })

    # ---------- duration text ----------

    for tx in savings_transactions:
        tx.duration_display = duration_text(tx)

    # ---------- monthly progress ----------

    today = timezone.now().date()

    days_in_month = monthrange(today.year, today.month)[1]

    this_month = approved_savings.filter(
        created_at__year=today.year,
        created_at__month=today.month,
    )

    saved_days = this_month.filter(plan_type="daily").count()

    progress = int((saved_days / days_in_month) * 100) if days_in_month else 0

    if progress >= 100:
        monthly_status = "Completed"
    elif progress >= 70:
        monthly_status = "Active"
    else:
        monthly_status = "Behind"

    weekly_total = this_month.filter(plan_type="weekly").count()
    weekly_progress = min(int((weekly_total / 5) * 100), 100)

    monthly_total = this_month.filter(plan_type="monthly").count()
    monthly_plan_progress = min(monthly_total * 100, 100)

    context = {
        "transactions": transactions,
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
        "weekly_progress": weekly_progress,
        "monthly_plan_progress": monthly_plan_progress,

        "total_savings": total_savings,
        "daily_savings": plan_balances["daily"],
        "weekly_savings": plan_balances["weekly"],
        "monthly_savings": plan_balances["monthly"],

        "total_withdrawals": total_withdrawals,
        "total_withdrawn": total_withdrawals,

        "total_loans": total_loans,
        "total_borrowed": total_loans,

        "total_commission": total_commission,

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

    return redirect(request.META.get("HTTP_REFERER", "dashboard"))


@login_required
def mark_reminders_read(request):

    reminder_ids = Transaction.objects.filter(
        user=request.user,
        txn_type="saving",
    ).values_list("id", flat=True)

    existing_read = set(request.session.get("read_reminders", []))

    for reminder_id in reminder_ids:
        existing_read.add(str(reminder_id))

    request.session["read_reminders"] = list(existing_read)
    request.session.modified = True

    return redirect(request.META.get("HTTP_REFERER", "dashboard"))


# =====================================================
# 💰 SAVINGS SYSTEM
# =====================================================

@login_required
def create_savings_plan(request):

    if request.method != "POST":
        return redirect("dashboard")

    name = request.POST.get("name", "")
    frequency = request.POST.get("frequency", "")
    amount = to_amount(request.POST.get("amount", "0")) or Decimal("0.00")

    SavingsCard.objects.create(
        name=name,
        amount=amount,
        frequency=frequency,
        active=True,
    )

    messages.success(request, "Savings plan created successfully.")

    return redirect("dashboard")


@login_required
def start_saving(request, card_id):

    card = get_object_or_404(SavingsCard, id=card_id)

    if request.method == "POST":

        screenshot = request.FILES.get("screenshot")

        if not screenshot:
            messages.error(request, "Please upload payment receipt screenshot.")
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

        messages.success(
            request,
            "Payment submitted successfully. Waiting for approval.",
        )

        return redirect(reverse("payment_process") + f"?txn={new_txn.reference}")

    return render(request, "savings/start_saving.html", {"card": card})


@login_required
def payment_process(request):

    txn = Transaction.objects.filter(
        reference=request.GET.get("txn"),
        user=request.user,
    ).first()

    if request.method == "POST" and txn:

        txn.status = "pending"
        txn.save()

        messages.success(request, "Payment submitted successfully.")

        return redirect("dashboard")

    return render(request, "savings/payment_process.html", {"txn": txn})


@login_required
def request_pay(request, card_id):

    card = get_object_or_404(SavingsCard, id=card_id)

    if request.method == "POST":

        WithdrawalRequest.objects.create(
            user=request.user,
            amount=card.amount,
            status="pending",
        )

        Transaction.objects.create(
            user=request.user,
            txn_type="withdraw",
            amount=card.amount,
            status="pending",
            reference=str(uuid.uuid4()),
            notes=f"Withdrawal from {card.name}",
        )

        messages.success(request, "Withdrawal request submitted.")

        return redirect("dashboard")

    return render(request, "savings/request_pay.html", {"card": card})


@login_required
def request_loan(request):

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

        messages.success(request, "Loan request submitted.")

        return redirect("dashboard")

    return render(request, "savings/request_loan.html", {"form": form})


# =====================================================
# 📊 ADMIN DASHBOARD
# =====================================================

@staff_member_required
def admin_dashboard(request):

    today = timezone.now().date()

    # ---------- client users ----------

    users = list(User.objects.filter(is_staff=False, is_superuser=False))

    # ---------- records ----------

    transactions = (
        Transaction.objects
        .select_related("user", "card")
        .order_by("-created_at")
    )

    savings = transactions.filter(txn_type="saving")

    withdrawals = (
        WithdrawalRequest.objects.select_related("user").order_by("-created_at")
    )

    loans = LoanRequest.objects.select_related("user").order_by("-created_at")

    active_clients_today = 0

    # ---------- build user records ----------

    for user in users:

        user_savings = list(savings.filter(user=user))

        for s in user_savings:
            s.duration_display = duration_text(s)

        user.savings_records = user_savings
        user.withdrawal_records = list(withdrawals.filter(user=user))
        user.loan_records = list(loans.filter(user=user))

        if attach_activity(
            user,
            user.savings_records,
            user.withdrawal_records,
            user.loan_records,
            today,
        ):
            active_clients_today += 1

    users.sort(
        key=lambda u: (
            -u.pending_actions,
            not u.active_today,
            -(u.latest_activity_time.timestamp() if u.latest_activity_time else 0),
        )
    )

    total_users = len(users)

    # ---------- notifications ----------

    notifications = Notification.objects.order_by("-created_at")

    unread_notifications = Notification.objects.filter(is_read=False).count()

    # ---------- financial totals ----------

    total_savings = total_of(savings.filter(status="approved"))

    total_withdrawals = total_of(
        withdrawals.filter(status__in=["approved", "paid"])
    )

    total_loans = total_of(loans.filter(status__in=["approved", "disbursed"]))

    total_commission = total_of(savings.filter(status="approved"), "commission")

    total_balance = (
        total_savings + total_loans - total_withdrawals - total_commission
    )

    # ---------- queues for the dashboard tabs (action needed first) ----------

    savings_queue = action_first(savings, ["pending"], flagged_first=True)[:150]
    withdrawal_queue = action_first(withdrawals, ["pending", "approved"])[:150]
    loan_queue = action_first(loans, ["pending", "approved"])[:150]

    pending_savings_count = savings.filter(status__iexact="pending").count()
    flagged_savings_count = savings.filter(
        status__iexact="pending", receipt_flagged=True
    ).count()
    pending_withdrawals_count = withdrawals.filter(status__iexact="pending").count()
    approved_withdrawals_count = withdrawals.filter(status__iexact="approved").count()
    pending_loans_count = loans.filter(status__iexact="pending").count()
    approved_loans_count = loans.filter(status__iexact="approved").count()

    # ---------- today's activity ----------

    today_savings = savings.filter(created_at__date=today).count()
    today_withdrawals = withdrawals.filter(created_at__date=today).count()
    today_loans = loans.filter(created_at__date=today).count()

    # ---------- transaction counts ----------

    total_transactions = transactions.count()
    approved_transactions = transactions.filter(status__iexact="approved").count()
    pending_transactions = transactions.filter(status__iexact="pending").count()
    rejected_transactions = transactions.filter(status__iexact="rejected").count()

    total_savings_plans = SavingsCard.objects.filter(active=True).count()

    return render(
        request,
        "savings/admin_dashboard.html",
        {
            "users": users,

            "transactions": transactions,
            "savings": savings,
            "withdrawals": withdrawals,
            "loans": loans,

            "savings_queue": savings_queue,
            "withdrawal_queue": withdrawal_queue,
            "loan_queue": loan_queue,
            "flagged_savings_count": flagged_savings_count,
            "approved_withdrawals_count": approved_withdrawals_count,
            "approved_loans_count": approved_loans_count,

            "notifications": notifications,
            "unread_notifications": unread_notifications,

            "total_users": total_users,
            "active_clients_today": active_clients_today,

            "total_savings": total_savings,
            "total_withdrawals": total_withdrawals,
            "total_loans": total_loans,
            "total_commission": total_commission,
            "total_balance": total_balance,

            "pending_savings_count": pending_savings_count,
            "pending_withdrawals_count": pending_withdrawals_count,
            "pending_loans_count": pending_loans_count,

            "today_savings": today_savings,
            "today_withdrawals": today_withdrawals,
            "today_loans": today_loans,

            "total_transactions": total_transactions,
            "approved_transactions": approved_transactions,
            "pending_transactions": pending_transactions,
            "rejected_transactions": rejected_transactions,

            "total_savings_plans": total_savings_plans,
        },
    )


def approve_saving_payment(request, tx, redirect_to):
    """
    Shared approval used by both the admin and the owner:
    sets commission, marks approved, credits the wallet, notifies the client.
    """

    if tx.status.lower() == "approved":
        messages.info(request, "This payment has already been approved.")
        return redirect(redirect_to)

    user = tx.user

    commission = commission_for(plan_of(tx), tx.amount)

    tx.commission = commission
    tx.status = "approved"
    tx.is_verified = True
    tx.approved_by = request.user
    tx.approved_at = timezone.now()
    tx.save()

    net_amount = tx.amount - commission

    user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + net_amount
    user.save()

    return commission, net_amount


@staff_member_required
def admin_verify_transaction(request, pk):

    tx = get_object_or_404(Transaction, id=pk, txn_type="saving")

    result = approve_saving_payment(request, tx, "admin_dashboard")

    if not isinstance(result, tuple):
        return result

    commission, net_amount = result

    Notification.objects.create(
        user=tx.user,
        title="✅ Savings Approved",
        message=(
            f"Your savings payment of ₦{tx.amount:,.2f} has been approved.\n\n"
            f"Commission Deducted: ₦{commission:,.2f}\n"
            f"Wallet Credited: ₦{net_amount:,.2f}"
        ),
    )

    messages.success(request, "Savings approved successfully.")

    return redirect("admin_dashboard")


@staff_member_required
def admin_reject_transaction(request, pk):

    tx = get_object_or_404(Transaction, id=pk, txn_type="saving")

    if tx.status.lower() != "rejected":

        tx.status = "rejected"
        tx.save()

        Notification.objects.create(
            user=tx.user,
            title="❌ Savings Rejected",
            message="Your savings payment was rejected.",
        )

    messages.warning(request, "Savings rejected.")

    return redirect("admin_dashboard")


@staff_member_required
def admin_delete_transaction(request, pk):

    tx = get_object_or_404(Transaction, id=pk, txn_type="saving")

    tx.delete()

    messages.success(request, "Savings record deleted successfully.")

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

    today = timezone.now().date()

    # ---------- users ----------

    users = list(User.objects.all())

    pending_admins = User.objects.filter(role="admin", is_active=False)

    # ---------- records ----------

    transactions = (
        Transaction.objects
        .select_related("user", "card")
        .order_by("-created_at")
    )

    savings = transactions.filter(txn_type="saving")

    loans = LoanRequest.objects.select_related("user").order_by("-created_at")

    withdrawals = (
        WithdrawalRequest.objects.select_related("user").order_by("-created_at")
    )

    active_clients_today = 0

    # ---------- client records ----------

    for user in users:

        user.savings = list(savings.filter(user=user))

        for saving in user.savings:
            saving.duration_display = duration_text(saving, empty="N/A")

        user.loans = list(loans.filter(user=user))
        user.withdrawals = list(withdrawals.filter(user=user))

        if attach_activity(
            user,
            user.savings,
            user.withdrawals,
            user.loans,
            today,
        ):
            active_clients_today += 1

    users.sort(
        key=lambda u: (
            not u.active_today,
            -u.pending_actions,
            -(u.latest_activity_time.timestamp() if u.latest_activity_time else 0),
        )
    )

    # ---------- notifications ----------

    notifications = Notification.objects.order_by("-created_at")

    admin_notifications = notifications.filter(user__role="admin")
    client_notifications = notifications.filter(user__role="client")

    unread_notifications = notifications.filter(is_read=False).count()

    # ---------- totals ----------

    total_clients = User.objects.filter(role="client").count()
    total_admins = User.objects.filter(role="admin").count()

    total_savings = total_of(savings.filter(status="approved"))
    total_loans = total_of(loans.filter(status__in=["approved", "disbursed"]))

    total_withdrawals = total_of(
        withdrawals.filter(status__in=["approved", "paid"])
    )

    total_commission = total_of(savings.filter(status="approved"), "commission")

    total_balance = (
        total_savings + total_loans - total_withdrawals - total_commission
    )

    total_payout = total_loans + total_withdrawals

    today_savings = savings.filter(created_at__date=today).count()
    today_withdrawals = withdrawals.filter(created_at__date=today).count()
    today_loans = loans.filter(created_at__date=today).count()

    total_transactions = transactions.count()
    approved_transactions = transactions.filter(status="approved").count()
    pending_transactions = transactions.filter(status="pending").count()
    rejected_transactions = transactions.filter(status="rejected").count()

    total_savings_plans = SavingsCard.objects.filter(active=True).count()

    # ---------- queues for the dashboard tabs (action needed first) ----------

    savings_queue = action_first(savings, ["pending"], flagged_first=True)[:150]
    withdrawal_queue = action_first(withdrawals, ["pending", "approved"])[:150]
    loan_queue = action_first(loans, ["pending", "approved"])[:150]

    pending_savings_count = savings.filter(status__iexact="pending").count()
    flagged_savings_count = savings.filter(
        status__iexact="pending", receipt_flagged=True
    ).count()
    pending_withdrawals_count = withdrawals.filter(status__iexact="pending").count()
    approved_withdrawals_count = withdrawals.filter(status__iexact="approved").count()
    pending_loans_count = loans.filter(status__iexact="pending").count()
    approved_loans_count = loans.filter(status__iexact="approved").count()

    # ---------- password reset codes (shown only when the SMS could not be sent) ----------

    reset_requests = []
    seen = set()

    for n in Notification.objects.filter(title=NOTE_TITLE).order_by("-created_at"):

        if n.message in seen:
            continue

        seen.add(n.message)

        match = re.search(r"code: (\d{6})", n.message)

        n.code = match.group(1) if match else ""
        n.expired = timezone.now() > n.created_at + timedelta(minutes=OTP_MINUTES)

        reset_requests.append(n)

    context = {
        "users": users,
        "reset_requests": reset_requests,

        "savings_queue": savings_queue,
        "withdrawal_queue": withdrawal_queue,
        "loan_queue": loan_queue,
        "pending_savings_count": pending_savings_count,
        "flagged_savings_count": flagged_savings_count,
        "pending_withdrawals_count": pending_withdrawals_count,
        "approved_withdrawals_count": approved_withdrawals_count,
        "pending_loans_count": pending_loans_count,
        "approved_loans_count": approved_loans_count,
        "pending_admins": pending_admins,

        "transactions": transactions,
        "savings": savings,
        "loans": loans,
        "withdrawals": withdrawals,

        "notifications": notifications,
        "admin_notifications": admin_notifications,
        "client_notifications": client_notifications,
        "unread_notifications": unread_notifications,

        "total_clients": total_clients,
        "total_admins": total_admins,
        "active_clients_today": active_clients_today,

        "total_savings": total_savings,
        "total_loans": total_loans,
        "total_withdrawals": total_withdrawals,
        "total_commission": total_commission,
        "total_balance": total_balance,
        "total_payout": total_payout,

        "today_savings": today_savings,
        "today_withdrawals": today_withdrawals,
        "today_loans": today_loans,

        "total_transactions": total_transactions,
        "approved_transactions": approved_transactions,
        "pending_transactions": pending_transactions,
        "rejected_transactions": rejected_transactions,

        "total_savings_plans": total_savings_plans,
    }

    return render(request, "savings/owner_dashboard.html", context)


@login_required
@user_passes_test(is_owner)
def approve_saving(request, id):

    saving = get_object_or_404(Transaction, id=id, txn_type="saving")

    result = approve_saving_payment(request, saving, "owner_dashboard")

    if not isinstance(result, tuple):
        return result

    commission, net_amount = result

    Notification.objects.create(
        user=saving.user,
        title="✅ Payment Verified",
        message=(
            f"Your savings payment of ₦{saving.amount:,.2f} has been approved.\n\n"
            f"Commission Deducted: ₦{commission:,.2f}\n"
            f"Wallet Credited: ₦{net_amount:,.2f}"
        ),
    )

    messages.success(request, "Savings approved successfully.")

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
def delete_saving(request, id):

    saving = get_object_or_404(Transaction, id=id, txn_type="saving")

    user_name = saving.user.username
    amount = saving.amount

    saving.delete()

    messages.success(
        request,
        f"Savings record of ₦{amount:,.2f} for {user_name} was deleted successfully.",
    )

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
def reject_saving(request, id):

    saving = get_object_or_404(Transaction, id=id, txn_type="saving")

    saving.status = "rejected"
    saving.save()

    Notification.objects.create(
        user=saving.user,
        title="❌ Deposit Rejected",
        message="Your savings deposit was rejected.",
    )

    messages.warning(request, "Savings rejected.")

    return redirect("owner_dashboard")


@login_required
@user_passes_test(is_owner)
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

        user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + amount
        user.save()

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

        user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + amount
        user.save()

        Transaction.objects.create(
            user=user,
            txn_type="owner_admin_pay",
            amount=amount,
            status="approved",
            reference=str(uuid.uuid4()),
            notes="Owner payment to admin",
        )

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

        recipients = User.objects.filter(role__in=roles, is_active=True)

        Notification.objects.bulk_create([
            Notification(user=person, title="📢 Owner Notice", message=text)
            for person in recipients
        ])

        messages.success(
            request,
            f"Notification sent to {recipients.count()} user(s).",
        )

        return redirect("owner_dashboard")

    return render(request, "savings/owner_notify.html")


# =====================================================
# 💸 WITHDRAWAL SYSTEM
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

    if amount <= 0:
        messages.error(request, "Amount must be greater than zero.")
        return redirect("dashboard")

    withdrawal_type = request.POST.get("withdrawal_type")

    if withdrawal_type not in ["daily", "weekly", "monthly"]:
        messages.error(request, "Please select a withdrawal type.")
        return redirect("dashboard")

    total_saved = total_of(
        Transaction.objects.filter(
            user=user,
            txn_type="saving",
            plan_type=withdrawal_type,
            status="approved",
        )
    )

    total_withdrawn = total_of(
        Transaction.objects.filter(
            user=user,
            txn_type="withdraw",
            plan_type=withdrawal_type,
            status="approved",
        )
    )

    savings_balance = total_saved - total_withdrawn

    if amount > savings_balance:
        messages.error(
            request,
            f"Insufficient {withdrawal_type.title()} savings balance.",
        )
        return redirect("dashboard")

    if amount > user.wallet_balance:
        messages.error(request, "Insufficient available wallet balance.")
        return redirect("dashboard")

    WithdrawalRequest.objects.create(
        user=user,
        amount=amount,
        withdrawal_type=withdrawal_type,
        bank_name=request.POST.get("bank"),
        account_number=request.POST.get("account"),
        phone_number=request.POST.get("phone_number"),
        status="pending",
    )

    Transaction.objects.create(
        user=user,
        txn_type="withdraw",
        amount=amount,
        plan_type=withdrawal_type,
        reference=f"WD-{timezone.now().strftime('%Y%m%d%H%M%S')}-{user.id}",
        status="approved",
        is_verified=True,
    )

    user.wallet_balance -= amount
    user.save()

    messages.success(request, "Withdrawal request submitted successfully.")

    return redirect("dashboard")


@login_required
@user_passes_test(is_admin_or_owner)
def disburse_loan(request, id):

    loan = get_object_or_404(LoanRequest, id=id)

    if loan.status != "approved":
        messages.error(request, "Only an approved loan can be disbursed.")
        return back_to_dashboard(request)

    user = loan.user

    user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + loan.amount
    user.save()

    Transaction.objects.create(
        user=user,
        txn_type="loan_disbursement",
        amount=loan.amount,
        status="approved",
        reference=str(uuid.uuid4()),
        notes="Loan disbursed",
    )

    loan.status = "disbursed"
    loan.save()

    Notification.objects.create(
        user=user,
        title="🏦 Loan Disbursed",
        message=f"Your loan of ₦{loan.amount:,.2f} has been paid into your wallet.",
    )

    messages.success(request, f"Loan of ₦{loan.amount:,.2f} disbursed to {user.username}.")

    return back_to_dashboard(request)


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


# =====================================================
# ✅ / ❌ / 🗑 WITHDRAWALS (admin or owner)
# =====================================================

def back_to_dashboard(request):
    """Owner goes back to the owner dashboard, admin to the admin dashboard."""

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


@login_required
@user_passes_test(is_admin_or_owner)
def withdraw_approve(request, id):

    withdrawal = get_object_or_404(WithdrawalRequest, id=id)

    if withdrawal.status != "pending":
        messages.error(request, "Only a pending withdrawal can be approved.")
        return back_to_dashboard(request)

    withdrawal.status = "approved"
    withdrawal.approved_by = request.user
    withdrawal.approved_at = timezone.now()
    withdrawal.save()

    messages.success(request, "Withdrawal approved successfully.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
def withdraw_reject(request, id):

    withdrawal = get_object_or_404(WithdrawalRequest, id=id)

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
        user=withdrawal.user,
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
def withdraw_delete(request, id):

    withdrawal = WithdrawalRequest.objects.filter(id=id).first()

    if withdrawal:

        # deleting an unpaid withdrawal must not keep the client's money
        refunded = refund_withdrawal(withdrawal)

        withdrawal.delete()

        messages.success(
            request,
            "Withdrawal deleted and the money returned to the client's wallet."
            if refunded else "Withdrawal deleted.",
        )

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_owner)
def withdraw_mark_paid(request, id):

    withdrawal = get_object_or_404(WithdrawalRequest, id=id)

    if withdrawal.status != "approved":
        messages.error(request, "Only approved withdrawals can be marked as paid.")
        return redirect("owner_dashboard")

    withdrawal.status = "paid"
    withdrawal.save()

    Notification.objects.create(
        user=withdrawal.user,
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
def approve_loan(request, id):

    loan = get_object_or_404(LoanRequest, id=id)

    if loan.status != "pending":
        messages.error(request, "Only a pending loan can be approved.")
        return back_to_dashboard(request)

    loan.status = "approved"
    loan.approved_by = request.user
    loan.approved_at = timezone.now()
    loan.save()

    Notification.objects.create(
        user=loan.user,
        title="✅ Loan Approved",
        message=f"Your loan request of ₦{loan.amount:,.2f} has been approved.",
    )

    messages.success(request, "Loan approved successfully.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
def reject_loan(request, id):

    loan = get_object_or_404(LoanRequest, id=id)

    if loan.status == "disbursed":
        messages.error(request, "This loan was already paid out and cannot be rejected.")
        return back_to_dashboard(request)

    if loan.status == "rejected":
        messages.info(request, "This loan was already rejected.")
        return back_to_dashboard(request)

    loan.status = "rejected"
    loan.save()

    Notification.objects.create(
        user=loan.user,
        title="❌ Loan Rejected",
        message="Your loan request has been rejected.",
    )

    messages.success(request, "Loan rejected.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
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
# 💰 REQUEST DEPOSIT
# =====================================================

@login_required
def request_deposit(request):

    if request.method != "POST":
        return redirect("dashboard")

    plan_type = request.POST.get("plan_type")
    days = request.POST.get("days")
    weeks = request.POST.get("weeks")
    months = request.POST.get("months")

    screenshot = request.FILES.get("screenshot")
    payment_confirmed = request.POST.get("payment_confirmed")

    # ---------- amount ----------

    amount = to_amount(request.POST.get("amount"))

    if amount is None:
        messages.error(request, "Invalid amount.")
        return redirect("dashboard")

    if amount <= 0:
        messages.error(request, "Amount must be greater than zero.")
        return redirect("dashboard")

    # ---------- confirmation ----------

    if payment_confirmed != "yes":
        messages.error(request, "Please confirm payment before submitting.")
        return redirect("dashboard")

    # ---------- receipt ----------

    if not screenshot:
        messages.error(request, "Upload your payment receipt.")
        return redirect("dashboard")

    bank_reference = request.POST.get("bank_reference", "").strip()

    try:
        check = analyze_receipt(screenshot, bank_reference)
    except ReceiptError as e:
        messages.error(request, str(e))
        return redirect("dashboard")

    if check["hard"]:
        messages.error(
            request,
            " ".join(check["hard"]) + " Upload your own real receipt.",
        )
        return redirect("dashboard")

    # ---------- duration ----------

    try:
        days = int(days) if days else None
        weeks = int(weeks) if weeks else None
        months = int(months) if months else None
    except ValueError:
        messages.error(request, "Invalid savings duration.")
        return redirect("dashboard")

    # ---------- save ----------

    try:
        Transaction.objects.create(
            user=request.user,
            txn_type="saving",
            amount=amount,
            plan_type=plan_type,
            days=days,
            weeks=weeks,
            months=months,
            screenshot=screenshot,
            bank_reference=bank_reference or None,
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

    for admin in User.objects.filter(is_staff=True, is_active=True):

        Notification.objects.create(
            user=admin,
            title="💰 New Savings Payment",
            message=(
                f"{request.user.username} submitted ₦{amount:,.2f} "
                f"{plan_type} savings payment.{flag_note}"
            ),
        )

    messages.success(
        request,
        "Savings payment submitted and awaiting verification.",
    )

    return redirect("dashboard")


# =====================================================
# 🚫 BLOCK / 🗑 DELETE USER (admin or owner)
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def admin_block_user(request, user_id):

    user = get_object_or_404(User, id=user_id)

    user.is_active = False
    user.save()

    messages.success(request, f"{user.username} has been blocked.")

    return back_to_dashboard(request)


@login_required
@user_passes_test(is_admin_or_owner)
def admin_delete_user(request, user_id):

    user = get_object_or_404(User, id=user_id)

    user.delete()

    messages.success(request, "User deleted successfully.")

    return back_to_dashboard(request)


# =====================================================
# 📊 GENERATE FINANCIAL PDF REPORT
# =====================================================

@staff_member_required
def generate_monthly_report(request):

    report_type = request.GET.get("type", "monthly").lower()

    today = timezone.now().date()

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

    transactions = (
        Transaction.objects.filter(**period).select_related("user", "card")
    )

    savings = transactions.filter(txn_type="saving", status="approved")

    withdrawals = WithdrawalRequest.objects.filter(
        **period,
        status__in=["approved", "paid"],
    )

    loans = LoanRequest.objects.filter(**period, status__in=["approved", "disbursed"])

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

    content = [
        Paragraph("RESCUE JAH VENTURES", styles["Title"]),
        Spacer(1, 12),
        Paragraph(report_title, styles["Heading2"]),
        Paragraph(f"Generated Date: {today}", styles["Normal"]),
        Spacer(1, 20),
    ]

    report_data = [
        ["Category", "Amount"],
        ["Total Savings", f"₦{total_savings:,.2f}"],
        ["Total Commission", f"₦{total_commission:,.2f}"],
        ["Total Withdrawals", f"₦{total_withdrawals:,.2f}"],
        ["Total Loans", f"₦{total_loans:,.2f}"],
        ["Available Balance", f"₦{total_balance:,.2f}"],
        ["Total Transactions", str(transactions.count())],
    ]

    table = Table(report_data)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, None)]))

    content.append(table)
    content.append(Spacer(1, 20))

    content.append(Paragraph("Savings Records", styles["Heading3"]))

    savings_data = [["User", "Amount", "Plan", "Date"]]

    for saving in savings:
        savings_data.append([
            saving.user.username,
            f"₦{saving.amount:,.2f}",
            saving.plan_type or "N/A",
            str(saving.created_at.date()),
        ])

    savings_table = Table(savings_data)
    savings_table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, None)]))

    content.append(savings_table)

    pdf.build(content)

    buffer.seek(0)

    filename = f"{report_type}_report_{today}.pdf"

    response = FileResponse(buffer, content_type="application/pdf")

    response["Content-Disposition"] = f'inline; filename="{filename}"'

    return response


# =====================================================
# 🔎 SEARCH ADMIN / AGENT SUPPORT
# =====================================================

def search_support(request):

    query = request.GET.get("q", "").strip()

    admins = User.objects.filter(is_staff=True, is_superuser=False)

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
            "phone": getattr(admin, "phone_number", "No phone added"),
            "role": "Admin / Agent",
        }
        for admin in admins[:10]
    ]

    return JsonResponse(results, safe=False)


# =====================================================
# 🧾 REPLACE A FLAGGED RECEIPT
# =====================================================

@login_required
def replace_receipt(request, pk):

    tx = get_object_or_404(Transaction, pk=pk, user=request.user, status="pending")

    f = request.FILES.get("screenshot")

    if request.method == "POST" and f:

        ref = request.POST.get("bank_reference", "").strip()

        try:
            check = analyze_receipt(f, ref, exclude_id=tx.pk)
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

        messages.success(request, "Receipt replaced. Waiting for verification.")

    return redirect("dashboard")
