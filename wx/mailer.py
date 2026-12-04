"""Sending the report through Amazon SES (API v2), with recipient verification as consent."""
from __future__ import annotations

from botocore.exceptions import BotoCoreError, ClientError


class MailError(Exception):
    """SES refused or could not be reached. Never report "sent" when this is raised."""


class SesMailer:
    def __init__(self, client, sender: str):
        self.client = client
        self.sender = sender

    def status(self, email: str) -> str:
        """'verified', 'pending', 'failed' or 'none' for a recipient address."""
        try:
            identity = self.client.get_email_identity(EmailIdentity=email)
        except ClientError as err:
            if err.response["Error"]["Code"] == "NotFoundException":
                return "none"
            raise MailError(err.response["Error"]["Code"]) from err
        except BotoCoreError as err:
            raise MailError(type(err).__name__) from err
        if identity.get("VerifiedForSendingStatus"):
            return "verified"
        if identity.get("VerificationStatus") == "FAILED":
            return "failed"
        return "pending"

    def start_verification(self, email: str) -> None:
        """SES emails the address a confirmation link. Clicking it is the recipient's consent."""
        try:
            self.client.create_email_identity(EmailIdentity=email)
        except ClientError as err:
            if err.response["Error"]["Code"] != "AlreadyExistsException":
                raise MailError(err.response["Error"]["Code"]) from err
        except BotoCoreError as err:
            raise MailError(type(err).__name__) from err

    def forget(self, email: str) -> None:
        try:
            self.client.delete_email_identity(EmailIdentity=email)
        except ClientError as err:
            if err.response["Error"]["Code"] != "NotFoundException":
                raise MailError(err.response["Error"]["Code"]) from err
        except BotoCoreError as err:
            raise MailError(type(err).__name__) from err

    def send(self, email: str, subject: str, text: str, html: str) -> str:
        """One message, one recipient. Returns the SES message ID."""
        try:
            response = self.client.send_email(
                FromEmailAddress=self.sender,
                Destination={"ToAddresses": [email]},
                Content={"Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {"Text": {"Data": text, "Charset": "UTF-8"},
                             "Html": {"Data": html, "Charset": "UTF-8"}},
                }},
            )
        except ClientError as err:
            raise MailError(err.response["Error"]["Code"]) from err
        except BotoCoreError as err:
            raise MailError(type(err).__name__) from err
        return response["MessageId"]
