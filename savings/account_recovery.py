
"""
RescueJah Password Recovery
Robase-powered SMS OTP authentication.

Robase generates, sends and verifies OTP codes.
RescueJah stores only the Robase OTP reference.
"""

from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.db import transaction
from django.db.models import F
from django.shortcuts import redirect, render
from django.utils import timezone

from .models import PasswordOTP
from .sms import send_otp, verify_otp


User = get_user_model()

OTP_MINUTES = 15

# Legacy dashboard compatibility.
# Robase OTP codes are never relayed to staff.
NOTE_TITLE = "🔑 Password reset code"

MAX_ATTEMPTS = 5
MAX_REQUESTS_PER_HOUR = 3

# The username typed on the Forgot Password page is kept in the session so the
# reset page can show it by itself. The reset page only asks for the code and
# the new password.
SESSION_KEY = "reset_username"


def normalize_phone(phone):
    """
    Normalize Nigerian phone numbers.

    08012345678 -> 08012345678
    +2348012345678 -> 08012345678
    2348012345678 -> 08012345678
    """

    digits = "".join(
        ch for ch in str(phone or "") if ch.isdigit()
    )

    if digits.startswith("234") and len(digits) == 13:
        digits = "0" + digits[3:]

    return digits


def known_username(request):
    """
    The username to fill in on the Forgot Password page, so the person does
    not have to type it. In order: the client who is logged in, the username
    from the last reset attempt, the username from the last login on this
    device (set by login_view). Only the username is filled in, never the
    phone number.
    """
    user = request.user

    if user.is_authenticated and getattr(user, "role", "") == "client":
        return user.username

    return (
        request.session.get(SESSION_KEY, "")
        or request.COOKIES.get("rj_last_user", "")
    )[:150]


def reset_page(request):
    """The reset page, showing the username that was typed on the previous page."""
    return render(
        request,
        "savings/reset_with_code.html",
        {"reset_username": request.session.get(SESSION_KEY, "")},
    )


def forgot_password(request):

    if request.method == "POST":

        username = request.POST.get("username", "").strip()
        phone = normalize_phone(request.POST.get("phone"))

        # Remembered whether or not the account exists, so the next page
        # looks the same either way and cannot be used to find usernames.
        request.session[SESSION_KEY] = username

        user = User.objects.filter(
            username__iexact=username,
            role="client",
            is_active=True
        ).first()

        if (
            user
            and phone
            and normalize_phone(user.phone_number) == phone
        ):

            now = timezone.now()

            recent_requests = PasswordOTP.objects.filter(
                user=user,
                created_at__gte=now - timedelta(hours=1)
            ).count()

            if recent_requests < MAX_REQUESTS_PER_HOUR:

                result = send_otp(
                    user.phone_number,
                    ttl_seconds=OTP_MINUTES * 60
                )

                if result and result.get("otp_id"):

                    # Invalidate previous active OTP references.
                    PasswordOTP.objects.filter(
                        user=user,
                        used=False
                    ).update(used=True)

                    # Store the Robase reference, never the actual code.
                    PasswordOTP.objects.create(
                        user=user,
                        code_hash="",
                        robase_otp_id=result["otp_id"],
                        expires_at=now + timedelta(
                            minutes=OTP_MINUTES
                        )
                    )

                else:
                    # Count failed requests toward the hourly limit.
                    # Do not create a locally usable OTP.
                    PasswordOTP.objects.create(
                        user=user,
                        code_hash="",
                        robase_otp_id="",
                        expires_at=now + timedelta(
                            minutes=OTP_MINUTES
                        ),
                        used=True
                    )

        # Generic response prevents username/account enumeration.
        messages.info(
            request,
            "If your details match, a verification code will be "
            "sent to your phone. If nothing arrives, please contact support."
        )

        return redirect("reset_with_code")

    return render(
        request,
        "savings/forgot_password.html",
        {"prefill_username": known_username(request)},
    )


def reset_with_code(request):

    if request.method == "POST":

        # The username comes from the Forgot Password step. The typed one is
        # only used when someone opens this page directly ("I already have a code").
        username = (
            request.session.get(SESSION_KEY)
            or request.POST.get("username", "")
        ).strip()

        code = request.POST.get("code", "").strip()

        user = User.objects.filter(
            username__iexact=username,
            role="client",
            is_active=True
        ).first()

        if not user:
            messages.error(
                request,
                "Invalid or expired verification code. "
                "Please request a new one."
            )
            return redirect("forgot_password")

        # Validate the new password before consuming an OTP attempt.
        form = SetPasswordForm(user, {
            "new_password1": request.POST.get("password1", ""),
            "new_password2": request.POST.get("password2", ""),
        })

        if not form.is_valid():

            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)

            return reset_page(request)

        now = timezone.now()

        otp = PasswordOTP.objects.filter(
            user=user,
            used=False,
            robase_otp_id__gt="",
            expires_at__gt=now
        ).order_by("-created_at").first()

        if not otp or otp.attempts >= MAX_ATTEMPTS:

            messages.error(
                request,
                "Code expired or invalid. Please request a new one."
            )

            return redirect("forgot_password")

        # Atomically consume one verification attempt.
        updated = PasswordOTP.objects.filter(
            pk=otp.pk,
            used=False,
            expires_at__gt=now,
            attempts__lt=MAX_ATTEMPTS
        ).update(
            attempts=F("attempts") + 1
        )

        if not updated:

            messages.error(
                request,
                "Code expired or invalid. Please request a new one."
            )

            return redirect("forgot_password")

        otp.refresh_from_db()

        # Ask Robase to verify the submitted code.
        verified = verify_otp(
            otp.robase_otp_id,
            code
        )

        if not verified:

            if otp.attempts >= MAX_ATTEMPTS:
                PasswordOTP.objects.filter(
                    pk=otp.pk
                ).update(used=True)

            messages.error(
                request,
                "Wrong, expired, or invalid code. "
                "Please check your code and try again."
            )

            return reset_page(request)

        # Recheck the OTP under a database lock before changing
        # the password, preventing reuse of a consumed local record.
        with transaction.atomic():

            locked_otp = PasswordOTP.objects.select_for_update().filter(
                pk=otp.pk
            ).first()

            if (
                not locked_otp
                or locked_otp.used
                or locked_otp.expires_at <= timezone.now()
                or locked_otp.attempts > MAX_ATTEMPTS
            ):

                messages.error(
                    request,
                    "This verification code is no longer valid. "
                    "Please request a new one."
                )

                return redirect("forgot_password")

            form.save()

            locked_otp.used = True
            locked_otp.save(update_fields=["used"])

        request.session.pop(SESSION_KEY, None)

        messages.success(
            request,
            "Your password has been changed successfully. "
            "Please log in."
        )

        return redirect("login")

    return reset_page(request)
