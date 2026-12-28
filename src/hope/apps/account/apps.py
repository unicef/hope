from django.apps import AppConfig


class AccountConfig(AppConfig):
    name = "hope.apps.account"
    label = "account"

    def ready(self) -> None:
        import hope.apps.account.signals  # noqa
