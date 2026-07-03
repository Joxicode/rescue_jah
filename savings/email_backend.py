import os
import resend
from django.core.mail.backends.base import BaseEmailBackend

class ResendEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):

        print("🔥 RESEND BACKEND CALLED")

        resend.api_key = os.getenv("RESEND_API_KEY")

        for message in email_messages:
            print("📩 EMAIL:", message.subject, message.to)

            try:
                resend.Emails.send({
                    "from": message.from_email,
                    "to": list(message.to),
                    "subject": message.subject,
                    "html": message.body,
                })
            except Exception as e:
                print("❌ RESEND ERROR:", str(e))

        return len(email_messages)
