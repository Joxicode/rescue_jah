import os
import resend
from django.core.mail.backends.base import BaseEmailBackend


class ResendEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        print("🔥 RESEND BACKEND CALLED")

        # Get Resend API key
        api_key = os.getenv("RESEND_API_KEY", "").strip()

        # Check if API key exists
        if not api_key:
            print("❌ RESEND_API_KEY not found.")
            print("RESEND_API_KEY =", repr(os.getenv("RESEND_API_KEY")))
            return 0

        # Set Resend API key
        resend.api_key = api_key

        sent_count = 0

        for message in email_messages:
            print(f"📩 Sending email: {message.subject} -> {message.to}")

            try:
                response = resend.Emails.send({
                    "from": message.from_email,
                    "to": list(message.to),
                    "subject": message.subject,
                    "html": message.body,
                })

                print("✅ RESEND RESPONSE:", response)
                sent_count += 1

            except Exception as e:
                print("❌ RESEND ERROR:", str(e))

        return sent_count
