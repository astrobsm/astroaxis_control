from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from app.db import get_session
from app.models import User, UserSession, AuditLog, RolePermission, UserModuleAccess, user_warehouses, Warehouse
from sqlalchemy import delete, and_
from pydantic import BaseModel, EmailStr, Field
from typing import Optional
from uuid import UUID
import uuid
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import secrets
import bcrypt
from jose import jwt, JWTError
from app.services.geocoding import reverse_geocode

router = APIRouter(prefix="/api/auth", tags=["authentication"])

# Configuration
# SECRET_KEY must come from the environment. There is deliberately no default:
# a shared fallback lets anyone with repo access forge admin tokens, and a
# per-process random fallback breaks multi-worker deployments (a token minted
# by one worker is rejected by the next). Fail loudly at import instead.
SECRET_KEY = os.getenv("SECRET_KEY") or os.getenv("JWT_SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY is not set. Generate one with "
        "`python -c \"import secrets; print(secrets.token_urlsafe(64))\"` "
        "and set it in the environment before starting the application."
    )
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "480"))

# Pydantic schemas
class UserRegister(BaseModel):
    email: EmailStr
    password: str
    full_name: str
    role: str = "sales_staff"
    phone: Optional[str] = None
    department: Optional[str] = None

class UserLogin(BaseModel):
    email: EmailStr
    password: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    accuracy: Optional[float] = None

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict

class PasswordChange(BaseModel):
    old_password: str
    new_password: str

# Utility functions
def _bcrypt_input(password: str) -> bytes:
    """Normalise a password to <=72 bytes for bcrypt.

    bcrypt silently truncates at 72 bytes, which would make two long
    passwords sharing a 72-byte prefix interchangeable. SHA-256 the input
    first so the full password always contributes to the hash.
    """
    return hashlib.sha256(password.encode("utf-8")).hexdigest().encode("ascii")


def hash_password(password: str) -> str:
    """Hash a password with bcrypt (salted, work factor 12)."""
    return bcrypt.hashpw(_bcrypt_input(password), bcrypt.gensalt(rounds=12)).decode()


def is_legacy_hash(hashed_password: str) -> bool:
    """True for the old unsalted SHA-256 hex digests (64 hex chars)."""
    return len(hashed_password) == 64 and all(
        c in "0123456789abcdef" for c in hashed_password.lower()
    )


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against either a bcrypt or a legacy SHA-256 hash.

    Legacy hashes are accepted so existing accounts keep working; callers
    should re-hash with bcrypt on successful login (see needs_rehash).
    """
    if not hashed_password:
        return False
    if is_legacy_hash(hashed_password):
        legacy = hashlib.sha256(plain_password.encode()).hexdigest()
        return hmac.compare_digest(legacy, hashed_password.lower())
    try:
        return bcrypt.checkpw(_bcrypt_input(plain_password), hashed_password.encode())
    except (ValueError, TypeError):
        return False


def needs_rehash(hashed_password: str) -> bool:
    """True if the stored hash should be upgraded to bcrypt on next login."""
    return is_legacy_hash(hashed_password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    """Create JWT access token"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

def decode_token(token: str) -> dict:
    """Decode JWT token"""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")


# ---------------------------------------------------------------------------
# Reusable authentication / authorization dependencies
#
# These re-load the User row on every request rather than trusting the JWT's
# claims. A token minted before an account was locked, deactivated, or demoted
# would otherwise keep its old privileges until it expired.
# ---------------------------------------------------------------------------

_bearer = HTTPBearer(auto_error=False)


async def require_authenticated_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: AsyncSession = Depends(get_session),
) -> User:
    """Resolve the authenticated user, or raise 401."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_token(credentials.credentials)

    # A meeting guest pass is NOT a user session, and must never be mistaken
    # for one. It is already signed with a different key, so it cannot reach
    # this line with a valid signature -- this second check exists so that a
    # deployment which ever set both secrets to the same value still refuses
    # it. One of those is a configuration mistake waiting to happen; two is a
    # mistake that has to be made twice.
    if payload.get("typ") == "meeting_guest":
        raise HTTPException(
            status_code=401,
            detail="A meeting pass cannot be used to sign in.")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    try:
        user_uuid = UUID(str(user_id))
    except (ValueError, AttributeError):
        raise HTTPException(status_code=401, detail="Invalid token")

    result = await db.execute(select(User).where(User.id == user_uuid))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="User no longer exists")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is inactive")
    if user.is_locked:
        raise HTTPException(status_code=403, detail="Account is locked")
    return user


def require_roles(*roles: str):
    """Dependency factory restricting a route to the given roles."""
    allowed = set(roles)

    async def _guard(user: User = Depends(require_authenticated_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to perform this action",
            )
        return user

    return _guard


require_admin = require_roles("admin")


def require_module_access(module_key: str, *, allow_roles: tuple = ()):
    """Admin, a named role, or anybody an admin has granted this module.

    The access grid writes `user_module_access`; this reads it. Before this
    existed the grid governed only the sidebar, so a granted module opened a
    screen whose every action answered 403 -- the user could see the work and
    not do it.

    Absence is not permission: a module with no row stored is refused. The
    only defaults are admin, and any role named in `allow_roles`.

    Every action reached through this is still recorded by name on the row it
    writes, and by the audit trail with who, where and when. Widening who may
    act does not widen who may act anonymously.
    """
    async def _guard(
        user: User = Depends(require_authenticated_user),
        db: AsyncSession = Depends(get_session),
    ) -> User:
        role = (getattr(user, "role", "") or "").lower()
        if role == "admin" or role in {r.lower() for r in allow_roles}:
            return user

        granted = (await db.execute(
            select(UserModuleAccess).where(
                UserModuleAccess.user_id == user.id,
                UserModuleAccess.module_key == module_key,
            )
        )).scalar_one_or_none()

        if granted is not None and granted.is_granted:
            return user

        raise HTTPException(
            status_code=403,
            detail=(f"You do not have access to {module_key}. An "
                    f"administrator can grant it under Settings -> Module "
                    f"Access Control."),
        )

    return _guard

# Who may see the distributor register and everything hanging off it:
# territories, applications, sell-through, performance and the command centre.
#
# A distributor record carries the company's commercial position -- what a
# distributor owes, what they claim to have sold, what they are paid, where they
# are failing. That is not information every staff login needs, and "everyone can
# see everything" stops being defensible the moment a distributor's own staff or
# a departing employee has an account.
#
# DELIBERATELY NOT INCLUDED:
#   marketer          -- a marketer works a patch; the distributor register,
#                        their margins and their performance reviews are not
#                        theirs to read.
#   production_staff  -- no commercial involvement.
#   warehouse_*       -- they need BATCHES and RECALLS (which stay open to
#                        every authenticated user, because a picker has to know
#                        which batch to take and a recall has to be collected by
#                        whoever is in the warehouse), but not the register.
DISTRIBUTION_ROLES = ("admin", "sales_staff", "customer_care")
require_distribution_access = require_roles(*DISTRIBUTION_ROLES)


# Register new user
@router.post("/register")
async def register(user_data: UserRegister, db: AsyncSession = Depends(get_session)):
    """Register a new user"""
    valid_roles = ["admin", "sales_staff", "marketer", "customer_care", "production_staff", "warehouse_logistics", "factory_supervisor"]
    if user_data.role not in valid_roles:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(valid_roles)}")

    # Self-registration must never grant privileged roles. An admin can
    # promote the account afterwards via PUT /users/{id}/role, which is
    # itself admin-guarded.
    if user_data.role == "admin":
        raise HTTPException(
            status_code=403,
            detail="The admin role cannot be self-assigned. Register with a "
                   "standard role; an administrator can promote the account.",
        )

    result = await db.execute(select(User).where(User.email == user_data.email))
    existing_user = result.scalar_one_or_none()

    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")

    new_user = User(
        id=uuid.uuid4(),
        email=user_data.email,
        hashed_password=hash_password(user_data.password),
        full_name=user_data.full_name,
        role=user_data.role,
        phone=user_data.phone,
        department=user_data.department,
        is_active=False,  # Users start as pending approval
        is_locked=False,
        failed_login_attempts=0,
        two_factor_enabled=False
    )
    
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)
    
    # Create audit log AFTER user is committed
    audit_log = AuditLog(
        id=uuid.uuid4(),
        user_id=new_user.id,
        action="USER_REGISTERED",
        module="auth",
        details=f"New user registered: {user_data.email} with role {user_data.role}"
    )
    db.add(audit_log)
    await db.commit()
    
    return {
        "success": True,
        "message": "Registration successful! Your account is pending approval by an administrator.",
        "user": {
            "id": str(new_user.id),
            "email": new_user.email,
            "full_name": new_user.full_name,
            "role": new_user.role
        }
    }

# Login
@router.post("/login", response_model=TokenResponse)
async def login(credentials: UserLogin, request: Request, db: AsyncSession = Depends(get_session)):
    """Authenticate user and return access token"""
    result = await db.execute(select(User).where(User.email == credentials.email))
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    
    if user.is_locked:
        raise HTTPException(status_code=403, detail="Account is locked. Contact administrator.")
    
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is inactive. Contact administrator.")
    
    if not verify_password(credentials.password, user.hashed_password):
        user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
        
        if user.failed_login_attempts >= 5:
            user.is_locked = True
            await db.commit()
            raise HTTPException(status_code=403, detail="Account locked due to too many failed login attempts")
        
        await db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password")
    
    user.failed_login_attempts = 0
    user.last_login = datetime.now(timezone.utc)

    # Transparently upgrade legacy SHA-256 hashes now that we have the
    # plaintext in hand -- existing accounts migrate to bcrypt on first login.
    if needs_rehash(user.hashed_password):
        user.hashed_password = hash_password(credentials.password)

    access_token = create_access_token(
        data={"sub": str(user.id), "email": user.email, "role": user.role}
    )

    session_token = secrets.token_urlsafe(32)
    user_session = UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token=session_token,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    db.add(user_session)
    
    audit_log = AuditLog(
        id=uuid.uuid4(),
        user_id=user.id,
        action="USER_LOGIN",
        module="auth",
        details=f"User logged in: {user.email}",
        ip_address=(request.client.host if request and request.client else None),
        user_agent=(request.headers.get('user-agent') if request else None),
    )
    db.add(audit_log)
    
    await db.commit()

    # Best-effort geo enrichment for this audit log entry
    if credentials.latitude is not None and credentials.longitude is not None:
        try:
            address = await reverse_geocode(credentials.latitude, credentials.longitude)
            await db.execute(text(
                "UPDATE audit_logs SET latitude=:lat, longitude=:lng, accuracy=:acc, "
                "location_address=:addr WHERE id=:id"
            ), {
                'lat': credentials.latitude, 'lng': credentials.longitude,
                'acc': credentials.accuracy, 'addr': address,
                'id': audit_log.id,
            })
            await db.commit()
        except Exception:
            await db.rollback()
    
    # Fetch module access for user
    access_result = await db.execute(
        select(UserModuleAccess).where(UserModuleAccess.user_id == user.id)
    )
    access_rows = access_result.scalars().all()
    access_map = {r.module_key: r.is_granted for r in access_rows}
    is_admin = user.role == 'admin'
    all_mods = [
        'dashboard','staff','attendance','products','rawMaterials','stockManagement',
        'production','productionCompletions','consumables','machinesEquipment','sales',
        'paymentTracking','procurement','logistics','marketing','hrCustomerCare',
        'reports','financial','userManagement','settings'
    ]
    module_access = {m: access_map.get(m, True if is_admin else (m == 'dashboard')) for m in all_mods}
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "department": user.department,
            "phone": user.phone,
            "module_access": module_access,
            # Whether this person still has to choose the six-digit PIN
            # they will use to authorise transactions. Both sign-in routes
            # report it, because somebody who signs in by phone number has
            # exactly the same goods to release.
            "transaction_pin": await _pin_prompt(db, user),
        }
    }

async def _pin_prompt(session, user) -> dict:
    """What the app needs at sign-in to decide whether to ask for a PIN.

    Never fails a login. Somebody locked out of the app because the PIN
    table could not be read would be a worse problem than the one this
    solves.
    """
    try:
        from app.services import transaction_pin
        st = await transaction_pin.status(session, user=user)
        # needs_staff_code and the outstanding count must survive the trip:
        # without them the dialog shows no staff-code field, and for the
        # shared logins that cover most of this factory that makes the
        # prompt impossible to satisfy.
        return {"applies": st["applies"], "is_set": st["is_set"],
                "must_set": st.get("must_set", False),
                "must_change": st.get("must_change", False),
                "linked": st.get("linked", True),
                "needs_staff_code": st.get("needs_staff_code", False),
                "staff_without_pin": st.get("staff_without_pin"),
                "staff_name": st.get("staff_name")}
    except Exception:  # noqa: BLE001
        return {"applies": False, "is_set": True, "must_set": False,
                "must_change": False}


# Phone-based Login
class PhoneLogin(BaseModel):
    phone: str
    password: str
    role: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    accuracy: Optional[float] = None

@router.post("/login-phone", response_model=TokenResponse)
async def login_phone(credentials: PhoneLogin, request: Request, db: AsyncSession = Depends(get_session)):
    """Authenticate user by phone number, password, and role"""
    result = await db.execute(
        select(User).where(
            User.phone == credentials.phone,
            User.role == credentials.role
        )
    )
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=401, detail="Invalid phone, password, or role")
    
    if user.is_locked:
        raise HTTPException(status_code=403, detail="Account is locked. Contact administrator.")
    
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is inactive. Contact administrator.")
    
    if not verify_password(credentials.password, user.hashed_password):
        user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
        
        if user.failed_login_attempts >= 5:
            user.is_locked = True
            await db.commit()
            raise HTTPException(status_code=403, detail="Account locked due to too many failed login attempts")
        
        await db.commit()
        raise HTTPException(status_code=401, detail="Invalid phone, password, or role")
    
    user.failed_login_attempts = 0
    user.last_login = datetime.now(timezone.utc)

    # Transparently upgrade legacy SHA-256 hashes now that we have the
    # plaintext in hand -- existing accounts migrate to bcrypt on first login.
    if needs_rehash(user.hashed_password):
        user.hashed_password = hash_password(credentials.password)

    access_token = create_access_token(
        data={"sub": str(user.id), "email": user.email, "role": user.role}
    )

    session_token = secrets.token_urlsafe(32)
    user_session = UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token=session_token,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    db.add(user_session)
    
    audit_log = AuditLog(
        id=uuid.uuid4(),
        user_id=user.id,
        action="USER_LOGIN_PHONE",
        module="auth",
        details=f"User logged in via phone: {user.phone} with role {user.role}",
        ip_address=(request.client.host if request and request.client else None),
        user_agent=(request.headers.get('user-agent') if request else None),
    )
    db.add(audit_log)
    
    await db.commit()

    # Best-effort geo enrichment
    if credentials.latitude is not None and credentials.longitude is not None:
        try:
            address = await reverse_geocode(credentials.latitude, credentials.longitude)
            await db.execute(text(
                "UPDATE audit_logs SET latitude=:lat, longitude=:lng, accuracy=:acc, "
                "location_address=:addr WHERE id=:id"
            ), {
                'lat': credentials.latitude, 'lng': credentials.longitude,
                'acc': credentials.accuracy, 'addr': address,
                'id': audit_log.id,
            })
            await db.commit()
        except Exception:
            await db.rollback()
    
    # Fetch module access for user
    access_result = await db.execute(
        select(UserModuleAccess).where(UserModuleAccess.user_id == user.id)
    )
    access_rows = access_result.scalars().all()
    access_map = {r.module_key: r.is_granted for r in access_rows}
    is_admin = user.role == 'admin'
    all_mods = [
        'dashboard','staff','attendance','products','rawMaterials','stockManagement',
        'production','productionCompletions','consumables','machinesEquipment','sales',
        'paymentTracking','procurement','logistics','marketing','hrCustomerCare',
        'reports','financial','userManagement','settings'
    ]
    module_access = {m: access_map.get(m, True if is_admin else (m == 'dashboard')) for m in all_mods}
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "department": user.department,
            "phone": user.phone,
            "module_access": module_access,
            # Whether this person still has to choose the six-digit PIN
            # they will use to authorise transactions. Both sign-in routes
            # report it, because somebody who signs in by phone number has
            # exactly the same goods to release.
            "transaction_pin": await _pin_prompt(db, user),
        }
    }

# Logout
class LogoutRequest(BaseModel):
    token: str

@router.post("/logout")
async def logout(request: LogoutRequest, db: AsyncSession = Depends(get_session)):
    """Logout user by invalidating session token"""
    result = await db.execute(select(UserSession).where(UserSession.token == request.token))
    session = result.scalar_one_or_none()
    
    if session:
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=session.user_id,
            action="USER_LOGOUT",
            module="auth",
            details="User logged out"
        )
        db.add(audit_log)
        
        await db.delete(session)
        await db.commit()
    
    return {"success": True, "message": "Logged out successfully"}

# Get current user
@router.get("/me")
async def get_current_user(token: str, db: AsyncSession = Depends(get_session)):
    """Get current user information from token"""
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid token")
        
        result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        return {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "department": user.department,
            "phone": user.phone,
            "is_active": user.is_active,
            "last_login": user.last_login.isoformat() if user.last_login else None
        }
    except Exception as e:
        raise HTTPException(status_code=401, detail=str(e))

# Change password
@router.post("/change-password")
async def change_password(
    password_data: PasswordChange,
    token: str,
    db: AsyncSession = Depends(get_session)
):
    """Change user password"""
    payload = decode_token(token)
    user_id = payload.get("sub")
    
    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if not verify_password(password_data.old_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Old password is incorrect")
    
    user.hashed_password = hash_password(password_data.new_password)
    
    audit_log = AuditLog(
        id=uuid.uuid4(),
        user_id=user.id,
        action="PASSWORD_CHANGED",
        module="auth",
        details="User changed password"
    )
    db.add(audit_log)
    
    await db.commit()
    
    return {"success": True, "message": "Password changed successfully"}

# Check permissions
@router.post("/check-permission")
async def check_permission(
    module: str,
    action: str,
    token: str,
    db: AsyncSession = Depends(get_session)
):
    """Check if user has permission for module and action"""
    payload = decode_token(token)
    user_id = payload.get("sub")
    
    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if user.role == "admin":
        return {"has_permission": True}
    
    result = await db.execute(
        select(RolePermission).where(
            RolePermission.role == user.role,
            RolePermission.module == module
        )
    )
    permission = result.scalar_one_or_none()
    
    if not permission:
        return {"has_permission": False}
    
    action_map = {
        "view": permission.can_view,
        "create": permission.can_create,
        "edit": permission.can_edit,
        "delete": permission.can_delete,
        "approve": permission.can_approve
    }
    
    has_permission = action_map.get(action, False)
    
    return {"has_permission": has_permission}


# User Management Endpoints
@router.get("/users")
async def list_all_users(db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Get all users with their status"""
    try:
        result = await db.execute(
            select(User).order_by(User.created_at.desc())
        )
        users = result.scalars().all()
        
        return [{
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "department": user.department,
            "phone": user.phone,
            "is_active": user.is_active,
            "is_locked": user.is_locked,
            "created_at": user.created_at.isoformat() if user.created_at else None
        } for user in users]
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error fetching users: {str(e)}")


@router.post("/users/{user_id}/approve")
async def approve_user(user_id: UUID, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Approve a pending user registration"""
    try:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        user.is_active = True
        
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user.id,
            action="USER_APPROVED",
            module="auth",
            details=f"User {user.email} approved by administrator"
        )
        db.add(audit_log)
        
        await db.commit()
        
        return {
            "success": True,
            "message": f"User {user.email} has been approved and activated"
        }
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error approving user: {str(e)}")


@router.post("/users/{user_id}/reject")
async def reject_user(user_id: UUID, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Reject and delete a pending user registration"""
    try:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        email = user.email
        
        await db.delete(user)
        await db.commit()
        
        return {
            "success": True,
            "message": f"User registration for {email} has been rejected and removed"
        }
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error rejecting user: {str(e)}")


@router.post("/users/{user_id}/toggle-lock")
async def toggle_user_lock(user_id: UUID, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Lock or unlock a user account"""
    try:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        user.is_locked = not user.is_locked
        action = "LOCKED" if user.is_locked else "UNLOCKED"
        
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user.id,
            action=f"USER_{action}",
            module="auth",
            details=f"User {user.email} {action.lower()} by administrator"
        )
        db.add(audit_log)
        
        await db.commit()
        
        return {
            "success": True,
            "message": f"User {user.email} has been {action.lower()}",
            "is_locked": user.is_locked
        }
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error toggling user lock: {str(e)}")


@router.post("/users/{user_id}/deactivate")
async def deactivate_user(user_id: UUID, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Deactivate an active user account"""
    try:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        user.is_active = False
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user.id,
            action="USER_DEACTIVATED",
            module="auth",
            details=f"User {user.email} deactivated by administrator"
        )
        db.add(audit_log)
        await db.commit()
        return {"success": True, "message": f"User {user.email} has been deactivated"}
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error deactivating user: {str(e)}")


class UpdateRoleRequest(BaseModel):
    role: str

@router.put("/users/{user_id}/role")
async def update_user_role(user_id: UUID, body: UpdateRoleRequest, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Update a user's role"""
    valid_roles = ["admin", "sales_staff", "marketer", "customer_care", "production_staff", "warehouse_logistics", "factory_supervisor"]
    if body.role not in valid_roles:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(valid_roles)}")
    try:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        old_role = user.role
        user.role = body.role
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user.id,
            action="USER_ROLE_CHANGED",
            module="auth",
            details=f"User {user.email} role changed from {old_role} to {body.role}"
        )
        db.add(audit_log)
        await db.commit()
        return {"success": True, "message": f"User {user.email} role changed to {body.role}"}
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error updating role: {str(e)}")


@router.post("/users/{user_id}/reset-password")
async def admin_reset_password(user_id: UUID, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Reset user password to a temporary default (user must change on next login)"""
    try:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        temp_password = "Welcome@123"
        user.hashed_password = hash_password(temp_password)
        user.failed_login_attempts = 0
        user.is_locked = False
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user.id,
            action="PASSWORD_RESET_BY_ADMIN",
            module="auth",
            details=f"Password reset for {user.email} by administrator"
        )
        db.add(audit_log)
        await db.commit()
        return {"success": True, "message": f"Password for {user.email} reset to temporary password: {temp_password}"}
    except HTTPException:
        raise
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error resetting password: {str(e)}")


# ======================== MODULE ACCESS MANAGEMENT ========================

ALL_MODULES = [
    # Generated from the sidebar in AppMain.js, in menu order.
    # A module missing from here cannot be granted to anybody.
    # Main
    'dashboard',
    'calendar',
    # Products & Materials
    'products',
    'rawMaterials',
    'stockManagement',
    # Operations
    'production',
    'productionOrders',
    'productionRuns',
    'productionTasks',
    'productionCompletions',
    'procurement',
    'machinesEquipment',
    'consumables',
    'consumptionAnalytics',
    'transfers',
    'receiveTransfers',
    'damagedTransfers',
    'returns',
    # Quality & Regulatory
    'auditTrail',
    'qmsReadiness',
    'sop',
    'regulatoryCompliance',
    # Sales & Distribution
    'sales',
    'customerOrders',
    'customers',
    'customerMerge',
    'paymentTracking',
    'paymentReconciliation',
    'dispatchDesk',
    'deliveryConfirm',
    'logistics',
    'marketing',
    'clinicalDesk',
    # Finance
    'accounting',
    'distribution',
    'financial',
    'profits',
    'reports',
    # Operational Funds
    'wallet',
    'walletAdmin',
    'calls',
    'callTracking',
    # Distribution Network
    'inboxConversations',
    'opportunities',
    'quotations',
    'deliveryDesk',
    'custodyDesk',
    'endOfDay',
    'commandCentre',
    'distributors',
    'batches',
    'attention',
    'recalls',
    # People
    'taskDesk',
    'staff',
    'staffArchive',
    'idCards',
    'recruitment',
    'hrCustomerCare',
    'attendance',
    'salaryPayroll',
    'payrollRuns',
    'training',
    'vatDesk',
    # Communication
    'communication',
    'announcements',
    'letters',
    # Administration
    'userManagement',
    'settings',
    'networkWifi',
    'geomap',
]

MODULE_LABELS = {
    # Main
    'dashboard': 'Dashboard',
    'calendar': 'Company Calendar',
    # Products & Materials
    'products': 'Products',
    'rawMaterials': 'Raw Materials',
    'stockManagement': 'Stock Management',
    # Operations
    'production': 'Production',
    'productionOrders': 'Production Orders',
    'productionRuns': 'Production Runs',
    'productionTasks': 'Production Tasks',
    'productionCompletions': 'Completions',
    'procurement': 'Procurement',
    'machinesEquipment': 'Equipment',
    'consumables': 'Factory Consumables',
    'consumptionAnalytics': 'Consumption Reports',
    'transfers': 'Transfers',
    'receiveTransfers': 'Receive Transfers',
    'damagedTransfers': 'Damaged Transfers',
    'returns': 'Returned Products',
    # Quality & Regulatory
    'auditTrail': 'Audit Trail',
    'qmsReadiness': 'QMS Readiness',
    'sop': 'SOP / GMP',
    'regulatoryCompliance': 'Regulatory',
    # Sales & Distribution
    'sales': 'Sales',
    'customerOrders': 'Customer Orders',
    'customers': 'Customers',
    'customerMerge': 'Duplicate Customers',
    'paymentTracking': 'Payments & Debt',
    'paymentReconciliation': 'Payment Reconciliation',
    'dispatchDesk': 'Dispatch Desk',
    'deliveryConfirm': 'Confirm Delivery',
    'logistics': 'Logistics',
    'marketing': 'Marketing',
    'clinicalDesk': 'Clinical Information',
    # Finance
    'accounting': 'Accounting',
    'distribution': 'Payment Distribution',
    'financial': 'Financial',
    'profits': 'Profits',
    'reports': 'Reports',
    # Operational Funds
    'wallet': 'My Wallet',
    'walletAdmin': 'Wallet Control',
    'calls': 'Make a Call',
    'callTracking': 'Call Tracking',
    # Distribution Network
    'inboxConversations': 'Customer Conversations',
    'opportunities': 'Who to Contact',
    'quotations': 'Quotations',
    'deliveryDesk': 'Delivery Desk',
    'custodyDesk': 'Goods Movement & Receipt',
    'endOfDay': 'End-of-Day Record',
    'commandCentre': 'Command Centre',
    'distributors': 'Distributors & Territories',
    'batches': 'Batches & Recall',
    'attention': 'Needs Attention',
    'recalls': 'Recalls & Complaints',
    # People
    'taskDesk': 'Tasks & Requests',
    'staff': 'Staff',
    'staffArchive': 'Former Staff',
    'idCards': 'Staff ID Cards',
    'recruitment': 'Recruitment & Onboarding',
    'hrCustomerCare': 'HR / Customer Care',
    'attendance': 'Attendance',
    'salaryPayroll': 'Salary & Payroll',
    'payrollRuns': 'Processed Payrolls',
    'training': 'Training Academy',
    'vatDesk': 'VAT & Tax',
    # Communication
    'communication': 'Communication',
    'announcements': 'Announcements',
    'letters': 'Letters',
    # Administration
    'userManagement': 'User Management',
    'settings': 'Settings',
    'networkWifi': 'Network & WiFi',
    'geomap': 'Geomap',
}


class ModuleAccessUpdate(BaseModel):
    modules: dict  # { "staff": true, "sales": false, ... }


@router.get("/modules/list")
async def list_all_modules():
    """Return the list of all application modules"""
    return [{"key": k, "label": MODULE_LABELS.get(k, k)} for k in ALL_MODULES]


@router.get("/modules/access/me")
async def get_my_module_access(
    db: AsyncSession = Depends(get_session),
    user: User = Depends(require_authenticated_user),
):
    """What the CURRENT user is allowed to see.

    Declared before /modules/access/{user_id} so "me" is matched as a literal
    rather than parsed as a UUID and rejected.

    Authenticated rather than admin: asking what you yourself may open is not
    a privileged question, and until this existed the answer could only be
    fetched by an administrator -- so a staff member's menu was whatever their
    login response happened to say, frozen until they signed in again.
    """
    rows = (await db.execute(
        select(UserModuleAccess).where(UserModuleAccess.user_id == user.id)
    )).scalars().all()
    stored = {r.module_key: r.is_granted for r in rows}
    is_admin = (user.role or "").lower() == "admin"
    return {
        "user_id": str(user.id),
        # Same default as the login response: an admin sees everything, and
        # anybody else sees the dashboard until told otherwise. A module with
        # no row is NOT granted -- absence is not permission.
        "modules": {m: stored.get(m, True if is_admin else (m == "dashboard"))
                    for m in ALL_MODULES},
    }


@router.get("/modules/access/{user_id}")
async def get_user_module_access(user_id: UUID, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Get module access for a specific user"""
    result = await db.execute(
        select(UserModuleAccess).where(UserModuleAccess.user_id == user_id)
    )
    rows = result.scalars().all()
    access_map = {r.module_key: r.is_granted for r in rows}
    # If no records exist yet, admin gets all, others get dashboard only
    user_result = await db.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    is_admin = user and user.role == 'admin'
    modules = {}
    for m in ALL_MODULES:
        if m in access_map:
            modules[m] = access_map[m]
        else:
            modules[m] = True if is_admin else (m == 'dashboard')
    return {"user_id": str(user_id), "modules": modules}


@router.get("/modules/access-all")
async def get_all_users_module_access(db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Get module access for all users (admin view)"""
    users_result = await db.execute(select(User).order_by(User.full_name))
    users = users_result.scalars().all()
    access_result = await db.execute(select(UserModuleAccess))
    all_access = access_result.scalars().all()
    access_by_user = {}
    for a in all_access:
        uid = str(a.user_id)
        if uid not in access_by_user:
            access_by_user[uid] = {}
        access_by_user[uid][a.module_key] = a.is_granted
    result = []
    for u in users:
        uid = str(u.id)
        is_admin = u.role == 'admin'
        user_access = access_by_user.get(uid, {})
        modules = {}
        for m in ALL_MODULES:
            if m in user_access:
                modules[m] = user_access[m]
            else:
                modules[m] = True if is_admin else (m == 'dashboard')
        result.append({
            "user_id": uid,
            "full_name": u.full_name,
            "email": u.email,
            "role": u.role,
            "is_active": u.is_active,
            "modules": modules
        })
    return result


@router.put("/modules/access/{user_id}")
async def set_user_module_access(user_id: UUID, body: ModuleAccessUpdate, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Set module access for a specific user"""
    try:
        for module_key, is_granted in body.modules.items():
            if module_key not in ALL_MODULES:
                continue
            result = await db.execute(
                select(UserModuleAccess).where(
                    UserModuleAccess.user_id == user_id,
                    UserModuleAccess.module_key == module_key
                )
            )
            existing = result.scalar_one_or_none()
            if existing:
                existing.is_granted = is_granted
            else:
                db.add(UserModuleAccess(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    module_key=module_key,
                    is_granted=is_granted
                ))
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user_id,
            action="MODULE_ACCESS_UPDATED",
            module="auth",
            details=f"Module access updated for user {user_id}"
        )
        db.add(audit_log)
        await db.commit()
        return {"success": True, "message": "Module access updated successfully"}
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error updating module access: {str(e)}")


# ======================== WAREHOUSE ACCESS MANAGEMENT ========================

@router.get("/warehouse-access")
async def get_all_warehouse_access(db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Get warehouse access for all users (admin settings view)"""
    # All users
    users_result = await db.execute(select(User).order_by(User.full_name))
    users = users_result.scalars().all()
    # All warehouses
    wh_result = await db.execute(select(Warehouse).where(Warehouse.is_active == True).order_by(Warehouse.name))
    warehouses = wh_result.scalars().all()
    # Current grants
    grants_result = await db.execute(select(user_warehouses))
    grants = grants_result.fetchall()
    grant_set = {(str(g.user_id), str(g.warehouse_id)) for g in grants}

    wh_list = [{"id": str(w.id), "name": w.name, "code": w.code} for w in warehouses]
    user_list = []
    for u in users:
        if not u.is_active:
            continue
        uid = str(u.id)
        access = {str(w.id): (uid, str(w.id)) in grant_set for w in warehouses}
        user_list.append({
            "user_id": uid,
            "full_name": u.full_name,
            "email": u.email,
            "role": u.role,
            "warehouse_access": access
        })
    return {"warehouses": wh_list, "users": user_list}


class WarehouseAccessUpdate(BaseModel):
    warehouse_access: dict  # { "warehouse_id": true/false, ... }

@router.put("/warehouse-access/{user_id}")
async def set_user_warehouse_access(user_id: UUID, body: WarehouseAccessUpdate, db: AsyncSession = Depends(get_session), _admin: User = Depends(require_admin)):
    """Set warehouse access for a user — replaces all grants with the new set"""
    try:
        # Remove all existing grants for this user
        await db.execute(
            delete(user_warehouses).where(user_warehouses.c.user_id == user_id)
        )
        # Insert new grants
        for wh_id_str, granted in body.warehouse_access.items():
            if granted:
                try:
                    wh_uuid = uuid.UUID(wh_id_str)
                except ValueError:
                    continue
                await db.execute(
                    user_warehouses.insert().values(user_id=user_id, warehouse_id=wh_uuid)
                )
        audit_log = AuditLog(
            id=uuid.uuid4(),
            user_id=user_id,
            action="WAREHOUSE_ACCESS_UPDATED",
            module="auth",
            details=f"Warehouse access updated for user {user_id}"
        )
        db.add(audit_log)
        await db.commit()
        return {"success": True, "message": "Warehouse access updated successfully"}
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error updating warehouse access: {str(e)}")



# ---------------------------------------------------------------------------
# The transaction PIN
# ---------------------------------------------------------------------------
#
# The staff code says WHO somebody is. It is four digits, unique across the
# company, and typed into the attendance screen in front of whoever is
# standing there -- so it cannot also mean "and I agree to this". This is
# the other half: six digits the person chooses and nobody has watched them
# type.

class TransactionPinIn(BaseModel):
    pin: str = Field(..., min_length=6, max_length=6)
    confirm: str = Field(..., min_length=6, max_length=6)
    current_pin: Optional[str] = Field(None, min_length=6, max_length=6)
    # Most staff here have no account of their own. The staff code says
    # whose PIN is being set when the signed-in account is not linked to
    # a staff record.
    staff_code: Optional[str] = Field(None, min_length=3, max_length=12)


class PinResetIn(BaseModel):
    staff_id: uuid.UUID
    temporary_pin: str = Field(..., min_length=6, max_length=6)


def _pin_where(request: Request) -> dict:
    from app.services.audit import client_ip, device_position
    pos = device_position(request)
    return {"lat": pos.get("gps_lat"), "lng": pos.get("gps_lng"),
            "gps_status": pos.get("gps_status"),
            "accuracy_m": pos.get("gps_accuracy_m"), "ip": client_ip(request)}


@router.get("/transaction-pin/status")
async def transaction_pin_status(
        session: AsyncSession = Depends(get_session),
        user: User = Depends(require_authenticated_user)):
    """Has this person set theirs yet, and are they locked out of it."""
    from app.services import transaction_pin
    return await transaction_pin.status(session, user=user)


@router.post("/transaction-pin")
async def set_transaction_pin(
        body: TransactionPinIn, request: Request,
        session: AsyncSession = Depends(get_session),
        user: User = Depends(require_authenticated_user)):
    """Set it, or change it. Nobody sets anybody else's here."""
    from app.services import transaction_pin
    out = await transaction_pin.set_pin(
        session, user=user, pin=body.pin, confirm=body.confirm,
        current_pin=body.current_pin, staff_code=body.staff_code,
        where=_pin_where(request))
    await session.commit()
    return out


@router.post("/transaction-pin/reset")
async def reset_transaction_pin(
        body: PinResetIn, request: Request,
        session: AsyncSession = Depends(get_session),
        admin: User = Depends(require_admin)):
    """A temporary PIN for somebody who forgot theirs, or has no account.

    Marked must-change: an admin who typed it is somebody who knows it.
    """
    from app.services import transaction_pin
    out = await transaction_pin.admin_reset(
        session, actor=admin, staff_id=body.staff_id,
        temporary_pin=body.temporary_pin, where=_pin_where(request))
    await session.commit()
    return out


@router.post("/transaction-pin/unlock/{staff_id}")
async def unlock_transaction_pin(
        staff_id: uuid.UUID, request: Request,
        session: AsyncSession = Depends(get_session),
        admin: User = Depends(require_admin)):
    """Clear a lockout without changing the PIN."""
    from app.services import transaction_pin
    out = await transaction_pin.unlock(session, actor=admin,
                                       staff_id=staff_id,
                                       where=_pin_where(request))
    await session.commit()
    return out


@router.get("/transaction-pin/staff")
async def transaction_pin_roster(
        session: AsyncSession = Depends(get_session),
        admin: User = Depends(require_admin)):
    """Who has set one and who has not — the dispatch backlog.

    Twelve active staff and three logins means most people cannot be
    prompted at sign-in, so somebody has to be able to SEE who is still
    missing one before a lorry is waiting.
    """
    rows = (await session.execute(text("""
        SELECT s.id, s.employee_id, s.clock_pin IS NOT NULL AS has_code,
               COALESCE(s.first_name || ' ' || s.last_name, s.first_name)
                   AS name,
               s.position,
               p.staff_id IS NOT NULL AS has_pin,
               p.must_change, p.set_at, p.last_used_at, p.locked_until
          FROM staff s
          LEFT JOIN staff_transaction_pins p ON p.staff_id = s.id
         WHERE s.is_active IS NOT FALSE
         ORDER BY (p.staff_id IS NOT NULL), COALESCE(s.first_name, '')
    """))).mappings().all()
    items = [{
        "staff_id": str(r["id"]), "employee_id": r["employee_id"],
        "name": r["name"], "position": r["position"],
        "has_pin": bool(r["has_pin"]), "must_change": bool(r["must_change"]),
        "set_at": r["set_at"].isoformat() if r["set_at"] else None,
        "last_used_at": (r["last_used_at"].isoformat()
                         if r["last_used_at"] else None),
        "locked": bool(r["locked_until"]),
    } for r in rows]
    return {"items": items,
            "without_pin": len([i for i in items if not i["has_pin"]]),
            "total": len(items)}


@router.get("/transaction-pin/trail")
async def transaction_pin_trail(
        staff_id: Optional[uuid.UUID] = None, days: int = 30,
        session: AsyncSession = Depends(get_session),
        admin: User = Depends(require_admin)):
    """Who used a PIN, who got it wrong, and where they were standing."""
    from app.services import transaction_pin
    return await transaction_pin.trail(session, staff_id=staff_id, days=days)
