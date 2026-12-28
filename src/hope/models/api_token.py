import binascii
import os
from typing import Any

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from hope_api_auth.models import AbstractAPIToken

from hope.apps.account.fields import ChoiceArrayField
from hope.models.business_area import BusinessArea
from hope.models.grant import Grant
from hope.models.user import User


class APIToken(AbstractAPIToken):
    id = models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")
    created = models.DateTimeField(default=timezone.now, verbose_name=_("Created"))
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    key = models.CharField(_("Key"), max_length=40, unique=True, blank=True)
    grants = ChoiceArrayField(
        models.CharField(choices=Grant.choices, max_length=255),
    )
    valid_from = models.DateField(default=timezone.now)
    valid_to = models.DateField(blank=True, null=True)
    valid_for = models.ManyToManyField(BusinessArea)
    allowed_ips = models.CharField(_("IPs"), max_length=200, blank=True, null=True)

    class Meta:
        app_label = "api"
        ordering = ("id",)
        permissions = (("resend_token_email", "Can resend an email with token"),)

    def __str__(self) -> str:
        return f"Token #{self.pk}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self.key:
            self.key = self.generate_key()
        return super().save(*args, **kwargs)

    @classmethod
    def generate_key(cls) -> str:
        return binascii.hexlify(os.urandom(20)).decode()
