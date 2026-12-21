from django.db import models
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
from decimal import Decimal


# =====================================================
# 👤 USER SYSTEM
# =====================================================

ROLE_CHOICES = (
    ('owner', 'Owner'),
    ('admin', 'Admin'),
    ('client', 'Client'),
)


class User(AbstractUser):

    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES,
        default='client'
    )

    wallet_balance = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00')
    )

    # ================= ADMIN SALARY =================

    salary_balance = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00')
    )

    phone_number = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True
    )

    is_verified = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    # ================= ROLE HELPERS =================

    def is_owner(self):
        return self.role == "owner"

    def is_admin(self):
        return self.role == "admin"

    def is_client(self):
        return self.role == "client"

    def __str__(self):
        return f"{self.username} ({self.role})"


# =====================================================
# 📄 MONTHLY REPORT
# =====================================================

class MonthlyReport(models.Model):

    month = models.CharField(max_length=50)

    total_users = models.PositiveIntegerField(default=0)

    total_savings = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    total_withdrawals = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    total_loans = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    total_commission = models.DecimalField(
        max_digits=15,
        decimal_places=2,
        default=0
    )

    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"Monthly Report - {self.month}"


# =====================================================
# 💰 SAVINGS PLANS
# =====================================================

class SavingsCard(models.Model):

    FREQUENCY_CHOICES = (
        ('daily', 'Daily'),
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
    )

    name = models.CharField(
        max_length=100
    )

    description = models.TextField(
        blank=True
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    frequency = models.CharField(
        max_length=10,
        choices=FREQUENCY_CHOICES
    )

    active = models.BooleanField(
        default=True
    )

    def __str__(self):
        return f"{self.name} - {self.frequency}"


# =====================================================
# 💳 TRANSACTIONS
# =====================================================

class Transaction(models.Model):

    TYPE_CHOICES = (
        ('deposit', 'Deposit'),
        ('saving', 'Saving'),
        ('loan', 'Loan'),
        ('withdraw', 'Withdraw'),
        ('expense', 'Expense'),
        ('salary', 'Salary'),
        ('unlock_fee', 'Unlock fee'),
    )

    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="transactions"
    )

    card = models.ForeignKey(
        SavingsCard,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions"
    )

    txn_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    reference = models.CharField(
        max_length=200,
        unique=True
    )

    screenshot = models.ImageField(
        upload_to="payments/",
        null=True,
        blank=True
    )

    # ================= RECEIPT SCREENING =================

    bank_reference = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    receipt_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True
    )

    receipt_phash = models.CharField(
        max_length=16,
        blank=True,
        default=""
    )

    receipt_flagged = models.BooleanField(
        default=False
    )

    receipt_flag_reasons = models.TextField(
        blank=True,
        default=""
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    is_verified = models.BooleanField(
        default=False
    )

    approved_at = models.DateTimeField(
        null=True,
        blank=True
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_transactions"
    )

    notes = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        default=timezone.now
    )

    # ================= SAVINGS SUPPORT =================

    plan_type = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    days = models.IntegerField(
        null=True,
        blank=True
    )

    weeks = models.IntegerField(
        null=True,
        blank=True
    )

    months = models.IntegerField(
        null=True,
        blank=True
    )

    # ================= SAVINGS LOCK =================
    # Locking is optional. The client picks a number of months (1 to 12).
    # The day this saving can be withdrawn is unlock_date. It is set when
    # the admin approves the saving (approval day + lock_months), or when
    # the client locks an approved saving later.
    # Empty unlock_date means the saving is not locked.
    # (days / weeks / months above are only used by older records.)

    lock_months = models.PositiveSmallIntegerField(
        null=True,
        blank=True
    )

    unlock_date = models.DateField(
        null=True,
        blank=True
    )

    commission = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    balance = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    def __str__(self):
        return f"{self.txn_type} ₦{self.amount} - {self.user.username}"


# =====================================================
# 🪙 SAVINGS ENTRY
# =====================================================

class SavingEntry(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="savings_entries"
    )

    card = models.ForeignKey(
        SavingsCard,
        on_delete=models.CASCADE,
        related_name="savings_entries"
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    paid = models.BooleanField(
        default=False
    )

    transaction = models.ForeignKey(
        Transaction,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        default=timezone.now
    )

    def __str__(self):
        return f"{self.user.username} - {self.card.name}"


# =====================================================
# 🏦 LOANS
# =====================================================

class LoanRequest(models.Model):

    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="loan_requests"
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    reason = models.TextField(
        blank=True
    )

    duration = models.IntegerField(null=True, blank=True)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    approved_at = models.DateTimeField(
        null=True,
        blank=True
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_loans"
    )

    created_at = models.DateTimeField(
        default=timezone.now
    )

    def __str__(self):
        return f"Loan {self.user.username} ₦{self.amount}"


# =====================================================
# 💸 WITHDRAWALS
# =====================================================

class WithdrawalRequest(models.Model):

    STATUS_CHOICES = (
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("paid", "Paid"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="withdrawal_requests"
    )

    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_withdrawals"
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    account_number = models.CharField(
        max_length=30,
        blank=True,
        null=True
    )

    bank_name = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    # ADD THIS
    phone_number = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    withdrawal_type = models.CharField(
        max_length=20,
        default="normal"
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending"
    )

    approved_at = models.DateTimeField(
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        default=timezone.now
    )

    def __str__(self):
        return f"{self.user.username} withdraw ₦{self.amount}"


# =====================================================
# 💼 EXPENSES
# =====================================================

class Expense(models.Model):

    description = models.CharField(
        max_length=255
    )

    # Salaries, Rent, Marketing ... (used by the owner finance statement)
    category = models.CharField(
        max_length=50,
        blank=True,
        default=""
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses_recorded"
    )

    created_at = models.DateTimeField(
        default=timezone.now
    )

    def __str__(self):
        return f"Expense ₦{self.amount}"


# =====================================================
# 📰 NEWS
# =====================================================

class News(models.Model):

    title = models.CharField(
        max_length=200
    )

    image = models.ImageField(
        upload_to="news_images/",
        blank=True,
        null=True
    )

    content = models.TextField()

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


# =====================================================
# 🔔 NOTIFICATIONS
# =====================================================

class Notification(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications"
    )

    title = models.CharField(
        max_length=255
    )

    message = models.TextField()

    is_read = models.BooleanField(
        default=False
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


# =====================================================
# 🔑 PASSWORD RESET CODES (PHONE OTP)
# =====================================================

class PasswordOTP(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="password_otps"
    )

    code_hash = models.CharField(
        max_length=128
    )
    robase_otp_id = models.CharField(
        max_length=128,
        blank=True,
        default="",
        db_index=True
    )

    created_at = models.DateTimeField(
        default=timezone.now
    )

    expires_at = models.DateTimeField()

    attempts = models.PositiveSmallIntegerField(
        default=0
    )

    used = models.BooleanField(
        default=False
    )
