import pytest
from pydantic import ValidationError

from backend.src.modules.user.schemas import UserCreate, UserUpdate


def test_user_create_schema_valid():
    user = UserCreate(
        name="Sumar Assaf",
        username="sumarassaf",
        email="sumar.assaf@university.edu",
        password="SecurePassword123!",
    )
    assert user.email == "sumar.assaf@university.edu"
    assert user.username == "sumarassaf"


def test_user_create_schema_invalid_email():
    with pytest.raises(ValidationError) as exc_info:
        UserCreate(
            name="Sumar Assaf",
            username="sumarassaf",
            email="invalid-email-address",
            password="SecurePassword123!",
        )
    assert "email" in str(exc_info.value)


def test_user_create_schema_missing_password():
    with pytest.raises(ValidationError):
        UserCreate(name="Sumar Assaf", username="sumarassaf", email="user@example.com")


def test_user_update_schema_partial():
    update = UserUpdate(name="Updated Name Only")
    assert update.name == "Updated Name Only"