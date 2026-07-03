import resend
from django.core.mail.backends.base import BaseEmailBackend

class ResendEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        for message in email_messages:
            resend.Emails.send({
                "from": message.from_email,
                "to": message.to,
                "subject": message.subject,
                "html": message.body,
            })

        return len(email_messages)
