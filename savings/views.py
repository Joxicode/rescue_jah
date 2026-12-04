# =====================================================
# IMPORTS
# =====================================================
import re
from datetime import timedelta
from .account_recovery import NOTE_TITLE, OTP_MINUTES
from decimal import Decimal, InvalidOperation
import uuid
import traceback
import os
from PIL import Image
from django.shortcuts import (
    render,
    redirect,
    get_object_or_404
)
from io import BytesIO
from reportlab.lib.pagesizes import A4
from django.http import FileResponse
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import user_passes_test
from django.db import transaction
from django.shortcuts import render, redirect

from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)

from reportlab.lib.styles import getSampleStyleSheet


from django.contrib import messages

from django.contrib.auth import (
    login,
    logout,
    authenticate,
    get_user_model
)

from django.contrib.auth.decorators import (
    login_required
)

from django.contrib.admin.views.decorators import (
    staff_member_required
)

from django.contrib.auth.decorators import (
    user_passes_test
)

from django.contrib.auth.forms import AuthenticationForm

from django.urls import reverse

from django.utils import timezone

from django.db.models import Sum, Q
from django.http import HttpResponse, JsonResponse

from django.core.cache import cache
from .receipt_check import analyze_receipt, ReceiptError

from .forms import (
    ClientSignupForm,
    AdminSignupForm,
    LoanRequestForm
)


from .models import (
    SavingsCard,
    Transaction,
    LoanRequest,
    WithdrawalRequest,
    News,
    MonthlyReport,
    Notification
)


User = get_user_model()
# =====================================================
# 👑 ONE-TIME OWNER SETUP
# =====================================================



def owner_setup(request, setup_key):
    """
    One-time owner account creation.

    The setup key comes from Render Environment Variables.
    This page becomes unusable once a superuser exists.
    """

    

    # -------------------------------------------------
    # Check setup key
    # -------------------------------------------------

    configured_key = getattr(settings, "OWNER_SETUP_KEY", "")

    if not configured_key or setup_key != configured_key:
        return render(
            request,
            "savings/owner_setup_error.html",
            {
                "message": "Invalid or expired setup link."
            },
            status=403,
        )

    # -------------------------------------------------
    # Prevent creating another owner
    # -------------------------------------------------

    if User.objects.filter(is_superuser=True).exists():
        return render(
            request,
            "savings/owner_setup_error.html",
            {
                "message": "Owner account has already been created."
            },
            status=403,
        )

    # -------------------------------------------------
    # Create owner
    # -------------------------------------------------

    if request.method == "POST":

        username = request.POST.get("username", "").strip()
        email = request.POST.get("email", "").strip()
        phone_number = request.POST.get("phone_number", "").strip()
        password = request.POST.get("password", "")
        password_confirm = request.POST.get("password_confirm", "")

        # Basic validation
        if not username:
            messages.error(request, "Username is required.")
            return render(
                request,
                "savings/owner_setup.html"
            )

        if not password:
            messages.error(request, "Password is required.")
            return render(
                request,
                "savings/owner_setup.html"
            )

        if password != password_confirm:
            messages.error(request, "Passwords do not match.")
            return render(
                request,
                "savings/owner_setup.html"
            )

        if len(password) < 8:
            messages.error(
                request,
                "Password must be at least 8 characters."
            )
            return render(
                request,
                "savings/owner_setup.html"
            )

        if User.objects.filter(username=username).exists():
            messages.error(
                request,
                "That username already exists."
            )
            return render(
                request,
                "savings/owner_setup.html"
            )

        # -------------------------------------------------
        # Create account safely
        # -------------------------------------------------

        try:
            with transaction.atomic():

                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                )

                # Your owner system checks is_superuser.
                user.role = "owner"
                user.is_superuser = True
                user.is_staff = True
                user.is_active = True

                # Your custom User model uses phone_number.
                if phone_number:
                    user.phone_number = phone_number

                user.save()

            messages.success(
                request,
                "Owner account created successfully."
            )

            return redirect("login")

        except Exception as e:

            messages.error(
                request,
                f"Could not create owner account: {e}"
            )

    return render(
        request,
        "savings/owner_setup.html"
    )


# =====================================================
# 🌍 PUBLIC PAGES
# =====================================================


def home(request):

    cards = SavingsCard.objects.filter(
        active=True
    )

    return render(
        request,
        "savings/home.html",
        {
            "cards": cards
        }
    )



def about(request):

    return render(
        request,
        "savings/about.html"
    )



def news(request):

    return render(
        request,
        "savings/news.html",
        {
            "news_list": News.objects.all()
        }
    )



def news_detail(request, pk):

    article = get_object_or_404(
        News,
        pk=pk
    )

    return render(
        request,
        "savings/news_detail.html",
        {
            "article": article
        }
    )



def contact_whatsapp(request):

    return redirect(
        "https://wa.me/2347076479800"
    )



# =====================================================
# 🔐 AUTHENTICATION SYSTEM
# =====================================================


def client_signup(request):

    if request.method == "POST":

        form = ClientSignupForm(request.POST)

        if form.is_valid():

            user = form.save(
                commit=False
            )

            user.role = "client"

            user.is_active = True

            user.is_staff = False

            user.save()


            messages.success(
                request,
                "Signup successful. Please login."
            )


            return redirect(
                "login"
            )

    else:

        form = ClientSignupForm()


    return render(
        request,
        "savings/signup.html",
        {
            "form": form
        }
    )





def admin_signup(request):

    form = AdminSignupForm(
        request.POST or None
    )


    if request.method == "POST":

        if form.is_valid():

            admin = form.save(
                commit=False
            )


            # SECURITY: WAIT FOR OWNER APPROVAL

            admin.role = "admin"
            admin.is_staff = False
            admin.is_superuser = False
            admin.is_active = False
            admin.is_verified = False

            admin.save()



            messages.success(
                request,
                "Admin registration submitted. Wait for owner verification before login."
            )


            return redirect(
                "admin_pending"
            )


    return render(
        request,
        "savings/admin_signup.html",
        {
            "form": form
        }
    )

def admin_pending(request):

    return render(
        request,
        "savings/admin_pending.html"
    )



# =====================================================
# 🔐 LOGIN
# =====================================================

def login_view(request):

    if request.user.is_authenticated:

        if request.user.is_superuser:
            return redirect("owner_dashboard")

        if request.user.role == "admin":
            return redirect("admin_dashboard")

        if request.user.role == "client":
            return redirect("dashboard")

        return redirect("home")

    form = AuthenticationForm(
        request,
        data=request.POST or None
    )

    if request.method == "POST":

        # Brute-force protection: 5 wrong passwords locks that username for 15 minutes
        _forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        _ip = _forwarded.split(",")[0].strip() or request.META.get("REMOTE_ADDR", "")
        _key = "loginfail:" + request.POST.get("username", "").strip().lower() + ":" + _ip

        if cache.get(_key, 0) >= 5:
            messages.error(
                request,
                "Too many failed attempts. Please try again in 15 minutes."
            )
            return render(request, "savings/login.html", {"form": form})

        if form.is_valid():
            cache.delete(_key)
        else:
            cache.set(_key, cache.get(_key, 0) + 1, 900)

        if form.is_valid():

            user = form.get_user()

            # OWNER
            if user.is_superuser:

                # Correct the old owner account automatically
                if user.role != "owner":
                    user.role = "owner"
                    user.save(update_fields=["role"])

                login(request, user)

                messages.success(
                    request,
                    "Welcome Owner."
                )

                return redirect("owner_dashboard")

            # ADMIN
            if user.role == "admin":

                if not user.is_active:
                    messages.warning(
                        request,
                        "Your admin account is currently inactive."
                    )
                    return redirect("login")

                if not user.is_staff:
                    messages.warning(
                        request,
                        "Your admin account does not have admin access."
                    )
                    return redirect("login")

                login(request, user)

                messages.success(
                    request,
                    "Welcome Admin."
                )

                return redirect("admin_dashboard")

            # CLIENT
            if user.role == "client":

                if not user.is_active:
                    messages.error(
                        request,
                        "Your account is currently inactive."
                    )
                    return redirect("login")

                login(request, user)

                return redirect("dashboard")

            messages.error(
                request,
                "Your account does not have a valid role."
            )

            return redirect("login")

    return render(
        request,
        "savings/login.html",
        {"form": form}
    )

@login_required
def logout_view(request):

    logout(request)

    return redirect(
        "login"
    )





# =====================================================
# 📊 CLIENT DASHBOARD
# =====================================================

from decimal import Decimal
from django.db.models import Sum
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.utils import timezone
# =====================================================
# 📊 CLIENT DASHBOARD
# =====================================================

from decimal import Decimal
from calendar import monthrange

from django.db.models import Sum
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.utils import timezone



@login_required
def dashboard(request):

    user = request.user


    # ==========================
    # TRANSACTIONS
    # ==========================

    transactions = (
        Transaction.objects
        .filter(user=user)
        .select_related("card")
        .order_by("-created_at")
    )


    savings_transactions = transactions.filter(
        txn_type="saving"
    )


    withdrawal_transactions = (
        WithdrawalRequest.objects
        .filter(user=user)
        .order_by("-created_at")
    )


    loan_transactions = (
        LoanRequest.objects
        .filter(user=user)
        .order_by("-created_at")
    )



    # ==========================
    # NOTIFICATIONS
    # ==========================

    notifications = (
        Notification.objects
        .filter(user=user)
        .order_by("-created_at")
    )


    unread_notifications = notifications.filter(
        is_read=False
    ).count()

    latest_payout = (
    Transaction.objects.filter(
        user=user,
        txn_type="saving",
        status="paid"
    )
    .order_by("-approved_at")
    .first()
    )



    # ==========================
    # APPROVED SAVINGS
    # ==========================

    approved_savings = savings_transactions.filter(
        status="approved"
    )


    total_savings = (
        approved_savings
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )



# ==========================
# PLAN TOTALS
# ==========================

    daily_saved = (
    approved_savings.filter(
        plan_type="daily"
    ).aggregate(
        total=Sum("amount")
    )["total"]
    or Decimal("0.00")
    )

    weekly_saved = (
    approved_savings.filter(
        plan_type="weekly"
    ).aggregate(
        total=Sum("amount")
    )["total"]
    or Decimal("0.00")
    )

    monthly_saved = (
    approved_savings.filter(
        plan_type="monthly"
    ).aggregate(
        total=Sum("amount")
    )["total"]
    or Decimal("0.00")
    )

    withdraw_transactions = Transaction.objects.filter(
    user=user,
    txn_type="withdraw",
    status="approved"
    )

    daily_withdrawn = (
    withdraw_transactions.filter(
        plan_type="daily"
    ).aggregate(
        total=Sum("amount")
    )["total"]
    or Decimal("0.00")
    )

    weekly_withdrawn = (
    withdraw_transactions.filter(
        plan_type="weekly"
    ).aggregate(
        total=Sum("amount")
    )["total"]
    or Decimal("0.00")
    )

    monthly_withdrawn = (
    withdraw_transactions.filter(
        plan_type="monthly"
    ).aggregate(
        total=Sum("amount")
    )["total"]
    or Decimal("0.00")
    )

    daily_savings = daily_saved - daily_withdrawn
    weekly_savings = weekly_saved - weekly_withdrawn
    monthly_savings = monthly_saved - monthly_withdrawn

    # Prevent negative values
    daily_savings = max(daily_savings, Decimal("0.00"))
    weekly_savings = max(weekly_savings, Decimal("0.00"))
    monthly_savings = max(monthly_savings, Decimal("0.00"))




    # ==========================
    # WITHDRAWALS
    # ==========================

    approved_withdrawals = withdrawal_transactions.filter(
        status__in=[
            "approved",
            "paid"
        ]
    )


    total_withdrawals = (
        approved_withdrawals
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


    total_withdrawn = total_withdrawals




    # ==========================
    # LOANS
    # ==========================

    approved_loans = loan_transactions.filter(
        status="approved"
    )


    total_loans = (
        approved_loans
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


    total_borrowed = total_loans




        # ==========================
    # COMMISSION
    # ==========================

    total_commission = (
        approved_savings
        .aggregate(
            total=Sum("commission")
        )["total"]
        or Decimal("0.00")
    )




    # ==========================
    # WALLET BALANCE
    # ==========================

    wallet_balance = (

        total_savings

        +

        total_loans

        -

        total_withdrawals

        -

        total_commission

    )




    # ==========================
    # SAVINGS REMINDERS
    # ==========================

    reminders = []


    read_reminders = request.session.get(
        "read_reminders",
        []
    )


    for tx in savings_transactions:


        if str(tx.id) in read_reminders:
            continue



        plan = tx.plan_type


        if not plan and tx.card:
            plan = tx.card.frequency



        if tx.status == "approved":


            reminders.append({

                "id": tx.id,

                "message":
                f"Your {plan} savings of ₦{tx.amount} is active."

            })


        elif tx.status == "pending":


            reminders.append({

                "id": tx.id,

                "message":
                f"Your {plan} savings payment of ₦{tx.amount} is waiting for approval."

            })





       # ==========================
    # DURATION DISPLAY
    # ==========================

    for tx in savings_transactions:

        plan = (
            tx.plan_type or ""
        ).lower()

        if plan == "daily":

            duration = tx.days or 1

            tx.duration_display = (
                f"{duration} Day"
                f"{'s' if duration != 1 else ''}"
            )

        elif plan == "weekly":

            duration = tx.weeks or 1

            tx.duration_display = (
                f"{duration} Week"
                f"{'s' if duration != 1 else ''}"
            )

        elif plan == "monthly":

            duration = tx.months or 1

            tx.duration_display = (
                f"{duration} Month"
                f"{'s' if duration != 1 else ''}"
            )

        else:

            tx.duration_display = "-"



    # ==========================
    # MONTHLY PROGRESS
    # ==========================

    today = timezone.now().date()

    days_in_month = monthrange(
        today.year,
        today.month
    )[1]

    daily_verified = approved_savings.filter(

        plan_type="daily",

        created_at__year=today.year,

        created_at__month=today.month

    )

    saved_days = daily_verified.count()

    progress = 0

    if days_in_month:

        progress = int(
            (saved_days / days_in_month) * 100
        )

    if progress >= 100:

        monthly_status = "Completed"

    elif progress >= 70:

        monthly_status = "Active"

    else:

        monthly_status = "Behind"

    weekly_total = approved_savings.filter(

        plan_type="weekly",

        created_at__year=today.year,

        created_at__month=today.month

    ).count()

    weekly_progress = min(
        int((weekly_total / 5) * 100),
        100
    )

    monthly_total = approved_savings.filter(

        plan_type="monthly",

        created_at__year=today.year,

        created_at__month=today.month

    ).count()

    monthly_plan_progress = min(
        monthly_total * 100,
        100
    )



    # ==========================
    # RETURN PAGE
    # ==========================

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

        "daily_savings": daily_savings,

        "weekly_savings": weekly_savings,

        "monthly_savings": monthly_savings,


        "total_withdrawals": total_withdrawals,

        "total_withdrawn": total_withdrawn,


        "total_loans": total_loans,

        "total_borrowed": total_borrowed,


        "total_commission": total_commission,


        "reminders": reminders,

        "reminder_count": len(reminders),

    }


    return render(
        request,
        "savings/dashboard_user.html",
        context
    )


# =====================================================
# MARK NOTIFICATIONS AS READ
# =====================================================


@login_required
def mark_notifications_read(request):

    unread_notifications = Notification.objects.filter(

        user=request.user,

        is_read=False

    )


    if unread_notifications.exists():

        unread_notifications.update(
            is_read=True
        )


    return redirect(
        request.META.get(
            "HTTP_REFERER",
            "dashboard"
        )
    )



# =====================================================
# MARK SAVINGS REMINDERS AS READ
# =====================================================


@login_required
def mark_reminders_read(request):


    reminder_ids = list(

        Transaction.objects.filter(

            user=request.user,

            txn_type="saving"

        ).values_list(

            "id",

            flat=True

        )

    )



    existing_read = set(

        request.session.get(
            "read_reminders",
            []
        )

    )



    for reminder_id in reminder_ids:

        existing_read.add(
            str(reminder_id)
        )



    request.session["read_reminders"] = list(
        existing_read
    )


    request.session.modified = True



    return redirect(

        request.META.get(
            "HTTP_REFERER",
            "dashboard"
        )

    )
# =====================================================
# 💰 SAVINGS SYSTEM
# =====================================================


@login_required
def create_savings_plan(request):

    if request.method != "POST":

        return redirect(
            "dashboard"
        )


    name = request.POST.get(
        "name",
        ""
    )


    amount = request.POST.get(
        "amount",
        "0"
    )


    frequency = request.POST.get(
        "frequency",
        ""
    )


    try:

        amount = Decimal(amount)


    except:

        amount = Decimal("0.00")



    SavingsCard.objects.create(

        name=name,

        amount=amount,

        frequency=frequency,

        active=True

    )


    messages.success(

        request,

        "Savings plan created successfully."

    )


    return redirect(
        "dashboard"
    )





# =====================================================
# START SAVING
# =====================================================


# =====================================================
# 💰 START SAVING
# =====================================================

@login_required
def start_saving(request, card_id):

    card = get_object_or_404(
        SavingsCard,
        id=card_id
    )

    if request.method == "POST":

        # ==========================================
        # GET CLIENT INPUT
        # ==========================================

        amount = request.POST.get(
            "amount"
        )

        screenshot = request.FILES.get(
            "screenshot"
        )

        # ==========================================
        # CHECK RECEIPT SCREENSHOT
        # ==========================================

        if not screenshot:

            messages.error(
                request,
                "Please upload payment receipt screenshot."
            )

            return redirect(
                "start_saving",
                card_id=card.id
            )

        # ==========================================
        # CHECK AMOUNT
        # ==========================================

        try:

            amount = Decimal(amount)

        except:

            messages.error(
                request,
                "Invalid amount entered."
            )

            return redirect(
                "start_saving",
                card_id=card.id
            )

        # ==========================================
        # VERIFY PLAN AMOUNT
        # ==========================================

        if amount != card.amount:

            messages.error(
                request,
                (
                    f"Wrong amount. "
                    f"This plan requires "
                    f"₦{card.amount:,.2f}"
                )
            )

            return redirect(
                "start_saving",
                card_id=card.id
            )

        # ==========================================
        # CALCULATE COMMISSION
        # ==========================================

        if card.frequency == "daily":

            commission = (
                amount *
                Decimal("0.0322")
            ).quantize(
                Decimal("0.01")
            )

        elif card.frequency == "weekly":

            commission = (
                amount *
                Decimal("0.04")
            ).quantize(
                Decimal("0.01")
            )

        elif card.frequency == "monthly":

            commission = (
                amount *
                Decimal("0.05")
            ).quantize(
                Decimal("0.01")
            )

        else:

            commission = Decimal("0.00")

        # ==========================================
        # CREATE SAVINGS TRANSACTION
        # ==========================================

        bank_reference = request.POST.get("bank_reference", "").strip()

        try:
            check = analyze_receipt(screenshot, bank_reference)
        except ReceiptError as e:
            messages.error(request, str(e))
            return redirect("start_saving", card_id=card.id)

        if check["hard"]:
            messages.error(
                request,
                " ".join(check["hard"]) + " Upload your own real receipt."
            )
            return redirect("start_saving", card_id=card.id)

        transaction = Transaction.objects.create(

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

            reference=str(
                uuid.uuid4()
            ),

            notes=(
                f"Savings plan: {card.name}"
            )

        )

        messages.success(
            request,
            "Payment submitted successfully. Waiting for approval."
        )

        return redirect(

            reverse(
                "payment_process"
            )

            + f"?txn={transaction.reference}"

        )

    return render(

        request,

        "savings/start_saving.html",

        {
            "card": card
        }

    )


# =====================================================
# 💳 PAYMENT PROCESS
# =====================================================


@login_required
def payment_process(request):

    txn = Transaction.objects.filter(

        reference=request.GET.get("txn")

    ).first()



    if request.method == "POST" and txn:


        txn.status = "pending"

        txn.save()



        messages.success(
            request,
            "Payment submitted successfully."
        )


        return redirect(
            "dashboard"
        )



    return render(
        request,
        "savings/payment_process.html",
        {
            "txn": txn
        }
    )





# =====================================================
# 💸 WITHDRAW REQUEST FROM SAVINGS CARD
# =====================================================


@login_required
def request_pay(request, card_id):

    card = get_object_or_404(
        SavingsCard,
        id=card_id
    )


    if request.method == "POST":


        WithdrawalRequest.objects.create(

            user=request.user,

            card=card,

            amount=card.amount,

            status="pending"

        )



        Transaction.objects.create(

            user=request.user,

            txn_type="withdraw",

            amount=card.amount,

            status="pending",

            reference=str(uuid.uuid4()),

            notes=f"Withdrawal from {card.name}"

        )


        messages.success(
            request,
            "Withdrawal request submitted."
        )


        return redirect(
            "dashboard"
        )



    return render(
        request,
        "savings/request_pay.html",
        {
            "card": card
        }
    )





# =====================================================
# 🏦 LOAN REQUEST
# =====================================================


@login_required
def request_loan(request):

    form = LoanRequestForm(
        request.POST or None
    )



    if request.method == "POST":


        if form.is_valid():

            loan = form.save(
                commit=False
            )


            loan.user = request.user

            loan.status = "pending"

            loan.save()



            Transaction.objects.create(

                user=request.user,

                txn_type="loan",

                amount=loan.amount,

                status="pending",

                reference=str(uuid.uuid4()),

                notes="Loan request"

            )



            messages.success(
                request,
                "Loan request submitted."
            )


            return redirect(
                "dashboard"
            )



    return render(
        request,
        "savings/request_loan.html",
        {
            "form": form
        }
    )





# =====================================================
# 🔐 ADMIN DASHBOARD
# =====================================================
# =====================================================
# 📊 ADMIN DASHBOARD
# =====================================================


@staff_member_required
def admin_dashboard(request):

    today = timezone.now().date()



    # ==================================================
    # CLIENT USERS
    # ==================================================

    users = list(
        User.objects.filter(
            is_staff=False,
            is_superuser=False
        )
    )



    # ==================================================
    # RECORDS
    # ==================================================

    transactions = (
        Transaction.objects
        .select_related(
            "user",
            "card"
        )
        .order_by(
            "-created_at"
        )
    )


    savings = transactions.filter(
        txn_type="saving"
    )



    withdrawals = (
        WithdrawalRequest.objects
        .select_related(
            "user"
        )
        .order_by(
            "-created_at"
        )
    )



    loans = (
        LoanRequest.objects
        .select_related(
            "user"
        )
        .order_by(
            "-created_at"
        )
    )



    active_clients_today = 0



    # ==================================================
    # BUILD USER RECORDS
    # ==================================================

    for user in users:

        # -----------------------------
        # SAVINGS
        # -----------------------------

        user_savings = list(
            savings.filter(
                user=user
            )
        )

        for s in user_savings:

            plan = ""

            if s.plan_type:

                plan = s.plan_type.lower()

            elif s.card:

                plan = (
                    s.card.frequency
                    or ""
                ).lower()

            if plan == "daily":

                duration = s.days or 1

                s.duration_display = (
                    f"{duration} Day"
                    f"{'s' if duration != 1 else ''}"
                )

            elif plan == "weekly":

                duration = s.weeks or 1

                s.duration_display = (
                    f"{duration} Week"
                    f"{'s' if duration != 1 else ''}"
                )

            elif plan == "monthly":

                duration = s.months or 1

                s.duration_display = (
                    f"{duration} Month"
                    f"{'s' if duration != 1 else ''}"
                )

            else:

                s.duration_display = "-"

        user.savings_records = user_savings


        # -----------------------------
        # WITHDRAWALS
        # -----------------------------

        user.withdrawal_records = list(
            withdrawals.filter(
                user=user
            )
        )


        # -----------------------------
        # LOANS
        # -----------------------------

        user.loan_records = list(
            loans.filter(
                user=user
            )
        )


        # ==================================================
        # USER ACTIVITY
        # ==================================================

        latest_activity = None

        latest_type = ""

        latest_status = ""

        pending_actions = 0

        activity_notifications = []


        # -----------------------------
        # Latest Savings
        # -----------------------------

        latest_saving = max(
            user.savings_records,
            key=lambda x: x.created_at,
            default=None
        )

        if latest_saving:

            latest_activity = (
                latest_saving.created_at
            )

            latest_type = "Savings"

            latest_status = (
                latest_saving.status
            )

            if latest_saving.status.lower() == "pending":

                pending_actions += 1

                activity_notifications.append(
                    "💰 Savings awaiting approval"
                )


        # -----------------------------
        # Latest Withdrawal
        # -----------------------------

        latest_withdrawal = max(
            user.withdrawal_records,
            key=lambda x: x.created_at,
            default=None
        )

        if latest_withdrawal:

            if (
                latest_activity is None
                or latest_withdrawal.created_at > latest_activity
            ):

                latest_activity = (
                    latest_withdrawal.created_at
                )

                latest_type = "Withdrawal"

                latest_status = (
                    latest_withdrawal.status
                )

            if latest_withdrawal.status.lower() == "pending":

                pending_actions += 1

                activity_notifications.append(
                    "💸 Withdrawal awaiting approval"
                )


        # -----------------------------
        # Latest Loan
        # -----------------------------

        latest_loan = max(
            user.loan_records,
            key=lambda x: x.created_at,
            default=None
        )

        if latest_loan:

            if (
                latest_activity is None
                or latest_loan.created_at > latest_activity
            ):

                latest_activity = (
                    latest_loan.created_at
                )

                latest_type = "Loan"

                latest_status = (
                    latest_loan.status
                )

            if latest_loan.status.lower() == "pending":

                pending_actions += 1

                activity_notifications.append(
                    "🏦 Loan awaiting approval"
                )


        user.latest_activity = latest_type

        user.latest_activity_time = latest_activity

        user.latest_activity_status = latest_status

        user.pending_actions = pending_actions

        user.activity_notifications = activity_notifications

        user.active_today = (
            latest_activity is not None
            and latest_activity.date() == today
        )

        if user.active_today:

            active_clients_today += 1
                # ==================================================
    # SORT CLIENTS
    # ==================================================

    users.sort(
        key=lambda u: (
            -u.pending_actions,

            not u.active_today,

            -(
                u.latest_activity_time.timestamp()
                if u.latest_activity_time
                else 0
            )
        )
    )


    total_users = len(users)





    # ==================================================
    # NOTIFICATIONS
    # ==================================================

    notifications = Notification.objects.order_by(
        "-created_at"
    )


    unread_notifications = Notification.objects.filter(
        is_read=False
    ).count()





    # ==================================================
    # FINANCIAL TOTALS
    # ==================================================


    total_savings = (
        savings.filter(
            status="approved"
        )
        .aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )



    total_withdrawals = (
        withdrawals.filter(
            status__in=[
                "approved",
                "paid"
            ]
        )
        .aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )



    total_loans = (
        loans.filter(
            status="approved"
        )
        .aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )





       # ==================================================
    # TOTAL COMMISSION
    # ==================================================

    total_commission = (
        savings.filter(
            status="approved"
        ).aggregate(
            total=Sum("commission")
        )["total"]
        or Decimal("0.00")
    )
    # ==================================================
    # TOTAL BALANCE
    # ==================================================

    total_balance = (

        total_savings

        +

        total_loans

        -

        total_withdrawals

        -

        total_commission

    )






    # ==================================================
    # PENDING COUNTERS
    # ==================================================

    pending_savings_count = savings.filter(
        status__iexact="pending"
    ).count()



    pending_withdrawals_count = withdrawals.filter(
        status__iexact="pending"
    ).count()



    pending_loans_count = loans.filter(
        status__iexact="pending"
    ).count()





    # ==================================================
    # TODAY'S ACTIVITY
    # ==================================================

    today_savings = savings.filter(
        created_at__date=today
    ).count()



    today_withdrawals = withdrawals.filter(
        created_at__date=today
    ).count()



    today_loans = loans.filter(
        created_at__date=today
    ).count()





    # ==================================================
    # TRANSACTION COUNTS
    # ==================================================

    total_transactions = transactions.count()



    approved_transactions = transactions.filter(
        status__iexact="approved"
    ).count()



    pending_transactions = transactions.filter(
        status__iexact="pending"
    ).count()



    rejected_transactions = transactions.filter(
        status__iexact="rejected"
    ).count()




    total_savings_plans = SavingsCard.objects.filter(
        active=True
    ).count()
    # ==================================================
    # RENDER
    # ==================================================

    return render(

        request,

        "savings/admin_dashboard.html",

        {


            "users": users,


            "transactions": transactions,

            "savings": savings,

            "withdrawals": withdrawals,

            "loans": loans,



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

        }

    )





# =====================================================
# ✅ ADMIN VERIFY SAVINGS PAYMENT
# =====================================================


@staff_member_required
def admin_verify_transaction(request, pk):

    tx = get_object_or_404(

        Transaction,

        id=pk,

        txn_type="saving"

    )

    if tx.status.lower() == "approved":

        messages.info(

            request,

            "This payment has already been approved."

        )

        return redirect(
            "admin_dashboard"
        )

    user = tx.user

    # ===========================================
    # CALCULATE COMMISSION
    # ===========================================

    plan = ""

    if tx.plan_type:

        plan = tx.plan_type.lower()

    elif tx.card:

        plan = (
            tx.card.frequency
            or ""
        ).lower()

    if plan == "daily":

        commission = (
            tx.amount *
            Decimal("0.0322")
        ).quantize(
            Decimal("0.01")
        )

    elif plan == "weekly":

        commission = (
            tx.amount *
            Decimal("0.04")
        ).quantize(
            Decimal("0.01")
        )

    elif plan == "monthly":

        commission = (
            tx.amount *
            Decimal("0.05")
        ).quantize(
            Decimal("0.01")
        )

    else:

        commission = Decimal("0.00")

    # ===========================================
    # UPDATE TRANSACTION
    # ===========================================

    tx.commission = commission

    tx.status = "approved"

    tx.is_verified = True

    tx.approved_by = request.user

    tx.approved_at = timezone.now()

    tx.save()

    # ===========================================
    # CREDIT USER WALLET
    # ===========================================

    net_amount = tx.amount - commission

    user.wallet_balance = (

        user.wallet_balance
        or Decimal("0.00")

    ) + net_amount

    user.save()

    # ===========================================
    # CREATE NOTIFICATION
    # ===========================================

    Notification.objects.create(

        user=user,

        title="✅ Savings Approved",

        message=(

            f"Your savings payment of "
            f"₦{tx.amount:,.2f} "
            f"has been approved.\n\n"
            f"Commission Deducted: ₦{commission:,.2f}\n"
            f"Wallet Credited: ₦{net_amount:,.2f}"

        )

    )

    messages.success(

        request,

        "Savings approved successfully."

    )

    return redirect(
        "admin_dashboard"
    )




# =====================================================
# ❌ REJECT SAVINGS
# =====================================================


@staff_member_required
def admin_reject_transaction(request, pk):


    tx = get_object_or_404(

        Transaction,

        id=pk,

        txn_type="saving"

    )



    if tx.status.lower() != "rejected":


        tx.status = "rejected"

        tx.save()



        Notification.objects.create(

            user=tx.user,

            title="❌ Savings Rejected",

            message="Your savings payment was rejected."

        )



    messages.warning(

        request,

        "Savings rejected."

    )



    return redirect(
        "admin_dashboard"
    )







# =====================================================
# 🗑 DELETE SAVINGS RECORD
# =====================================================


@staff_member_required
def admin_delete_transaction(request, pk):


    tx = get_object_or_404(

        Transaction,

        id=pk,

        txn_type="saving"

    )



    tx.delete()



    messages.success(

        request,

        "Savings record deleted successfully."

    )



    return redirect(
        "admin_dashboard"
    )

    # =====================================================
# 👑 OWNER SYSTEM
# =====================================================


def is_owner(user):

    return (
        user.is_authenticated
        and user.is_superuser
    )





# =====================================================
# OWNER LOGIN
# =====================================================


"""def owner_login(request):

    if request.method == "POST":


        username = request.POST.get(
            "username"
        )

        password = request.POST.get(
            "password"
        )


        user = authenticate(
            request,
            username=username,
            password=password
        )



        if user and user.is_superuser:


            login(
                request,
                user
            )


            messages.success(
                request,
                "Welcome Owner"
            )


            return redirect(
                "owner_dashboard"
            )


        messages.error(
            request,
            "Invalid owner login."
        )



    return render(
        request,
        "savings/owner_login.html"
    )
"""




def owner_logout(request):

    logout(request)


    return redirect(
        "login"
    )

# =====================================================
# 👑 OWNER DASHBOARD
# =====================================================
@login_required
@user_passes_test(is_owner)
def owner_dashboard(request):

    today = timezone.now().date()


    # ==================================================
    # USERS
    # ==================================================

    users = list(
        User.objects.all()
    )


    pending_admins = User.objects.filter(
        role="admin",
        is_active=False
    )


    # ==================================================
    # TRANSACTIONS
    # ==================================================

    transactions = (
        Transaction.objects
        .select_related(
            "user",
            "card"
        )
        .order_by("-created_at")
    )


    savings = transactions.filter(
        txn_type="saving"
    )



    # ==================================================
    # LOANS
    # ==================================================

    loans = (
        LoanRequest.objects
        .select_related("user")
        .order_by("-created_at")
    )



    # ==================================================
    # WITHDRAWALS
    # ==================================================

    withdrawals = (
        WithdrawalRequest.objects
        .select_related("user")
        .order_by("-created_at")
    )



    # ==================================================
    # CLIENT RECORDS
    # ==================================================

    active_clients_today = 0


    for user in users:


        user.savings = list(
            savings.filter(
                user=user
            )
        )


                # ==================================================
        # SAVINGS DURATION DISPLAY
        # ==================================================

        for saving in user.savings:

            plan = ""

            if saving.plan_type:

                plan = saving.plan_type.lower()

            elif saving.card and saving.card.frequency:

                plan = saving.card.frequency.lower()

            if plan == "daily":

                duration = saving.days or 1

                saving.duration_display = (
                    f"{duration} Day"
                    f"{'s' if duration != 1 else ''}"
                )

            elif plan == "weekly":

                duration = saving.weeks or 1

                saving.duration_display = (
                    f"{duration} Week"
                    f"{'s' if duration != 1 else ''}"
                )

            elif plan == "monthly":

                duration = saving.months or 1

                saving.duration_display = (
                    f"{duration} Month"
                    f"{'s' if duration != 1 else ''}"
                )

            else:

                saving.duration_display = "N/A"

        user.loans = list(
            loans.filter(
                user=user
            )
        )

        user.withdrawals = list(
            withdrawals.filter(
                user=user
            )
        )

        latest_time = None

        latest_type = ""

        latest_status = ""

        pending_actions = 0

        latest_saving = (
            Transaction.objects
            .filter(
                user=user,
                txn_type="saving"
            )
            .order_by("-created_at")
            .first()
        )

        if latest_saving:

            latest_time = latest_saving.created_at

            latest_type = "Savings"

            latest_status = latest_saving.status

            if latest_saving.status.lower() == "pending":

                pending_actions += 1

        latest_withdrawal = (
            WithdrawalRequest.objects
            .filter(
                user=user
            )
            .order_by("-created_at")
            .first()
        )

        if latest_withdrawal:

            if (
                latest_time is None
                or latest_withdrawal.created_at > latest_time
            ):

                latest_time = latest_withdrawal.created_at

                latest_type = "Withdrawal"

                latest_status = latest_withdrawal.status

            if latest_withdrawal.status.lower() == "pending":

                pending_actions += 1

        latest_loan = (
            LoanRequest.objects
            .filter(
                user=user
            )
            .order_by("-created_at")
            .first()
        )

        if latest_loan:

            if (
                latest_time is None
                or latest_loan.created_at > latest_time
            ):

                latest_time = latest_loan.created_at

                latest_type = "Loan"

                latest_status = latest_loan.status

            if latest_loan.status.lower() == "pending":

                pending_actions += 1

        user.latest_activity = latest_type

        user.latest_activity_time = latest_time

        user.latest_activity_status = latest_status

        user.pending_actions = pending_actions

        user.active_today = (
            latest_time is not None
            and latest_time.date() == today
        )

        if user.active_today:

            active_clients_today += 1
    # ==================================================
    # SORT CLIENTS
    # ==================================================

    users.sort(
        key=lambda u: (
            not u.active_today,
            -u.pending_actions,
            -(
                u.latest_activity_time.timestamp()
                if u.latest_activity_time
                else 0
            )
        )
    )



    # ==================================================
    # NOTIFICATIONS
    # ==================================================

    notifications = (
        Notification.objects
        .order_by("-created_at")
    )


    admin_notifications = notifications.filter(
        user__role="admin"
    )


    client_notifications = notifications.filter(
        user__role="client"
    )


    unread_notifications = notifications.filter(
        is_read=False
    ).count()



    # ==================================================
    # TOTALS
    # ==================================================

    total_clients = User.objects.filter(
        role="client"
    ).count()


    total_admins = User.objects.filter(
        role="admin"
    ).count()



    total_savings = (
        savings.filter(status="approved")
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


    total_loans = (
        loans.filter(status="approved")
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


    total_withdrawals = (
        withdrawals.filter(
            status__in=[
                "approved",
                "paid"
            ]
        )
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


    total_commission = (
        savings.filter(status="approved")
        .aggregate(total=Sum("commission"))["total"]
        or Decimal("0.00")
    )


    total_balance = (
        total_savings
        +
        total_loans
        -
        total_withdrawals
        -
        total_commission
    )


    total_payout = (
        total_loans
        +
        total_withdrawals
    )



    today_savings = savings.filter(
        created_at__date=today
    ).count()


    today_withdrawals = withdrawals.filter(
        created_at__date=today
    ).count()


    today_loans = loans.filter(
        created_at__date=today
    ).count()



    total_transactions = transactions.count()


    approved_transactions = transactions.filter(
        status="approved"
    ).count()


    pending_transactions = transactions.filter(
        status="pending"
    ).count()


    rejected_transactions = transactions.filter(
        status="rejected"
    ).count()



    total_savings_plans = SavingsCard.objects.filter(
        active=True
    ).count()

    # Password reset codes (shown only when the SMS could not be sent)
    reset_requests = []
    seen = set()
    for n in Notification.objects.filter(title=NOTE_TITLE).order_by("-created_at"):
        if n.message in seen:
            continue
        seen.add(n.message)
        m = re.search(r"code: (\d{6})", n.message)
        n.code = m.group(1) if m else ""
        n.expired = timezone.now() > n.created_at + timedelta(minutes=OTP_MINUTES)
        reset_requests.append(n)

    context = {

        "users": users,

        "reset_requests": reset_requests,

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


    return render(
        request,
        "savings/owner_dashboard.html",
        context
    )
# =====================================================
# 👑 OWNER APPROVE SAVING
# =====================================================


@login_required
@user_passes_test(is_owner)
def approve_saving(request, id):

    saving = get_object_or_404(

        Transaction,

        id=id,

        txn_type="saving"

    )

    # ==========================================
    # ALREADY APPROVED?
    # ==========================================

    if saving.status.lower() == "approved":

        messages.info(

            request,

            "Already approved."

        )

        return redirect(

            "owner_dashboard"

        )

    user = saving.user

    # ==========================================
    # CALCULATE COMMISSION
    # ==========================================

    plan = (

        saving.plan_type

        or

        ""

    ).lower()

    if plan == "daily":

        commission = (

            saving.amount *

            Decimal("0.0322")

        ).quantize(

            Decimal("0.01")

        )

    elif plan == "weekly":

        commission = (

            saving.amount *

            Decimal("0.04")

        ).quantize(

            Decimal("0.01")

        )

    elif plan == "monthly":

        commission = (

            saving.amount *

            Decimal("0.05")

        ).quantize(

            Decimal("0.01")

        )

    else:

        commission = Decimal("0.00")

    # ==========================================
    # UPDATE SAVING
    # ==========================================

    saving.commission = commission

    saving.status = "approved"

    saving.is_verified = True

    saving.approved_by = request.user

    saving.approved_at = timezone.now()

    saving.save()

    # ==========================================
    # CREDIT USER WALLET
    # ==========================================

    net_amount = (

        saving.amount

        -

        commission

    )

    user.wallet_balance = (

        user.wallet_balance

        or Decimal("0.00")

    ) + net_amount

    user.save()

    # ==========================================
    # NOTIFICATION
    # ==========================================

    Notification.objects.create(

        user=user,

        title="✅ Payment Verified",

        message=(

            f"Your savings payment of "

            f"₦{saving.amount:,.2f} "

            f"has been approved.\n\n"

            f"Commission Deducted: ₦{commission:,.2f}\n"

            f"Wallet Credited: ₦{net_amount:,.2f}"

        )

    )

    messages.success(

        request,

        "Savings approved successfully."

    )

    return redirect(

        "owner_dashboard"

    )






# =====================================================
# OWNER PAYOUT SAVING
# =====================================================

@login_required
@user_passes_test(is_owner)
def delete_saving(request, id):

    saving = get_object_or_404(
        Transaction,
        id=id,
        txn_type="saving"
    )

    user_name = saving.user.username
    amount = saving.amount

    # ==========================================
    # DELETE SAVING RECORD
    # ==========================================

    saving.delete()

    # ==========================================
    # OWNER MESSAGE
    # ==========================================

    messages.success(
        request,
        f"Savings record of ₦{amount:,.2f} for {user_name} was deleted successfully."
    )

    return redirect("owner_dashboard")
# =====================================================
# OWNER REJECT SAVING
# =====================================================


@login_required
@user_passes_test(is_owner)
def reject_saving(request, id):


    saving = get_object_or_404(

        Transaction,

        id=id,

        txn_type="saving"

    )



    saving.status = "rejected"


    saving.save()




    Notification.objects.create(

        user=saving.user,

        title="❌ Deposit Rejected",

        message="Your savings deposit was rejected."

    )



    messages.warning(

        request,

        "Savings rejected."

    )



    return redirect(

        "owner_dashboard"

    )
@login_required
@user_passes_test(is_owner)
def approve_admin(request, user_id):

    admin = get_object_or_404(
        User,
        id=user_id,
        role="admin"
    )


    admin.is_staff = True

    admin.is_active = True

    admin.save()



    Notification.objects.create(
        user=admin,
        title="Admin Account Approved",
        message=(
            "Your admin account has been verified. "
            "You can now login."
        )
    )


    messages.success(
        request,
        "Admin verified successfully."
    )


    return redirect(
        "owner_dashboard"
    )

# =====================================================
# OWNER CREDIT CLIENT
# =====================================================


@login_required
@user_passes_test(is_owner)
def owner_pay_client(request, user_id):


    user = get_object_or_404(
        User,
        id=user_id
    )



    if request.method == "POST":


        amount = Decimal(
            request.POST.get(
                "amount",
                "0"
            )
        )



        user.wallet_balance = (

            user.wallet_balance
            or Decimal("0.00")

        ) + amount



        user.save()



        Transaction.objects.create(

            user=user,

            txn_type="owner_credit",

            amount=amount,

            status="approved",

            reference=str(uuid.uuid4()),

            notes="Owner credit"

        )



        messages.success(
            request,
            "Client credited."
        )


        return redirect(
            "owner_dashboard"
        )



    return render(
        request,
        "savings/owner_pay_client.html",
        {
            "user": user
        }
    )





# =====================================================
# OWNER CREDIT ADMIN
# =====================================================


@login_required
@user_passes_test(is_owner)
def owner_pay_admin(request, user_id):


    user = get_object_or_404(
        User,
        id=user_id
    )


    if request.method == "POST":


        amount = Decimal(
            request.POST.get(
                "amount",
                "0"
            )
        )



        user.wallet_balance = (

            user.wallet_balance
            or Decimal("0.00")

        ) + amount



        user.save()



        Transaction.objects.create(

            user=user,

            txn_type="owner_admin_pay",

            amount=amount,

            status="approved",

            reference=str(uuid.uuid4()),

            notes="Owner payment to admin"

        )



        return redirect(
            "owner_dashboard"
        )


    return render(
        request,
        "savings/owner_pay_admin.html",
        {
            "user": user
        }
    )





# =====================================================
# OWNER SEND NOTIFICATION
# =====================================================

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
            messages.error(
                request,
                "Please choose who should receive the notification."
            )
            return redirect("owner_dashboard")

        if not text:
            messages.error(request, "Please write a message.")
            return redirect("owner_dashboard")

        recipients = User.objects.filter(
            role__in=roles,
            is_active=True
        )

        Notification.objects.bulk_create([
            Notification(
                user=person,
                title="📢 Owner Notice",
                message=text
            )
            for person in recipients
        ])

        messages.success(
            request,
            f"Notification sent to {recipients.count()} user(s)."
        )

        return redirect("owner_dashboard")

    return render(
        request,
        "savings/owner_notify.html"
    )

# =====================================================
# 💸 WITHDRAWAL SYSTEM
# =====================================================


from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.db.models import Sum

@login_required
def withdraw_view(request):

    if request.method != "POST":
        return redirect("dashboard")

    user = request.user

    # ==========================
    # GET AMOUNT
    # ==========================

    try:
        amount = Decimal(request.POST.get("amount"))

    except (InvalidOperation, TypeError):

        messages.error(
            request,
            "Invalid amount."
        )

        return redirect("dashboard")

    if amount <= 0:

        messages.error(
            request,
            "Amount must be greater than zero."
        )

        return redirect("dashboard")

    # ==========================
    # WITHDRAWAL TYPE
    # ==========================

    withdrawal_type = request.POST.get(
        "withdrawal_type"
    )

    if withdrawal_type not in [
        "daily",
        "weekly",
        "monthly"
    ]:

        messages.error(
            request,
            "Please select a withdrawal type."
        )

        return redirect("dashboard")

    # ==========================
    # TOTAL SAVED
    # ==========================

    total_saved = (
        Transaction.objects.filter(
            user=user,
            txn_type="saving",
            plan_type=withdrawal_type,
            status="approved"
        ).aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    # ==========================
    # TOTAL WITHDRAWN
    # ==========================

    total_withdrawn = (
        Transaction.objects.filter(
            user=user,
            txn_type="withdraw",
            plan_type=withdrawal_type,
            status="approved"
        ).aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    # ==========================
    # REMAINING SAVINGS
    # ==========================

    savings_balance = total_saved - total_withdrawn

    if amount > savings_balance:

        messages.error(
            request,
            f"Insufficient {withdrawal_type.title()} savings balance."
        )

        return redirect("dashboard")

    # ==========================
    # WALLET CHECK
    # ==========================

    if amount > user.wallet_balance:

        messages.error(
            request,
            "Insufficient available wallet balance."
        )

        return redirect("dashboard")

    # ==========================
    # CREATE WITHDRAWAL REQUEST
    # ==========================

    WithdrawalRequest.objects.create(

        user=user,

        amount=amount,

        withdrawal_type=withdrawal_type,

        bank_name=request.POST.get("bank"),

        account_number=request.POST.get("account"),

        phone_number=request.POST.get("phone_number"),

        status="pending"

    )

    # ==========================
    # RECORD WITHDRAWAL
    # ==========================

    Transaction.objects.create(

        user=user,

        txn_type="withdraw",

        amount=amount,

        plan_type=withdrawal_type,

        reference=f"WD-{timezone.now().strftime('%Y%m%d%H%M%S')}-{user.id}",

        status="approved",

        is_verified=True

    )

    # ==========================
    # UPDATE WALLET
    # ==========================

    user.wallet_balance -= amount

    user.save()

    # ==========================
    # SUCCESS
    # ==========================

    messages.success(
        request,
        "Withdrawal request submitted successfully."
    )

    return redirect("dashboard")

        # =====================================================
        # 🚫 ADMIN BLOCK USER
        # =====================================================


# =====================================================
# 🏦 LOAN DISBURSEMENT
# =====================================================


@staff_member_required
def disburse_loan(request, id):


    loan = get_object_or_404(
        LoanRequest,
        id=id
    )



    if loan.status != "approved":

        messages.error(
            request,
            "Approve loan first."
        )

        return redirect(
            "admin_dashboard"
        )



    user = loan.user



    user.wallet_balance = (

        user.wallet_balance
        or Decimal("0.00")

    ) + loan.amount



    user.save()



    Transaction.objects.create(

        user=user,

        txn_type="loan_disbursement",

        amount=loan.amount,

        status="approved",

        reference=str(uuid.uuid4()),

        notes="Loan disbursed"

    )



    loan.status = "disbursed"

    loan.save()



    return redirect(
        "admin_dashboard"
    )





# =====================================================
# 👤 VIEW USER
# =====================================================


def admin_view_user(request, user_id):


    user = get_object_or_404(
        User,
        id=user_id
    )


    dashboard_url = (
        "owner_dashboard"
        if request.user.is_superuser
        else "admin_dashboard"
    )



    return render(

        request,

        "savings/admin_view_user.html",

        {

            "user": user,

            "dashboard_url": dashboard_url

        }

    )
# =====================================================
# 💸 ADMIN APPROVE WITHDRAWAL
# =====================================================

# =====================================================
# 🔐 ADMIN OR OWNER ACCESS
# =====================================================

def is_admin_or_owner(user):

    return (
        user.is_authenticated
        and (
            user.is_staff
            or user.is_superuser
        )
    )


# =====================================================
# ✅ APPROVE WITHDRAWAL
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def withdraw_approve(request, id):

    withdrawal = get_object_or_404(
        WithdrawalRequest,
        id=id
    )

    withdrawal.status = "approved"
    withdrawal.save()

    messages.success(
        request,
        "Withdrawal approved successfully."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


# =====================================================
# ❌ REJECT WITHDRAWAL
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def withdraw_reject(request, id):

    withdrawal = get_object_or_404(
        WithdrawalRequest,
        id=id
    )

    withdrawal.status = "rejected"
    withdrawal.save()

    messages.success(
        request,
        "Withdrawal rejected."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


# =====================================================
# 🗑 DELETE WITHDRAWAL
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def withdraw_delete(request, id):

    WithdrawalRequest.objects.filter(
        id=id
    ).delete()

    messages.success(
        request,
        "Withdrawal deleted."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")
# =====================================================
# 💸 MARK WITHDRAWAL AS PAID
# =====================================================

@login_required
@user_passes_test(is_owner)
def withdraw_mark_paid(request, id):

    withdrawal = get_object_or_404(
        WithdrawalRequest,
        id=id
    )

    # ==========================================
    # ONLY APPROVED WITHDRAWALS CAN BE PAID
    # ==========================================

    if withdrawal.status != "approved":

        messages.error(
            request,
            "Only approved withdrawals can be marked as paid."
        )

        return redirect("owner_dashboard")

    # ==========================================
    # MARK AS PAID
    # ==========================================

    withdrawal.status = "paid"
    withdrawal.save()

    # ==========================================
    # SEND CLIENT NOTIFICATION
    # ==========================================

    Notification.objects.create(
        user=withdrawal.user,
        title="💰 Withdrawal Payment Completed",
        message=(
            f"Your withdrawal payment of "
            f"₦{withdrawal.amount:,.2f} "
            f"has been sent successfully. "
            f"Thank you for saving with Rescue Jah."
        )
    )

    # ==========================================
    # OWNER MESSAGE
    # ==========================================

    messages.success(
        request,
        "Withdrawal marked as paid and client notified successfully."
    )

    return redirect("owner_dashboard")
    
# =====================================================
# 🏦 ADMIN APPROVE LOAN
# =====================================================

# =====================================================
# ✅ APPROVE LOAN
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def approve_loan(request, id):

    loan = get_object_or_404(
        LoanRequest,
        id=id
    )

    loan.status = "approved"
    loan.save()

    Notification.objects.create(
        user=loan.user,
        title="✅ Loan Approved",
        message=(
            f"Your loan request of "
            f"₦{loan.amount:,.2f} "
            "has been approved."
        )
    )

    messages.success(
        request,
        "Loan approved successfully."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


# =====================================================
# ❌ REJECT LOAN
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def reject_loan(request, id):

    loan = get_object_or_404(
        LoanRequest,
        id=id
    )

    loan.status = "rejected"
    loan.save()

    Notification.objects.create(
        user=loan.user,
        title="❌ Loan Rejected",
        message="Your loan request has been rejected."
    )

    messages.success(
        request,
        "Loan rejected."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


# =====================================================
# 🗑 DELETE LOAN
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def delete_loan(request, id):

    LoanRequest.objects.filter(
        id=id
    ).delete()

    messages.success(
        request,
        "Loan deleted."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")
# =====================================================
# 💰 REQUEST DEPOSIT
# =====================================================

# =====================================================
# 💰 REQUEST DEPOSIT
# =====================================================

@login_required
def request_deposit(request):

    if request.method != "POST":
        return redirect("dashboard")


    amount = request.POST.get("amount")
    plan_type = request.POST.get("plan_type")

    days = request.POST.get("days")
    weeks = request.POST.get("weeks")
    months = request.POST.get("months")

    screenshot = request.FILES.get("screenshot")

    payment_confirmed = request.POST.get(
        "payment_confirmed"
    )


    # ===============================
    # AMOUNT VALIDATION
    # ===============================

    try:
        amount = Decimal(amount)

    except (InvalidOperation, TypeError):

        messages.error(
            request,
            "Invalid amount."
        )

        return redirect("dashboard")


    if amount <= 0:

        messages.error(
            request,
            "Amount must be greater than zero."
        )

        return redirect("dashboard")



    # ===============================
    # PAYMENT CONFIRMATION
    # ===============================

    if payment_confirmed != "yes":

        messages.error(
            request,
            "Please confirm payment before submitting."
        )

        return redirect("dashboard")



    # ===============================
    # RECEIPT CHECK
    # ===============================

    if not screenshot:

        messages.error(
            request,
            "Upload your payment receipt."
        )

        return redirect("dashboard")



    # ===============================
    # RECEIPT SCREENING
    # ===============================

    bank_reference = request.POST.get("bank_reference", "").strip()

    try:
        check = analyze_receipt(screenshot, bank_reference)
    except ReceiptError as e:
        messages.error(request, str(e))
        return redirect("dashboard")

    if check["hard"]:
        messages.error(
            request,
            " ".join(check["hard"]) + " Upload your own real receipt."
        )
        return redirect("dashboard")



    # ===============================
    # DURATION
    # ===============================

    try:

        days = int(days) if days else None
        weeks = int(weeks) if weeks else None
        months = int(months) if months else None


    except ValueError:


        messages.error(
            request,
            "Invalid savings duration."
        )

        return redirect("dashboard")



    # ===============================
    # SAVE TRANSACTION
    # ===============================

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

            reference=str(
                uuid.uuid4()
            )

        )


    except Exception as e:


        traceback.print_exc()


        messages.error(
            request,
            f"Payment upload failed: {e}"
        )


        return redirect(
            "dashboard"
        )



    # ===============================
    # NOTIFY ADMINS
    # ===============================

    admins = User.objects.filter(
        is_staff=True,
        is_active=True
    )


    for admin in admins:

        Notification.objects.get_or_create(

            user=admin,

            title="💰 New Savings Payment",

            message=(

                f"{request.user.username} "
                f"submitted ₦{amount:,.2f} "
                f"{plan_type} savings payment."

            )

        )



    messages.success(
        request,
        "Savings payment submitted and awaiting verification."
    )


    return redirect(
        "dashboard"
    ) 
# =====================================================
# 🚫 ADMIN BLOCK USER
# =====================================================

# =====================================================
# 🚫 BLOCK USER
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def admin_block_user(request, user_id):

    user = get_object_or_404(
        User,
        id=user_id
    )

    user.is_active = False
    user.save()

    messages.success(
        request,
        f"{user.username} has been blocked."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")


# =====================================================
# 🗑 DELETE USER
# =====================================================

@login_required
@user_passes_test(is_admin_or_owner)
def admin_delete_user(request, user_id):

    user = get_object_or_404(
        User,
        id=user_id
    )

    user.delete()

    messages.success(
        request,
        "User deleted successfully."
    )

    if request.user.is_superuser:
        return redirect("owner_dashboard")

    return redirect("admin_dashboard")

# =====================================================
# 📊 GENERATE FINANCIAL PDF REPORT
# =====================================================

@staff_member_required
def generate_monthly_report(request):

    report_type = request.GET.get(
        "type",
        "monthly"
    ).lower()


    today = timezone.now().date()


    # ==========================================
    # REPORT PERIOD
    # ==========================================

    if report_type == "daily":

        tx_filter = {
            "created_at__date": today
        }

        wd_filter = {
            "created_at__date": today
        }

        loan_filter = {
            "created_at__date": today
        }

        report_title = "Daily Financial Report"



    elif report_type == "yearly":

        tx_filter = {
            "created_at__year": today.year
        }

        wd_filter = {
            "created_at__year": today.year
        }

        loan_filter = {
            "created_at__year": today.year
        }

        report_title = "Yearly Financial Report"



    else:

        tx_filter = {
            "created_at__year": today.year,
            "created_at__month": today.month
        }

        wd_filter = {
            "created_at__year": today.year,
            "created_at__month": today.month
        }

        loan_filter = {
            "created_at__year": today.year,
            "created_at__month": today.month
        }

        report_title = "Monthly Financial Report"



    # ==========================================
    # RECORDS
    # ==========================================

    transactions = (
        Transaction.objects
        .filter(**tx_filter)
        .select_related(
            "user",
            "card"
        )
    )


    savings = transactions.filter(
        txn_type="saving",
        status="approved"
    )


    withdrawals = (
        WithdrawalRequest.objects
        .filter(
            **wd_filter,
            status__in=[
                "approved",
                "paid"
            ]
        )
    )


    loans = (
        LoanRequest.objects
        .filter(
            **loan_filter,
            status="approved"
        )
    )



    # ==========================================
    # TOTALS
    # ==========================================

    total_savings = (
        savings.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )


    total_commission = (
        savings.aggregate(
            total=Sum("commission")
        )["total"]
        or Decimal("0.00")
    )


    total_withdrawals = (
        withdrawals.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )


    total_loans = (
        loans.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )


    total_balance = (
        total_savings
        + total_loans
        - total_withdrawals
        - total_commission
    )



    # ==========================================
    # CREATE PDF
    # ==========================================

    buffer = BytesIO()


    pdf = SimpleDocTemplate(
        buffer,
        pagesize=A4
    )


    styles = getSampleStyleSheet()


    content = []


    content.append(
        Paragraph(
            "RESCUE JAH VENTURES",
            styles["Title"]
        )
    )


    content.append(
        Spacer(
            1,
            12
        )
    )


    content.append(
        Paragraph(
            report_title,
            styles["Heading2"]
        )
    )


    content.append(
        Paragraph(
            f"Generated Date: {today}",
            styles["Normal"]
        )
    )


    content.append(
        Spacer(
            1,
            20
        )
    )



    # ==========================================
    # SUMMARY TABLE
    # ==========================================

    report_data = [

        [
            "Category",
            "Amount"
        ],

        [
            "Total Savings",
            f"₦{total_savings:,.2f}"
        ],

        [
            "Total Commission",
            f"₦{total_commission:,.2f}"
        ],

        [
            "Total Withdrawals",
            f"₦{total_withdrawals:,.2f}"
        ],

        [
            "Total Loans",
            f"₦{total_loans:,.2f}"
        ],

        [
            "Available Balance",
            f"₦{total_balance:,.2f}"
        ],

        [
            "Total Transactions",
            str(transactions.count())
        ]

    ]


    table = Table(
        report_data
    )


    table.setStyle(
        TableStyle(
            [
                (
                    "GRID",
                    (0, 0),
                    (-1, -1),
                    1,
                    None
                )
            ]
        )
    )


    content.append(
        table
    )


    content.append(
        Spacer(
            1,
            20
        )
    )



    # ==========================================
    # SAVINGS RECORDS
    # ==========================================

    content.append(
        Paragraph(
            "Savings Records",
            styles["Heading3"]
        )
    )


    savings_data = [

        [
            "User",
            "Amount",
            "Plan",
            "Date"
        ]

    ]


    for saving in savings:

        plan = (
            saving.plan_type
            or "N/A"
        )


        savings_data.append(
            [
                saving.user.username,

                f"₦{saving.amount:,.2f}",

                plan,

                str(
                    saving.created_at.date()
                )

            ]
        )



    savings_table = Table(
        savings_data
    )


    savings_table.setStyle(
        TableStyle(
            [
                (
                    "GRID",
                    (0, 0),
                    (-1, -1),
                    1,
                    None
                )
            ]
        )
    )


    content.append(
        savings_table
    )



    # ==========================================
    # BUILD PDF
    # ==========================================

    pdf.build(
        content
    )


    buffer.seek(0)



    filename = (
        f"{report_type}_report_{today}.pdf"
    )


    response = FileResponse(
        buffer,
        content_type="application/pdf"
    )


    response["Content-Disposition"] = (
        f'inline; filename="{filename}"'
    )


    return response
# =====================================================
# 🔎 SEARCH ADMIN / AGENT SUPPORT
# =====================================================

from django.http import JsonResponse
from django.db.models import Q

def search_support(request):
    query = request.GET.get("q", "").strip()

    results = []

    admins = User.objects.filter(
        is_staff=True,
        is_superuser=False
    )

    if query:
        admins = admins.filter(
            Q(username__icontains=query) |
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(phone_number__icontains=query)
        )

    admins = admins[:10]

    for admin in admins:
        results.append({
            "name": admin.get_full_name() or admin.username,
            "phone": getattr(admin, "phone_number", "No phone added"),
            "role": "Admin / Agent"
        })

    return JsonResponse(results, safe=False)


# =====================================================
# 🧾 REPLACE A FLAGGED RECEIPT
# =====================================================

@login_required
def replace_receipt(request, pk):
    tx = get_object_or_404(
        Transaction, pk=pk, user=request.user, status="pending"
    )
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

        messages.success(
            request,
            "Receipt replaced. Waiting for verification."
        )

    return redirect("dashboard")
