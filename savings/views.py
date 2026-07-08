from decimal import Decimal, InvalidOperation
import uuid
from datetime import timedelta
from .models import Notification
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.urls import reverse
from django.utils import timezone
from django.db import transaction as db_transaction
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.http import HttpResponse
from datetime import date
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
)

User = get_user_model()

# =====================================================
# 🌍 PUBLIC PAGES
# =====================================================

def home(request):
    return render(request, "savings/home.html", {
        "cards": SavingsCard.objects.filter(active=True)
    })


def about(request):
    return render(request, "savings/about.html")


def news(request):
    return render(request, "savings/news.html", {
        "news_list": News.objects.all()
    })


def news_detail(request, pk):
    return render(request, "savings/news_detail.html", {
        "article": get_object_or_404(News, pk=pk)
    })


def contact_whatsapp(request):
    return redirect("https://wa.me/2348000000000")


# =====================================================
# 🔐 AUTH SYSTEM (FIXED TO MATCH FORMS)
# =====================================================

def client_signup(request):
    form = ClientSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("login")
    return render(request, "savings/signup.html", {"form": form})


def admin_signup(request):
    form = AdminSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("login")
    return render(request, "savings/admin_signup.html", {"form": form})


def login_view(request):
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        login(request, user)
        return redirect("admin_dashboard" if user.is_staff else "dashboard")

    return render(request, "savings/login.html", {"form": form})


@login_required
def logout_view(request):
    logout(request)
    return redirect("login")


# =====================================================
# 📊 DASHBOARD
# =====================================================

@login_required
def dashboard(request):
    user = request.user

    transactions = Transaction.objects.filter(user=user).order_by("-created_at")
    savings_transactions = transactions.filter(txn_type="saving")
    notifications = Notification.objects.filter(user=request.user)
    unread_notifications = notifications.filter(is_read=False).count()
    withdrawal_transactions = WithdrawalRequest.objects.filter(user=user)
    loan_transactions = LoanRequest.objects.filter(user=user)

    total_savings = sum(t.amount for t in savings_transactions if t.status == "approved")
    total_withdrawals = sum(w.amount for w in withdrawal_transactions if w.status in ["approved", "paid"])

    total_loans = LoanRequest.objects.filter(user=user, status="approved").aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0.00")

    total_commission = sum(t.commission or Decimal("0.00") for t in savings_transactions)

    wallet_balance = user.wallet_balance or Decimal("0.00")

    reminders = []

    for tx in savings_transactions.filter(status="approved"):
        if tx.plan_type == "daily":
            reminders.append(f"Daily saving due for ₦{tx.amount}")

        elif tx.plan_type == "weekly":
            reminders.append(f"Weekly saving due for ₦{tx.amount}")

        elif tx.plan_type == "monthly":
            reminders.append(f"Monthly saving due for ₦{tx.amount}")

    reminder_count = len(reminders)
    return render(request, "savings/dashboard_user.html", {
        "transactions": transactions,
        "reminders": reminders,
        "reminder_count": reminder_count,
        "notifications": notifications,
        "unread_notifications": unread_notifications,
        "savings_transactions": savings_transactions,
        "withdrawal_transactions": withdrawal_transactions,
        "loan_transactions": loan_transactions,
        "total_savings": total_savings,
        "total_withdrawals": total_withdrawals,
        "total_loans": total_loans,
        "total_commission": total_commission,
        "wallet_balance": wallet_balance,
    })


@login_required
def mark_notifications_read(request):
    Notification.objects.filter(user=request.user).update(is_read=True)
    return redirect("dashboard")

# =====================================================
# 💰 SAVINGS SYSTEM (FIXED MISSING VIEW)
# =====================================================

@login_required
def create_savings_plan(request):
    if request.method != "POST":
        return redirect("dashboard")

    name = request.POST.get("name", "")
    amount = request.POST.get("amount", "0")
    frequency = request.POST.get("frequency", "")

    try:
        amount = Decimal(amount)
    except:
        amount = Decimal("0")

    SavingsCard.objects.create(
        name=name,
        amount=amount,
        frequency=frequency,
        active=True
    )

    return redirect("dashboard")


@login_required
def start_saving(request, card_id):
    card = get_object_or_404(SavingsCard, id=card_id)

    if request.method == "POST":
        txn = Transaction.objects.create(
            user=request.user,
            txn_type="saving",
            amount=card.amount,
            status="pending",
            reference=str(uuid.uuid4()),
            notes=f"Saving for {card.name}"
        )
        return redirect(reverse("payment_process") + f"?txn={txn.reference}")

    return render(request, "savings/start_saving.html", {"card": card})


# =====================================================
# 💳 PAYMENT PROCESS (FIXED MISSING VIEW)
# =====================================================

@login_required
def payment_process(request):
    txn = Transaction.objects.filter(reference=request.GET.get("txn")).first()

    if request.method == "POST" and txn:
        txn.status = "pending"
        txn.save()
        return redirect("dashboard")

    return render(request, "savings/payment_process.html", {"txn": txn})


# =====================================================
# 💸 REQUEST PAY (FIXED MISSING VIEW)
# =====================================================

@login_required
def request_pay(request, card_id):
    card = get_object_or_404(SavingsCard, id=card_id)

    if request.method == "POST":
        WithdrawalRequest.objects.create(
            user=request.user,
            card=card,
            amount=card.amount
        )

        Transaction.objects.create(
            user=request.user,
            txn_type="withdraw",
            amount=card.amount,
            status="pending",
            reference=str(uuid.uuid4()),
            notes=f"Withdraw from {card.name}"
        )

        return redirect("dashboard")

    return render(request, "savings/request_pay.html", {"card": card})


# =====================================================
# 🏦 LOANS
# =====================================================

@login_required
def request_loan(request):
    form = LoanRequestForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        loan = form.save(commit=False)
        loan.user = request.user
        loan.save()

        Transaction.objects.create(
            user=request.user,
            txn_type="loan",
            amount=loan.amount,
            status="pending",
            reference=str(uuid.uuid4()),
            notes="Loan request"
        )

        return redirect("dashboard")

    return render(request, "savings/request_loan.html", {"form": form})




# =====================================================
# 🔐 ADMIN CORE (FIXED ALL MISSING FUNCTIONS)
# =====================================================

@staff_member_required
def admin_dashboard(request):
    users = User.objects.filter(
        is_staff=False,
        is_superuser=False
    )

    transactions = Transaction.objects.all().order_by("-created_at")
    loans = LoanRequest.objects.all().order_by("-created_at")
    withdrawals = WithdrawalRequest.objects.all().order_by("-created_at")

    savings = Transaction.objects.filter(txn_type="saving").order_by("-created_at")

    # =========================
    # 📊 USER STATS
    # =========================
    total_users = users.count()

    # =========================
    # 💰 SAVINGS TOTAL
    # =========================
    total_savings = Transaction.objects.filter(
        txn_type="saving",
        status="approved"
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    total_commission = Transaction.objects.filter(
        txn_type="saving"
    ).aggregate(total=Sum("commission"))["total"] or Decimal("0.00")


    # =========================
    # 💸 WITHDRAWALS TOTAL
    # =========================
    total_withdrawals = Transaction.objects.filter(
        txn_type="withdraw",
        status="approved"
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    # =========================
    # 🏦 LOANS TOTAL
    # =========================
    total_loans = LoanRequest.objects.filter(
        status="approved"
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    # =========================
    # 📊 TRANSACTION COUNTS
    # =========================
    total_transactions = transactions.count()

    approved_transactions = transactions.filter(status="approved").count()
    pending_transactions = transactions.filter(status="pending").count()
    rejected_transactions = transactions.filter(status="rejected").count()

    # =========================
    # 💡 SAVINGS PLANS COUNT
    # =========================
    total_savings_plans = SavingsCard.objects.filter(active=True).count()

    return render(request, "savings/admin_dashboard.html", {
        "users": users,
        "transactions": transactions,
        "loans": loans,
        "withdrawals": withdrawals,
        "savings": savings,

        # stats
        "total_users": total_users,
        "total_savings": total_savings,
        "total_withdrawals": total_withdrawals,
        "total_loans": total_loans,
        "total_commission": total_commission,

        # transaction analytics
        "total_transactions": total_transactions,
        "approved_transactions": approved_transactions,
        "pending_transactions": pending_transactions,
        "rejected_transactions": rejected_transactions,

        # savings plans
        "total_savings_plans": total_savings_plans,
    })

from decimal import Decimal
from django.utils import timezone

@staff_member_required
def admin_verify_transaction(request, pk):

    tx = get_object_or_404(Transaction, id=pk)

    if tx.status == "approved":
        return redirect("admin_dashboard")

    if tx.txn_type == "saving":

        amount = Decimal(tx.amount)

        DAILY_COMMISSION = Decimal("500")
WEEKLY_COMMISSION = Decimal("1000")
MONTHLY_COMMISSION = Decimal("2000")

already_paid = Transaction.objects.filter(
    user=tx.user,
    txn_type="saving",
    plan_type=tx.plan_type,
    status="approved",
    commission__gt=0
).exists()

if already_paid:
    commission = Decimal("0.00")
else:
    if tx.plan_type == "daily":
        commission = DAILY_COMMISSION

    elif tx.plan_type == "weekly":
        commission = WEEKLY_COMMISSION

    elif tx.plan_type == "monthly":
        commission = MONTHLY_COMMISSION

    else:
        commission = Decimal("0.00")

        tx.commission = commission
        tx.balance = amount
        tx.total = amount + commission

    tx.status = "approved"
    tx.is_verified = True
    tx.approved_by = request.user
    tx.approved_at = timezone.now()
    # Credit the user's wallet
    user = tx.user
    net_amount = tx.amount - commission

if net_amount < 0:
    net_amount = Decimal("0.00")

    user.wallet_balance += net_amount
    user.save()
    tx.save()

    Notification.objects.create(
    user=tx.user,
    title="✅ Payment Verified",
    message=(
        f"Your payment of ₦{tx.amount:,.2f} "
        f"for your {tx.plan_type.title()} savings plan "
        f"has been verified successfully.\n\n"
        f"Your savings plan is now active and your wallet "
        f"has been updated."
    )
)

    messages.success(
        request,
        "Deposit verified successfully."
    )

    return redirect("admin_dashboard")
@staff_member_required
def admin_reject_transaction(request, pk):

    tx = get_object_or_404(Transaction, id=pk)

    tx.status = "rejected"
    tx.save()

    Notification.objects.create(
        user=tx.user,
        title="Deposit Rejected",
        message="Your savings deposit could not be verified. Please contact support or upload a valid payment receipt."
    )

    messages.success(
        request,
        "Deposit rejected."
    )

    return redirect("admin_dashboard")
@staff_member_required
def admin_delete_transaction(request, pk):
    Transaction.objects.filter(id=pk).delete()
    return redirect("admin_dashboard")


@staff_member_required
def withdraw_approve(request, id):
    w = get_object_or_404(WithdrawalRequest, id=id)
    w.status = "approved"
    w.save()
    return redirect("admin_dashboard")


@staff_member_required
def withdraw_reject(request, id):
    w = get_object_or_404(WithdrawalRequest, id=id)
    w.status = "rejected"
    w.save()
    return redirect("admin_dashboard")


@staff_member_required
def withdraw_delete(request, id):
    WithdrawalRequest.objects.filter(id=id).delete()
    return redirect("admin_dashboard")

@staff_member_required
def approve_loan(request, id):
    loan = get_object_or_404(LoanRequest, id=id)
    loan.status = "approved"
    loan.save()
    return redirect("admin_dashboard")


@staff_member_required
def reject_loan(request, id):
    loan = get_object_or_404(LoanRequest, id=id)
    loan.status = "rejected"
    loan.save()
    return redirect("admin_dashboard")

@staff_member_required
def delete_loan(request, id):
    LoanRequest.objects.filter(id=id).delete()
    return redirect("admin_dashboard")

@staff_member_required
def admin_block_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    user.is_active = False
    user.save()
    return redirect("admin_dashboard")


@staff_member_required
def admin_delete_user(request, user_id):
    User.objects.filter(id=user_id).delete()
    return redirect("admin_dashboard")

# =====================================================
# 👑 OWNER SYSTEM (PRODUCTION CLEAN VERSION)
# =====================================================

from django.contrib.auth import authenticate, login, logout, get_user_model
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db.models import Sum
from decimal import Decimal
import uuid

from .models import (
    Transaction,
    LoanRequest,
    WithdrawalRequest,
    Notification
)

User = get_user_model()


# =====================================================
# 🔐 OWNER CHECK
# =====================================================
def is_owner(user):
    return user.is_authenticated and user.is_superuser


# =====================================================
# 🔐 OWNER LOGIN
# =====================================================
def owner_login(request):

    if request.method == "POST":

        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "").strip()

        user = authenticate(request, username=username, password=password)

        if user is not None and user.is_superuser:

            login(request, user)
            messages.success(request, "Welcome Owner")
            return redirect("owner_dashboard")

        messages.error(request, "Invalid credentials or access denied")

    return render(request, "savings/owner_login.html")


# =====================================================
# 🔐 OWNER LOGOUT
# =====================================================
def owner_logout(request):
    logout(request)
    return redirect("owner_login")


# =====================================================
# 👑 OWNER DASHBOARD
# =====================================================
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db.models import Sum
from decimal import Decimal
from django.contrib.auth import get_user_model
User = get_user_model()

@login_required
@user_passes_test(is_owner)
def owner_dashboard(request):

    users = User.objects.all()

    transactions = Transaction.objects.select_related(
        "user", "card"
    ).order_by("-id")

    savings = Transaction.objects.select_related(
        "user", "card"
    ).filter(
        txn_type="saving"
    ).order_by("-id")

    loans = LoanRequest.objects.select_related(
        "user"
    ).order_by("-id")

    withdrawals = WithdrawalRequest.objects.select_related(
        "user"
    ).order_by("-id")

    notifications = Notification.objects.select_related(
        "user"
    ).order_by("-id")


    # ---------- STATS ----------

    total_clients = users.filter(
        role="client"
    ).count()

    total_admins = users.filter(
        role="admin"
    ).count()

    total_savings = (
        Transaction.objects.filter(
            txn_type="saving",
            status="approved"
        ).aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    total_loans = (
        LoanRequest.objects.filter(
            status="approved"
        ).aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    # NEW → TOTAL WITHDRAWALS
    total_withdrawals = (
        WithdrawalRequest.objects.filter(
            status__in=["approved", "paid"]
        ).aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    # NEW → TOTAL PAYOUT
    total_payout = (
        total_loans +
        total_withdrawals
    )

    # FIX COMMISSION
    total_commission = (
        Transaction.objects.filter(
            status="approved"
        ).aggregate(
            total=Sum("commission")
        )["total"]
        or Decimal("0.00")
    )


    return render(
        request,
        "savings/owner_dashboard.html",
        {
            "users": users,
            "transactions": transactions,
            "savings": savings,
            "loans": loans,
            "withdrawals": withdrawals,
            "notifications": notifications,

            "total_clients": total_clients,
            "total_admins": total_admins,

            "total_savings": total_savings,
            "total_loans": total_loans,

            "total_withdrawals": total_withdrawals,
            "total_payout": total_payout,
            "total_commission": total_commission,
        },
    )
from django.shortcuts import get_object_or_404, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from .models import Transaction



# ✅ APPROVE SAVING
@login_required
@user_passes_test(is_owner)
def approve_saving(request, id):

    saving = get_object_or_404(
        Transaction,
        id=id,
        txn_type="saving"
    )

    if saving.status == "approved":
        messages.info(
            request,
            "This savings deposit has already been approved."
        )
        return redirect("owner_dashboard")

    saving.status = "approved"
    saving.is_verified = True
    saving.approved_by = request.user
    saving.approved_at = timezone.now()

# Credit wallet
    user = saving.user
    user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + saving.amount
    user.save()

    saving.save()

    Notification.objects.create(
    user=tx.user,
    title="✅ Payment Verified",
    message=(
        f"Your payment of ₦{tx.amount:,.2f} "
        f"for your {tx.plan_type.title()} savings plan "
        f"has been verified successfully.\n\n"
        f"Your savings plan is now active and your wallet "
        f"has been updated."
    )
)

    messages.success(
        request,
        "Savings deposit approved successfully."
    )

    return redirect("owner_dashboard")
# ✅ PAYOUT SAVING
@login_required
@user_passes_test(is_owner)
def payout_saving(request, id):
    saving = get_object_or_404(Transaction, id=id, txn_type="saving")

    # optional safety check
    if saving.status != "approved":
        return redirect("owner_dashboard")

    saving.status = "paid"
    saving.save()

    return redirect("owner_dashboard")


# ❌ REJECT SAVING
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
        title="Deposit Rejected",
        message="Your savings deposit was rejected during verification."
    )

    messages.success(
        request,
        "Savings deposit rejected."
    )

    return redirect("owner_dashboard")
# =====================================================
# 💸 OWNER PAY CLIENT
# =====================================================
@login_required
@user_passes_test(is_owner)
def owner_pay_client(request, user_id):

    user = get_object_or_404(User, id=user_id)

    if request.method == "POST":

        try:
            amount = Decimal(request.POST.get("amount", "0"))
        except:
            messages.error(request, "Invalid amount")
            return redirect("owner_dashboard")

        user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + amount
        user.save()

        Transaction.objects.create(
            user=user,
            txn_type="owner_credit",
            amount=amount,
            status="approved",
            reference=str(uuid.uuid4()),
            notes="Owner credit to client"
        )

        messages.success(request, "Client credited successfully")
        return redirect("owner_dashboard")

    return render(request, "savings/owner_pay_client.html", {"user": user})


# =====================================================
# 🏦 OWNER PAY ADMIN
# =====================================================
@login_required
@user_passes_test(is_owner)
def owner_pay_admin(request, user_id):

    user = get_object_or_404(User, id=user_id)

    if request.method == "POST":

        try:
            amount = Decimal(request.POST.get("amount", "0"))
        except:
            messages.error(request, "Invalid amount")
            return redirect("owner_dashboard")

        user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + amount
        user.save()

        Transaction.objects.create(
            user=user,
            txn_type="owner_admin_pay",
            amount=amount,
            status="approved",
            reference=str(uuid.uuid4()),
            notes="Owner payment to admin"
        )

        messages.success(request, "Admin paid successfully")
        return redirect("owner_dashboard")

    return render(request, "savings/owner_pay_admin.html", {"user": user})


# =====================================================
# 📢 OWNER NOTIFICATION SYSTEM
# =====================================================
@login_required
@user_passes_test(is_owner)
def owner_send_notification(request):

    if request.method == "POST":

        message = request.POST.get("message", "").strip()

        if not message:
            messages.error(request, "Message cannot be empty")
            return redirect("owner_dashboard")

        Notification.objects.bulk_create([
            Notification(
                user=user,
                title="📢 New Notification",
                message=message
            )
            for user in User.objects.all()
        ])

        messages.success(request, "Notification sent successfully")
        return redirect("owner_dashboard")

    return render(request, "savings/owner_notify.html")
# =====================================================
# 📄 REPORT
# =====================================================

from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from django.http import HttpResponse
from django.utils import timezone

@staff_member_required
def generate_monthly_report(request):
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="monthly_report.pdf"'

    doc = SimpleDocTemplate(response)
    elements = []

    styles = getSampleStyleSheet()
    title = Paragraph("Monthly Financial Report", styles["Title"])
    elements.append(title)
    elements.append(Spacer(1, 12))

    # =========================
    # DATA
    # =========================
    users = User.objects.count()

    total_savings = Transaction.objects.filter(
        txn_type="saving", status="approved"
    ).aggregate(total=Sum("amount"))["total"] or 0

    total_withdrawals = Transaction.objects.filter(
        txn_type="withdraw", status="approved"
    ).aggregate(total=Sum("amount"))["total"] or 0

    total_loans = LoanRequest.objects.filter(
        status="approved"
    ).aggregate(total=Sum("amount"))["total"] or 0

    total_commission = Transaction.objects.aggregate(
        total=Sum("commission")
    )["total"] or 0

    # =========================
    # TABLE DATA
    # =========================
    data = [
        ["Metric", "Value"],
        ["Total Users", users],
        ["Total Savings", f"₦{total_savings}"],
        ["Total Withdrawals", f"₦{total_withdrawals}"],
        ["Total Loans", f"₦{total_loans}"],
        ["Total Commission", f"₦{total_commission}"],
        ["Generated On", timezone.now().strftime("%Y-%m-%d %H:%M")],
    ]

    table = Table(data)

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))

    elements.append(table)

    doc.build(elements)

    return response

from decimal import Decimal
import uuid

from django.contrib import messages
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required

from .models import WithdrawalRequest, Transaction


@login_required
def withdraw_view(request):

    if request.method == "POST":

        amount = request.POST.get("amount")
        bank = request.POST.get("bank")
        account = request.POST.get("account")
        phone_number = request.POST.get("phone_number")
        withdrawal_type = request.POST.get("withdrawal_type", "normal")
        reason = request.POST.get("reason", "")

        try:
            amount = Decimal(amount)
        except Exception:
            messages.error(request, "Invalid withdrawal amount.")
            return redirect("dashboard")

        if amount <= 0:
            messages.error(request, "Amount must be greater than zero.")
            return redirect("dashboard")

        if amount > request.user.wallet_balance:
            messages.error(request, "Insufficient wallet balance.")
            return redirect("dashboard")

        # Emergency withdrawal limit (3 max)
        if withdrawal_type == "emergency":

            emergency_count = WithdrawalRequest.objects.filter(
                user=request.user,
                withdrawal_type="emergency"
            ).count()

            if emergency_count >= 3:
                messages.error(
                    request,
                    "You have already used your 3 emergency withdrawals."
                )
                return redirect("dashboard")

            if not phone_number:
                messages.error(request, "Phone number is required")
                return redirect("dashboard")

        # Save withdrawal request
        WithdrawalRequest.objects.create(
            user=request.user,
            amount=amount,
            bank_name=bank,
            account_number=account,
            phone_number=phone_number,  # ✅ ADD THIS
            withdrawal_type=withdrawal_type,
            status="pending"
        )

        # Save transaction log
        Transaction.objects.create(
            user=request.user,
            txn_type="withdraw",
            amount=amount,
            status="pending",
            reference=str(uuid.uuid4()),
            notes=(
                f"Withdrawal Type: {withdrawal_type}"
                + (f" | Reason: {reason}" if reason else "")
            )
        )

        # Reduce wallet balance immediately (optional but recommended)
        request.user.wallet_balance -= amount
        request.user.save()

        messages.success(request, "Withdrawal request submitted successfully.")
        return redirect("dashboard")

    return render(request, "savings/withdraw.html")
from decimal import Decimal, InvalidOperation
import uuid
import traceback

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.contrib import messages

from .models import Transaction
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

    # NEW
    payment_confirmed = request.POST.get("payment_confirmed")

    try:
        amount = Decimal(amount)
    except (InvalidOperation, TypeError):
        messages.error(request, "Invalid amount.")
        return redirect("dashboard")

    if amount <= 0:
        messages.error(request, "Amount must be greater than zero.")
        return redirect("dashboard")

    # ==========================
    # PAYMENT VALIDATION
    # ==========================

    if not payment_confirmed:
        messages.error(
            request,
            "Please transfer the money to the account provided and confirm payment before submitting."
        )
        return redirect("dashboard")

    if not screenshot:
        messages.error(
            request,
            "Please upload your payment receipt/screenshot."
        )
        return redirect("dashboard")

    if screenshot.size > 10 * 1024 * 1024:
        messages.error(
            request,
            "Receipt image is too large. Maximum size is 10MB."
        )
        return redirect("dashboard")

    days = int(days) if days else None
    weeks = int(weeks) if weeks else None
    months = int(months) if months else None

    try:

        transaction = Transaction.objects.create(
            user=request.user,
            txn_type="saving",
            amount=amount,
            plan_type=plan_type,
            days=days,
            weeks=weeks,
            months=months,
            screenshot=screenshot,
            status="pending",
            reference=str(uuid.uuid4()),
        )

        # ==========================
        # SEND ADMIN NOTIFICATION
        # ==========================

        admins = User.objects.filter(is_staff=True)

        for admin in admins:
            Notification.objects.create(
                user=admin,
                title="💰 New Savings Payment",
                message=(
                    f"{request.user.username} submitted a "
                    f"{plan_type.title()} savings payment of "
                    f"₦{amount:,.2f}. "
                    f"Please verify the payment receipt."
                )
            )

    except Exception as e:

        traceback.print_exc()

        messages.error(
            request,
            f"Deposit failed: {e}"
        )

        return redirect("dashboard")

    messages.success(
        request,
        "Payment submitted successfully. Your payment is awaiting verification."
    )

    return redirect("dashboard")

@staff_member_required
def disburse_loan(request, id):
    loan = get_object_or_404(LoanRequest, id=id)

    if loan.status != "approved":
        messages.error(request, "Loan must be approved first.")
        return redirect("admin_dashboard")

    # credit user wallet
    user = loan.user
    user.wallet_balance = (user.wallet_balance or Decimal("0.00")) + loan.amount
    user.save()

    # log transaction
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

    messages.success(request, "Loan disbursed successfully")
    return redirect("admin_dashboard")


def admin_view_user(request, user_id):
    user = User.objects.get(id=user_id)

    if request.user.is_superuser:
        dashboard_url = "owner_dashboard"
    else:
        dashboard_url = "admin_dashboard"

    return render(request, "savings/admin_view_user.html", {
        "user": user,
        "dashboard_url": dashboard_url
    })

from django.shortcuts import redirect, get_object_or_404
from django.contrib import messages
from django.http import HttpResponse
from django.contrib.auth import get_user_model

def withdraw_mark_paid(request, id):
    withdrawal = get_object_or_404(Withdrawal, id=id)

    withdrawal.status = "Paid"
    withdrawal.save()

    messages.success(request, "Withdrawal marked as paid.")

    return redirect("owner_dashboard")






