from django.apps import AppConfig


class ApiConfig(AppConfig):
    name = "hope.api"


class HopeApiAuthConfig(AppConfig):
    name = "hope_api_auth"
    default_auto_field = "django.db.models.AutoField"
