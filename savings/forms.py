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
            "username",
            "email",
            "phone_number",
            "password1",
            "password2",
        )


    def save(self, commit=True):

        user = super().save(commit=False)

        user.role = "client"

        # CLIENT SETTINGS
        user.is_staff = False
        user.is_superuser = False
        user.is_active = True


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
            "username",
            "email",
            "phone_number",
            "password1",
            "password2",
        )


    def save(self, commit=True):

        user = super().save(commit=False)

        user.role = "admin"


        # ADMIN MUST WAIT FOR OWNER APPROVAL
        user.is_staff = False
        user.is_superuser = False
        user.is_active = False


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
            "amount",
            "reason",
            "duration",
        ]





# =====================================================
# 💰 SAVINGS PLAN FORM
# =====================================================

class SavingsCardForm(forms.ModelForm):

    class Meta:

        model = SavingsCard

        fields = [
            "name",
            "description",
            "amount",
            "frequency",
            "active",
        ]
