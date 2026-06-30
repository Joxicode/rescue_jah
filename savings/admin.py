from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import (
    User,
    SavingsCard,
    #SavingEntry,
    Transaction,
    LoanRequest,
    Expense,
    MonthlyReport,
    News,
)


# =========================
# NEWS
# =========================

@admin.register(News)
class NewsAdmin(admin.ModelAdmin):
    list_display = ("title", "created_at")
    search_fields = ("title",)


# =========================
# USER ADMIN
# =========================

@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = (
        "username",
        "email",
        "role",
        "wallet_balance",
        "is_staff",
        "is_active",
    )
    list_filter = ("role", "is_staff", "is_superuser", "is_active")
    search_fields = ("username", "email", "phone_number")


# =========================
# SAVINGS CARD
# =========================

@admin.register(SavingsCard)
class SavingsCardAdmin(admin.ModelAdmin):
    list_display = ("name", "frequency", "amount", "active")
    list_filter = ("frequency", "active")
    search_fields = ("name",)


# =========================
# SAVING ENTRY
# =========================

#@admin.register(SavingEntry)
#class SavingEntryAdmin(admin.ModelAdmin):
    #list_display = ("user", "card", "amount", "paid", "created_at")
    #list_filter = ("paid", "card")
    #search_fields = ("user__username", "card__name")


# =========================
# TRANSACTION (FIXED ✔ is_verified)
# =========================

@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        "txn_type",
        "user",
        "amount",
        "status",
        "is_verified",   # ✅ FIXED HERE
        "created_at",
    )

    list_filter = (
        "txn_type",
        "status",
        "is_verified",   # ✅ FIXED HERE
    )

    search_fields = (
        "user__username",
        "reference",
    )

    readonly_fields = ("reference", "created_at")


# =========================
# LOANS
# =========================

@admin.register(LoanRequest)
class LoanRequestAdmin(admin.ModelAdmin):
    list_display = ("user", "amount", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("user__username",)


# =========================
# EXPENSES
# =========================

@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("description", "amount", "created_at")
    search_fields = ("description",)


# =========================
# MONTHLY REPORT
# =========================

# =========================
# MONTHLY REPORT
# =========================
@admin.register(MonthlyReport)
class MonthlyReportAdmin(admin.ModelAdmin):
    list_display = (
        "month",
        "total_users",
        "total_savings",
        "total_withdrawals",
        "total_loans",
        "total_commission",
        "created_at",
    )

    search_fields = ("month",)

    readonly_fields = ("created_at",)
