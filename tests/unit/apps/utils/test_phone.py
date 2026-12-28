import pytest

from extras.test_utils.factories import IndividualFactory
from hope.apps.utils.phone import recalculate_phone_numbers_validity

pytestmark = pytest.mark.django_db


def test_recalculate_phone_numbers_validity_for_existing_individual() -> None:
    individual = IndividualFactory(phone_no="+48555123456", phone_no_alternative="")
    individual.phone_no = "+48555123456"
    individual.phone_no_alternative = "invalid-phone"

    result = recalculate_phone_numbers_validity(individual)

    assert result.phone_no_valid is True
    assert result.phone_no_alternative_valid is False
