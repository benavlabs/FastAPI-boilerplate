from sqlalchemy.exc import IntegrityError
from backend.src.modules.common.exceptions import PersistenceError

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import MultipleResultsFound, NoResultFound

from backend.src.modules.common.exceptions import ValidationError
from backend.src.modules.user.exceptions import (
    EmailAlreadyRegisteredError,
    UserExistsError,
    UserNotFoundError,
)
from backend.src.modules.user.schemas import UserCreate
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
    mock.delete = AsyncMock()
    with patch(f"{SERVICE}.crud_users", new=mock):
        yield mock


@pytest.fixture
def auth_and_hash():
    """Mock password validation and hashing used inside create()."""
    mock_auth = MagicMock()
    mock_auth.validate_password = AsyncMock()
    with patch(f"{SERVICE}.auth", new=mock_auth), \
         patch(f"{SERVICE}.get_password_hash_async", new=AsyncMock(return_value="hashed-pw")) as mock_hash:
        yield mock_auth, mock_hash


@pytest.fixture
def new_user():
    return UserCreate(
        name="John Doe",
        username="johndoe",
        email="John@Example.com",
        password="SecurePassword123!",
    )


# ---------- create ----------

@pytest.mark.asyncio
async def test_create_success(service, db, crud, auth_and_hash, new_user):
    """A free email and username creates the user and returns the row."""
    created = {"id": 1, "username": "johndoe", "email": "john@example.com"}
    crud.create.return_value = created

    result = await service.create(new_user, db)

    assert result == created
    crud.create.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_hashes_password_and_lowercases_email(service, db, crud, auth_and_hash, new_user):
    """The stored object must hold the hash, never the plain password."""
    _, mock_hash = auth_and_hash
    crud.create.return_value = {"id": 1}

    await service.create(new_user, db)

    mock_hash.assert_awaited_once_with("SecurePassword123!")
    stored = crud.create.await_args.kwargs["object"]
    assert stored.hashed_password == "hashed-pw"
    assert stored.email == "john@example.com"


@pytest.mark.asyncio
async def test_create_duplicate_email(service, db, crud, auth_and_hash, new_user):
    """An email that already exists raises EmailAlreadyRegisteredError."""
    crud.exists.return_value = True

    with pytest.raises(EmailAlreadyRegisteredError):
        await service.create(new_user, db)

    crud.create.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_duplicate_username(service, db, crud, auth_and_hash, new_user):
    """Email is free but the username is taken, so UserExistsError is raised."""
    crud.exists.side_effect = [False, True]  # first call: email, second: username

    with pytest.raises(UserExistsError):
        await service.create(new_user, db)

    crud.create.assert_not_awaited()


# ---------- get ----------

@pytest.mark.asyncio
async def test_get_by_username_found(service, db, crud):
    crud.get.return_value = {"id": 1, "username": "johndoe"}

    result = await service.get_by_username("johndoe", db)

    assert result["username"] == "johndoe"


@pytest.mark.asyncio
async def test_get_by_username_not_found(service, db, crud):
    crud.get.return_value = None

    with pytest.raises(UserNotFoundError):
        await service.get_by_username("ghost", db)


@pytest.mark.asyncio
async def test_get_by_email_found(service, db, crud):
    crud.get.return_value = {"id": 2, "email": "a@example.com"}

    result = await service.get_by_email("A@Example.com", db)

    assert result["id"] == 2
    assert crud.get.await_args.kwargs["email"] == "a@example.com"


@pytest.mark.asyncio
async def test_get_by_email_not_found(service, db, crud):
    crud.get.return_value = None

    with pytest.raises(UserNotFoundError):
        await service.get_by_email("nobody@example.com", db)


# ---------- delete ----------

@pytest.mark.asyncio
async def test_delete_success(service, db, crud):
    await service.delete(1, db)

    crud.delete.assert_awaited_once_with(db=db, id=1)


@pytest.mark.asyncio
async def test_delete_not_found(service, db, crud):
    crud.delete.side_effect = NoResultFound()

    with pytest.raises(UserNotFoundError):
        await service.delete(999, db)


@pytest.mark.asyncio
async def test_delete_multiple_results(service, db, crud):
    crud.delete.side_effect = MultipleResultsFound()

    with pytest.raises(ValidationError):
        await service.delete(1, db)

# ---------- create: edge paths ----------

@pytest.mark.asyncio
async def test_create_no_row_returned(service, db, crud, auth_and_hash, new_user):
    """If the insert returns nothing, PersistenceError is raised."""
    crud.create.return_value = None

    with pytest.raises(PersistenceError):
        await service.create(new_user, db)


@pytest.mark.asyncio
async def test_create_integrity_error_is_refused(service, db, crud, auth_and_hash, new_user):
    """A race-condition IntegrityError is handed to _refuse_taken_credentials."""
    crud.create.side_effect = IntegrityError("stmt", {}, Exception("dup"))
    refuse = AsyncMock(side_effect=UserExistsError("Username already taken"))

    with patch.object(UserService, "_refuse_taken_credentials", new=refuse):
        with pytest.raises(UserExistsError):
            await service.create(new_user, db)

    refuse.assert_awaited_once()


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