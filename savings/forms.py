from django import forms
from django.contrib.auth.forms import UserCreationForm
from .models import (
    User,
    LoanRequest,
    SavingsCard,
)


# =====================================================
# 👤 CLIENT SIGNUP FORM
# =====================================================

class ClientSignupForm(UserCreationForm):

    email = forms.EmailField(
        required=False
    )

    phone_number = forms.CharField(
        required=True
    )

    class Meta:

        model = User

        fields = (
            'username',
            'email',
            'phone_number',
            'password1',
            'password2',
        )

    def save(self, commit=True):

        user = super().save(commit=False)

        user.role = "client"

        if commit:
            user.save()

        return user


# =====================================================
# 🛡 ADMIN SIGNUP FORM
# =====================================================

class AdminSignupForm(UserCreationForm):

    email = forms.EmailField(
        required=False
    )

    phone_number = forms.CharField(
        required=True
    )

    class Meta:

        model = User

        fields = (
            'username',
            'email',
            'phone_number',
            'password1',
            'password2',
        )

    def save(self, commit=True):

        user = super().save(commit=False)

        user.role = "admin"

        user.is_staff = True

        if commit:
            user.save()

        return user


# =====================================================
# 🏦 LOAN REQUEST FORM
# =====================================================

class LoanRequestForm(forms.ModelForm):

    class Meta:
        model = LoanRequest
        fields = [
            'amount',
            'reason',
            'duration'   # ✅ ADD THIS
        ]

# =====================================================
# 💰 SAVINGS PLAN FORM
# =====================================================

class SavingsCardForm(forms.ModelForm):

    class Meta:

        model = SavingsCard

        fields = [
            'name',
            'description',
            'amount',
            'frequency',
            'active',
        ]