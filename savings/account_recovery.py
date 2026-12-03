"""
savings/account_recovery.py
Phone-OTP password reset.

The client enters username + phone number. The system makes a 6-digit code
and texts it straight to the number on file (see savings/sms.py). If the text
cannot be sent (provider not set up or down), the code goes to the staff
notification list instead, so staff can phone/WhatsApp the client.
Staff never see the code when the text was sent successfully.
"""
import secrets
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.hashers import check_password, make_password
from django.shortcuts import redirect, render
from django.utils import timezone

from .models import Notification, PasswordOTP
from .sms import send_sms

User = get_user_model()

OTP_MINUTES = 15
MAX_ATTEMPTS = 5
MAX_REQUESTS_PER_HOUR = 3
NOTE_TITLE = "🔑 Password reset code"


def normalize_phone(p):
    """08012345678, +234 801 234 5678 and 2348012345678 all match."""
    digits = "".join(ch for ch in (p or "") if ch.isdigit())
    if digits.startswith("234") and len(digits) == 13:
        digits = "0" + digits[3:]
    return digits


def forgot_password(request):
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        phone = normalize_phone(request.POST.get("phone"))

        user = User.objects.filter(
            username__iexact=username, role="client", is_active=True
        ).first()

        if user and phone and normalize_phone(user.phone_number) == phone:
            now = timezone.now()
            recent = PasswordOTP.objects.filter(
                user=user, created_at__gte=now - timedelta(hours=1)
            ).count()

            if recent < MAX_REQUESTS_PER_HOUR:
                code = f"{secrets.randbelow(10**6):06d}"
                PasswordOTP.objects.filter(user=user, used=False).update(used=True)
                PasswordOTP.objects.create(
                    user=user,
                    code_hash=make_password(code),
                    expires_at=now + timedelta(minutes=OTP_MINUTES),
                )
                sent = send_sms(
                    user.phone_number,
                    f"Rescue Jah Venture: your password reset code is {code}. "
                    f"Valid {OTP_MINUTES} min. If this wasn't you, ignore this. "
                    f"Rescue Jah Team",
                )

                # Fallback: SMS failed, so staff relay the code by phone/WhatsApp
                if not sent:
                    for staff in User.objects.filter(is_staff=True, is_active=True):
                        Notification.objects.create(
                            user=staff,
                            title=NOTE_TITLE,
                            message=(
                                f"{user.username} ({user.phone_number}) asked to reset "
                                f"their password but the text could not be sent. "
                                f"Call or WhatsApp that number, then give the client "
                                f"this code: {code}. Valid for {OTP_MINUTES} minutes."
                            ),
                        )

        # Same message either way, so nobody can test which usernames exist
        messages.info(
            request,
            "If your details match, a 6-digit code is on its way to your phone. "
            "If nothing arrives in 5 minutes, contact support.",
        )
        return redirect("reset_with_code")

    return render(request, "savings/forgot_password.html")


def reset_with_code(request):
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        code = request.POST.get("code", "").strip()

        user = User.objects.filter(
            username__iexact=username, role="client", is_active=True
        ).first()
        otp = None
        if user:
            otp = PasswordOTP.objects.filter(
                user=user, used=False, expires_at__gt=timezone.now()
            ).order_by("-created_at").first()

        if not otp or otp.attempts >= MAX_ATTEMPTS:
            messages.error(request, "Code expired or invalid. Request a new one.")
            return redirect("forgot_password")

        otp.attempts += 1
        otp.save(update_fields=["attempts"])

        if not check_password(code, otp.code_hash):
            messages.error(request, "Wrong code. Please check and try again.")
            return render(request, "savings/reset_with_code.html")

        form = SetPasswordForm(user, {
            "new_password1": request.POST.get("password1", ""),
            "new_password2": request.POST.get("password2", ""),
        })
        if not form.is_valid():
            for errs in form.errors.values():
                for e in errs:
                    messages.error(request, e)
            return render(request, "savings/reset_with_code.html")

        form.save()
        otp.used = True
        otp.save(update_fields=["used"])
        Notification.objects.filter(
            title=NOTE_TITLE, message__startswith=f"{user.username} ("
        ).delete()

        messages.success(request, "Password changed. Please log in.")
        return redirect("login")

    return render(request, "savings/reset_with_code.html")