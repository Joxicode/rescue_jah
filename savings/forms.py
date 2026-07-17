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

    username = forms.CharField(
        label="Username",
        help_text="Create a username you will use to login. Example: johntete123",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Enter username (e.g. johntete123)",
                "autocomplete": "username"
            }
        )
    )

    email = forms.EmailField(
        required=False,
        widget=forms.EmailInput(
            attrs={
                "placeholder": "Enter email address (optional)"
            }
        )
    )

    phone_number = forms.CharField(
        required=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Enter phone number"
            }
        )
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

    username = forms.CharField(
        label="Agent Username",
        help_text="Create the username you will use when accessing Rescue Jah Venture.",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Example: agentjoseph01",
                "autocomplete": "username"
            }
        )
    )


    email = forms.EmailField(
        required=False,
        widget=forms.EmailInput(
            attrs={
                "placeholder": "Enter email address (optional)"
            }
        )
    )


    phone_number = forms.CharField(
        required=True,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Enter phone number"
            }
        )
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
