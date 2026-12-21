from django.urls import path
from django.views.generic import TemplateView
from . import views
from . import account_recovery
from . import pwa
from django.contrib.auth import views as auth_views
urlpatterns = [
    path("forgot-password/", account_recovery.forgot_password, name="forgot_password"),
    path("forgot-password/lookup/", account_recovery.lookup_username, name="forgot_lookup"),
    path("reset-password/", account_recovery.reset_with_code, name="reset_with_code"),
    path("receipt/<int:pk>/replace/", views.replace_receipt, name="replace_receipt"),

    path("manifest.webmanifest", pwa.manifest, name="manifest"),
    path("sw.js", pwa.service_worker, name="service_worker"),
    path("offline/", pwa.offline, name="offline"),

    # =====================================================
    # 🌍 PUBLIC PAGES
    # =====================================================
    path("", views.home, name="home"),
    path("about/", views.about, name="about"),
    path("news/", views.news, name="news"),
    path("news/<int:pk>/", views.news_detail, name="news_detail"),
    path("contact/whatsapp/", views.contact_whatsapp, name="contact_whatsapp"),

# =====================================================
# 🔐 AUTH SYSTEM
# =====================================================

path("signup/", views.client_signup, name="signup"),
path("admin-signup/", views.admin_signup, name="admin_signup"),
path("login/", views.login_view, name="login"),
path("logout/", views.logout_view, name="logout"),
    # =====================================================
    # 🔐 AUTH SYSTEM
    # =====================================================

path(
    "search-support/",
    views.search_support,
    name="search_support"
),
    # =====================================================
    # 👤 CLIENT DASHBOARD
    # =====================================================
    path("dashboard/", views.dashboard, name="dashboard"),

    path("create-savings-plan/", views.create_savings_plan, name="create_savings_plan"),
    path("card/<int:card_id>/start/", views.start_saving, name="start_saving"),

    path("payment/process/", views.payment_process, name="payment_process"),


    # =====================================================
    # 🔒 LOCK / UNLOCK A SAVING (client)
    # =====================================================
    path("saving/<int:pk>/lock/", views.lock_saving, name="lock_saving"),
    path("saving/<int:pk>/unlock/", views.unlock_saving, name="unlock_saving"),


    # =====================================================
    # 💸 WITHDRAWALS
    # =====================================================
    path("withdraw/", views.withdraw_view, name="withdraw"),
    path("withdraw/approve/<int:id>/", views.withdraw_approve, name="withdraw_approve"),
    path("withdraw/reject/<int:id>/", views.withdraw_reject, name="withdraw_reject"),
    path("withdraw/paid/<int:id>/", views.withdraw_mark_paid, name="withdraw_mark_paid"),
    path("withdraw/delete/<int:id>/", views.withdraw_delete, name="withdraw_delete"),

    path("request-pay/<int:card_id>/", views.request_pay, name="request_pay"),


    # =====================================================
    # 🏦 LOANS
    # =====================================================
    path("loan/request/", views.request_loan, name="request_loan"),
    path("loan/approve/<int:id>/", views.approve_loan, name="approve_loan"),
    path("loan/reject/<int:id>/", views.reject_loan, name="reject_loan"),
    path("loan/delete/<int:id>/", views.delete_loan, name="delete_loan"),
    path("loan/disburse/<int:id>/", views.disburse_loan, name="disburse_loan"),


    # =====================================================
    # 💰 DEPOSITS
    # =====================================================
    path("deposit/request/", views.request_deposit, name="request_deposit"),


# =====================================================
# 🛡 ADMIN DASHBOARD
# =====================================================

path("secure-admin/", views.admin_dashboard, name="admin_dashboard"),

path(
    "secure-admin/transaction/verify/<int:pk>/",
    views.admin_verify_transaction,
    name="admin_verify_transaction"
),

path(
    "secure-admin/transaction/reject/<int:pk>/",
    views.admin_reject_transaction,
    name="admin_reject_transaction"
),

path(
    "secure-admin/transaction/delete/<int:pk>/",
    views.admin_delete_transaction,
    name="admin_delete_transaction"
),

path(
    "secure-admin/user/<int:user_id>/",
    views.admin_view_user,
    name="admin_view_user"
),

path("secure-admin/user/<int:user_id>/block/", views.admin_block_user, name="admin_block_user"),
path("secure-admin/user/<int:user_id>/delete/", views.admin_delete_user, name="admin_delete_user"),
    # =====================================================
    # 👑 OWNER SYSTEM
    # =====================================================
    path(
    "owner/setup/<str:setup_key>/", views.owner_setup, name="owner_setup"),
    #path("owner/login/", views.owner_login, name="owner_login"),
    path("owner/logout/", views.owner_logout, name="owner_logout"),

    path("owner/dashboard/", views.owner_dashboard, name="owner_dashboard"),

    path("owner/pay-client/<int:user_id>/", views.owner_pay_client, name="owner_pay_client"),
    path("owner/pay-admin/<int:user_id>/", views.owner_pay_admin, name="owner_pay_admin"),
    path("owner/send-notification/", views.owner_send_notification, name="owner_send_notification"),
    path("owner/expense/add/", views.owner_add_expense, name="owner_add_expense"),
path(
    "admin-pending/",
    views.admin_pending,
    name="admin_pending"
),

path(
    "approve-admin/<int:user_id>/",
    views.approve_admin,
    name="approve_admin"
),

path("saving/<int:id>/approve/", views.approve_saving, name="approve_saving"),
    path("saving/<int:id>/delete/", views.delete_saving, name="delete_saving"),
    path("saving/<int:id>/reject/", views.reject_saving, name="reject_saving"),


    # =====================================================
    # 🔔 NOTIFICATIONS
    # =====================================================
    path("notifications/read/", views.mark_notifications_read, name="mark_notifications_read"),
    path("reminders/read/", views.mark_reminders_read, name="mark_reminders_read"),

    # =====================================================
    # 📄 LEGAL PAGES
    # =====================================================
    path("terms/", TemplateView.as_view(template_name="savings/terms.html"), name="terms"),
    path("privacy/", TemplateView.as_view(template_name="savings/privacy.html"), name="privacy"),
    path("disclaimer/", TemplateView.as_view(template_name="savings/disclaimer.html"), name="disclaimer"),


    # =====================================================
    # 📊 REPORTS
    # =====================================================
    path("generate-monthly-report/", views.generate_monthly_report, name="generate_monthly_report"),
    path("financial-statement/download/", views.download_financial_statement, name="download_financial_statement"),




]
