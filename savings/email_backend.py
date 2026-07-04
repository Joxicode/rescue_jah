import os
import resend
from django.core.mail.backends.base import BaseEmailBackend


class ResendEmailBackend(BaseEmailBackend):

    def send_messages(self, email_messages):

        print("🔥 RESEND BACKEND CALLED")

        # ✅ FIX 1: remove hidden spaces/newlines from env variable
        api_key = os.getenv("RESEND_API_KEY", "").strip()

        # Optional safety check
        if not api_key:
            print("❌ RESEND API KEY NOT FOUND")
            return 0
            print("RESEND_API_KEY =", repr(api_key))
            print("ENV RESEND =", repr(os.getenv("RESEND_API_KEY")))
            print("ENV CLOUDINARY =", repr(os.getenv("CLOUDINARY_API_KEY")))
        resend.api_key = api_key

        for message in email_messages:

            print("📩 EMAIL:", message.subject, message.to)

            try:
                # ✅ FIX 2: ensure clean email payload
                response = resend.Emails.send({
                    "from": message.from_email,
                    "to": list(message.to),
                    "subject": message.subject,
                    "html": message.body,
                })

                print("✅ RESEND SENT:", response)

            except Exception as e:
                print("❌ RESEND ERROR:", str(e))

        return len(email_messages)
