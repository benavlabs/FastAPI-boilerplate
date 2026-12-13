from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError, MultipleResultsFound, NoResultFound

from backend.src.modules.common.exceptions import (
    PermissionDeniedError,
    PersistenceError,
    ValidationError,
)
from backend.src.modules.user.exceptions import (
    EmailAlreadyRegisteredError,
    UserExistsError,
    UserNotFoundError,
)
from backend.src.modules.user.permissions import UserPermission
from backend.src.modules.user.schemas import UserCreate, UserUpdate
from backend.src.modules.user.service import UserService

SERVICE = "backend.src.modules.user.service"


@pytest.fixture
def service():
    return UserService()


@pytest.fixture
def db():
    return AsyncMock()


@pytest.fixture
def crud():
    """Replace crud_users with a mock so no real database is touched."""
    mock = MagicMock()
    mock.exists = AsyncMock(return_value=False)
    mock.create = AsyncMock()
    mock.get = AsyncMock()
    mock.get_multi = AsyncMock()
    mock.update = AsyncMock()
    mock.delete = AsyncMock()
    mock.db_delete = AsyncMock()
    with patch(f"{SERVICE}.crud_users", new=mock):
        yield mock


@pytest.fixture
def auth_and_hash():
    mock_auth = MagicMock()
    mock_auth.validate_password = AsyncMock()
    with patch(f"{SERVICE}.auth", new=mock_auth), \
         patch(f"{SERVICE}.get_password_hash_async", new=AsyncMock(return_value="hashed-pw")):
        yield mock_auth


@pytest.fixture
def new_user():
    return UserCreate(
        name="John Doe",
        username="johndoe",
        email="John@Example.com",
        password="SecurePassword123!",
    )


def make_integrity_error():
    return IntegrityError("stmt", {}, Exception("dup"))


class FakeUpdate:
    """Stand-in for UserUpdate that carries an email, to reach the service's email branch."""

    def __init__(self, **fields):
        self._fields = fields

    def model_dump(self, exclude_unset=True):
        return dict(self._fields)


# ---------- create: edge paths ----------

@pytest.mark.asyncio
async def test_create_no_row_returned(service, db, crud, auth_and_hash, new_user):
    crud.create.return_value = None

    with pytest.raises(PersistenceError):
        await service.create(new_user, db)


@pytest.mark.asyncio
async def test_create_integrity_error_is_refused(service, db, crud, auth_and_hash, new_user):
    crud.create.side_effect = make_integrity_error()
    refuse = AsyncMock(side_effect=UserExistsError("Username already taken"))

    with patch.object(UserService, "_refuse_taken_credentials", new=refuse):
        with pytest.raises(UserExistsError):
            await service.create(new_user, db)

    refuse.assert_awaited_once()


# ---------- _refuse_taken_credentials ----------

@pytest.mark.asyncio
async def test_refuse_taken_credentials_email(db):
    with patch(f"{SERVICE}.refused_constraint", return_value="ix_user_email"):
        with pytest.raises(EmailAlreadyRegisteredError):
            await UserService._refuse_taken_credentials(db, make_integrity_error())

    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_refuse_taken_credentials_username(db):
    with patch(f"{SERVICE}.refused_constraint", return_value="ix_user_username"):
        with pytest.raises(UserExistsError):
            await UserService._refuse_taken_credentials(db, make_integrity_error())

    db.rollback.assert_awaited_once()


# ---------- notify_the_address_owner ----------

@pytest.mark.asyncio
async def test_notify_does_nothing_without_email_backend(service):
    mock_auth = MagicMock()
    mock_auth.emails = None
    with patch(f"{SERVICE}.auth", new=mock_auth):
        await service.notify_the_address_owner("a@example.com")  # must not raise


@pytest.mark.asyncio
async def test_notify_sends_to_canonical_address(service):
    mock_auth = MagicMock()
    mock_auth.emails.notify_existing_account = AsyncMock()
    with patch(f"{SERVICE}.auth", new=mock_auth):
        await service.notify_the_address_owner("A@Example.com")

    mock_auth.emails.notify_existing_account.assert_awaited_once_with("a@example.com")


@pytest.mark.asyncio
async def test_notify_swallows_mail_errors(service):
    mock_auth = MagicMock()
    mock_auth.emails.notify_existing_account = AsyncMock(side_effect=RuntimeError("smtp down"))
    with patch(f"{SERVICE}.auth", new=mock_auth):
        await service.notify_the_address_owner("a@example.com")  # must not raise


# ---------- get_paginated ----------

@pytest.mark.asyncio
async def test_get_paginated_success(service, db, crud):
    crud.get_multi.return_value = {"data": [], "count": 0, "has_more": False}

    result = await service.get_paginated(db, skip=5, limit=10)

    assert result["count"] == 0
    kwargs = crud.get_multi.await_args.kwargs
    assert kwargs["offset"] == 5
    assert kwargs["limit"] == 10
    assert kwargs["is_deleted"] is False


@pytest.mark.asyncio
async def test_get_paginated_requires_session(service, crud):
    with pytest.raises(ValueError):
        await service.get_paginated(None)


# ---------- get including soft-deleted ----------

@pytest.mark.asyncio
async def test_get_active_and_inactive_found(service, db, crud):
    crud.get.return_value = {"id": 3, "username": "olduser", "is_deleted": True}

    result = await service.get_active_and_inactive_by_username("olduser", db)

    assert result["is_deleted"] is True
    assert "is_deleted" not in crud.get.await_args.kwargs


@pytest.mark.asyncio
async def test_get_active_and_inactive_not_found(service, db, crud):
    crud.get.return_value = None

    with pytest.raises(UserNotFoundError):
        await service.get_active_and_inactive_by_username("ghost", db)


# ---------- update ----------

EXISTING = {"id": 1, "email": "old@example.com", "username": "oldname"}


@pytest.mark.asyncio
async def test_update_user_not_found(service, db, crud):
    crud.get.return_value = None

    with pytest.raises(UserNotFoundError):
        await service.update(1, UserUpdate(name="New Name"), db)


@pytest.mark.asyncio
async def test_update_name_only(service, db, crud):
    crud.get.return_value = EXISTING
    crud.update.return_value = {"id": 1, "name": "New Name"}

    result = await service.update(1, UserUpdate(name="New Name"), db)

    assert result["name"] == "New Name"
    crud.exists.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_email_taken(service, db, crud):
    crud.get.return_value = EXISTING
    crud.exists.return_value = True

    with pytest.raises(UserExistsError):
        await service.update(1, FakeUpdate(email="taken@example.com"), db)

    crud.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_email_change_clears_verification(service, db, crud):
    crud.get.return_value = EXISTING
    crud.update.return_value = {"id": 1}

    await service.update(1, FakeUpdate(email="New@Example.com"), db)

    sent = crud.update.await_args.kwargs["object"]
    assert sent["email"] == "new@example.com"
    assert sent["email_verified"] is False


@pytest.mark.asyncio
async def test_update_same_email_skips_uniqueness_check(service, db, crud):
    crud.get.return_value = EXISTING
    crud.update.return_value = {"id": 1}

    await service.update(1, FakeUpdate(email="old@example.com"), db)

    crud.exists.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_username_taken(service, db, crud):
    crud.get.return_value = EXISTING
    crud.exists.return_value = True

    with pytest.raises(UserExistsError):
        await service.update(1, UserUpdate(username="takenname"), db)


@pytest.mark.asyncio
async def test_update_username_free(service, db, crud):
    crud.get.return_value = EXISTING
    crud.update.return_value = {"id": 1, "username": "freename"}

    result = await service.update(1, UserUpdate(username="freename"), db)

    assert result["username"] == "freename"


@pytest.mark.asyncio
async def test_update_row_vanishes(service, db, crud):
    """The update itself returns nothing, so the user is reported missing."""
    crud.get.return_value = EXISTING
    crud.update.return_value = None

    with pytest.raises(UserNotFoundError):
        await service.update(1, UserUpdate(name="New Name"), db)


# ---------- permission checks ----------

@pytest.mark.asyncio
async def test_check_update_permission_superuser(service):
    assert await service.check_update_permission({"username": "a"}, "b", is_superuser=True) is True


@pytest.mark.asyncio
async def test_check_update_permission_self(service):
    assert await service.check_update_permission({"username": "a"}, "a", is_superuser=False) is True


@pytest.mark.asyncio
async def test_check_update_permission_other_user(service):
    assert await service.check_update_permission({"username": "a"}, "b", is_superuser=False) is False


@pytest.mark.asyncio
async def test_verify_user_permission_allowed(service):
    await service.verify_user_permission({"username": "a"}, "a", is_superuser=False)  # no error


@pytest.mark.asyncio
async def test_verify_user_permission_denied(service):
    with pytest.raises(PermissionDeniedError):
        await service.verify_user_permission({"username": "a"}, "b", "delete", is_superuser=False)


@pytest.mark.asyncio
async def test_verify_update_permission_self_unscoped(service):
    await service.verify_update_permission(
        {"username": "a"}, "a", [], is_superuser=False, scoped=False
    )


@pytest.mark.asyncio
async def test_verify_update_permission_scoped_with_permission(service):
    await service.verify_update_permission(
        {"username": "a"}, "b", [UserPermission.UPDATE.value], is_superuser=False, scoped=True
    )


@pytest.mark.asyncio
async def test_verify_update_permission_scoped_self_without_permission(service):
    """A scoped credential reaches no profile without user.update, even its own."""
    with pytest.raises(PermissionDeniedError):
        await service.verify_update_permission(
            {"username": "a"}, "a", [], is_superuser=False, scoped=True
        )


@pytest.mark.asyncio
async def test_verify_update_permission_other_user_denied(service):
    with pytest.raises(PermissionDeniedError):
        await service.verify_update_permission(
            {"username": "a"}, "b", [], is_superuser=False, scoped=False
        )


def test_is_self_or_superuser(service):
    assert service.is_self_or_superuser({"username": "a"}, "b", is_superuser=True) is True
    assert service.is_self_or_superuser({"username": "a"}, "a", is_superuser=False) is True
    assert service.is_self_or_superuser({"username": "a"}, "b", is_superuser=False) is False


def test_privilege_escalation_target_is_superuser(service):
    with pytest.raises(PermissionDeniedError):
        service.verify_no_privilege_escalation(
            {"is_superuser": True}, UserUpdate(name="Some Name"), ["x"], ["x"]
        )


def test_privilege_escalation_target_has_more_permissions(service):
    with pytest.raises(PermissionDeniedError):
        service.verify_no_privilege_escalation(
            {"is_superuser": False}, UserUpdate(name="Some Name"), ["x"], ["x", "y"]
        )


def test_privilege_escalation_allowed_for_weaker_target(service):
    service.verify_no_privilege_escalation(
        {"is_superuser": False}, UserUpdate(name="Some Name"), ["x", "y"], ["x"]
    )  # no error


# ---------- permanent_delete ----------

@pytest.mark.asyncio
async def test_permanent_delete_success(service, db, crud):
    await service.permanent_delete(1, db)

    crud.db_delete.assert_awaited_once_with(db=db, id=1)


@pytest.mark.asyncio
async def test_permanent_delete_not_found(service, db, crud):
    crud.db_delete.side_effect = NoResultFound()

    with pytest.raises(UserNotFoundError):
        await service.permanent_delete(999, db)


@pytest.mark.asyncio
async def test_permanent_delete_multiple_results(service, db, crud):
    crud.db_delete.side_effect = MultipleResultsFound()

    with pytest.raises(ValidationError):
        await service.permanent_delete(1, db)


# ---------- anonymize_user ----------

@pytest.mark.asyncio
async def test_anonymize_user_success(service, db, crud):
    crud.get.return_value = {"id": 1}

    await service.anonymize_user(1, db)

    crud.update.assert_awaited_once()
    assert crud.update.await_args.kwargs["commit"] is False
    crud.delete.assert_awaited_once_with(db=db, id=1)


@pytest.mark.asyncio
async def test_anonymize_user_not_found(service, db, crud):
    crud.get.return_value = None

    with pytest.raises(UserNotFoundError):
        await service.anonymize_user(1, db)

    crud.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_anonymize_user_no_result_found(service, db, crud):
    crud.get.side_effect = NoResultFound()

    with pytest.raises(UserNotFoundError):
        await service.anonymize_user(1, db)


@pytest.mark.asyncio
async def test_anonymize_user_other_integrity_error_is_reraised(service, db, crud):
    crud.get.return_value = {"id": 1}
    crud.update.side_effect = make_integrity_error()

    with patch(f"{SERVICE}.refused_constraint", return_value="some_other_index"):
        with pytest.raises(IntegrityError):
            await service.anonymize_user(1, db)

    db.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_anonymize_user_retries_on_name_collision(service, db, crud):
    crud.get.return_value = {"id": 1}
    crud.update.side_effect = [make_integrity_error(), None]

    with patch(f"{SERVICE}.refused_constraint", return_value="ix_user_username"):
        await service.anonymize_user(1, db)

    assert crud.update.await_count == 2
    crud.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_anonymize_user_gives_up_after_three_collisions(service, db, crud):
    crud.get.return_value = {"id": 1}
    crud.update.side_effect = make_integrity_error()

    with patch(f"{SERVICE}.refused_constraint", return_value="ix_user_username"):
        with pytest.raises(PersistenceError):
            await service.anonymize_user(1, db)

    assert crud.update.await_count == 3


# ---------- anonymization helpers ----------

def test_anonymized_username_format():
    name = UserService._anonymized_username(42)

    assert name.startswith("deleted-42-")
    assert len(name.split("-")[-1]) == 12


def test_anonymized_username_is_random():
    assert UserService._anonymized_username(1) != UserService._anonymized_username(1)


def test_anonymized_values_hide_personal_data(service):
    values = service._anonymized_values(7)

    assert values.name == "[DELETED]"
    assert values.username.startswith("deleted-7-")
    assert values.hashed_password == "DELETED_INVALID_HASH"
    assert values.is_superuser is False