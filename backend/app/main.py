from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pathlib import Path
import os

# Create AstroBSM StockMaster app
app = FastAPI(
    title='AstroBSM StockMaster', 
    description='Enterprise Resource Planning system for AstroBSM - Bonnesante Medicals',
    version='1.0.0'
)

# Add CORS middleware
# CORS. This app authenticates with Bearer tokens held in localStorage, not
# cookies, so allow_credentials is not required -- and combining it with a "*"
# origin makes Starlette echo back any caller's Origin, which would let any
# site read authenticated responses. Set ALLOWED_ORIGINS (comma-separated) to
# lock this down further; the default stays wildcard-but-uncredentialed.
_origins_env = os.getenv("ALLOWED_ORIGINS", "").strip()
_allowed_origins = [o.strip() for o in _origins_env.split(",") if o.strip()] or ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=_allowed_origins != ["*"],
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)

# Every change that passes through the app, recorded once, by one thing.
# Added AFTER CORS so it runs INSIDE it: middleware wraps in reverse order of
# registration, and an audit layer outside CORS would log the browser's
# preflight OPTIONS as if it were a real action.
from app.middleware_audit import AuditMiddleware  # noqa: E402
app.add_middleware(AuditMiddleware)

# Frontend serving - MUST be before API routers to avoid auth conflicts
# Calculate path: __file__ is /app/app/main.py, so parent.parent is /app
frontend_build_path = Path(__file__).parent.parent / "frontend" / "build"
print(f"🔍 AstroBSM StockMaster Frontend path: {frontend_build_path}")


def _safe_build_path(root: Path, user_path: str):
    """Resolve user_path under root, refusing anything that escapes it.

    Starlette hands us the URL-decoded path, so percent-encoded traversal
    (%2e%2e) arrives here as literal '..' segments. Joining that with / and
    passing it to FileResponse would serve any file the process can read --
    including backend/.env. Resolve first, then require the result to still
    be inside root. Returns None if it is not.
    """
    try:
        candidate = (root / user_path).resolve()
    except (OSError, ValueError):
        return None
    root_resolved = root.resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        return None
    return candidate if candidate.exists() else None

if frontend_build_path.exists():
    # Mount static files FIRST with HTMLResponse to prevent auth blocking
    from fastapi.responses import HTMLResponse, Response
    
    @app.get("/static/{full_path:path}")
    async def serve_static(full_path: str):
        """Serve static files without authentication"""
        static_file = _safe_build_path(frontend_build_path / "static", full_path)
        if static_file is not None and static_file.is_file():
            # Determine content type
            content_type = "application/octet-stream"
            if full_path.endswith('.js'):
                content_type = "application/javascript"
            elif full_path.endswith('.css'):
                content_type = "text/css"
            elif full_path.endswith('.map'):
                content_type = "application/json"
            elif full_path.endswith('.png'):
                content_type = "image/png"
            elif full_path.endswith('.jpg') or full_path.endswith('.jpeg'):
                content_type = "image/jpeg"
            elif full_path.endswith('.svg'):
                content_type = "image/svg+xml"
            
            with open(static_file, 'rb') as f:
                return Response(content=f.read(), media_type=content_type)
        return {"error": "File not found"}
    
    print("✅ Static files route configured at /static")
else:
    print("⚠️ Frontend build not found, skipping static file serving")

# Health check
@app.get('/api/health')
async def health():
    return {'status': 'ok', 'message': 'AstroBSM StockMaster is running clean', 'version': '1.0.0'}

# Import and include API routers (no COM/Oracle dependencies)
try:
    from app.api import staff, attendance, products, raw_materials, stock, warehouses, production, sales, stock_management, bom, settings, auth, permissions, financial, bulk_upload, notifications, production_consumables, machines_equipment, production_completions, marketing, hr_customercare, payment_tracking, procurement, logistics, warehouse_transfers, returns, damaged_transfers, receive_transfers, legacy_debts, communication, sop, public_orders, production_tasks, profits, announcements, radio, geo, regulatory, wifi, accounting, payroll, assets, budgeting, tax, maintenance, dashboard, costs, settlements, wallet, calls, telephony_webhook, geography, distributors, portal, batches, downstream, performance, inbox, command_centre, recalls, security_review, meetings, field, opportunities, customer_dedupe, messaging, quotations, staff_engagement, reservations, delivery, customer_timeline, payments_api, paystack_webhook, conversations, whatsapp_webhook, custody, consumables, consumption, replenishment, consumption_analytics, returns_settlement, staff_offboarding, vat, qms, clinical, payment_reconciliation, audit, fulfilment, work, idcards, verify_staff, recruitment, recruit_public, calendar
    
    from fastapi import Depends
    from app.api.auth import require_authenticated_user, require_admin

    # Every authenticated user must present a valid bearer token; the
    # dependency re-loads the User row, so locked/deactivated/demoted accounts
    # lose access immediately rather than at token expiry.
    authed = [Depends(require_authenticated_user)]
    admin_only = [Depends(require_admin)]

    # --- Public by design -------------------------------------------------
    # auth:          login / register / password reset
    # attendance:    /quick-attendance is the pre-login clock-in terminal
    # public_orders: customer-facing ordering page (its /admin/* routes are
    #                guarded individually inside the module)
    # wifi:          captive-portal login; already enforces its own HTTPBearer
    # profits:       already enforces its own _admin_only() on every route
    # telephony_webhook:
    #                telephony provider callbacks. A carrier cannot present a
    #                bearer token, so this router authenticates by a long
    #                random secret in the URL path, compared in constant time,
    #                and records every attempt. See app/api/telephony_webhook.py.
    # portal:        the distributor ordering link. A distributor orders without
    #                an account, so the long random token in the URL path IS the
    #                credential -- only its hash is stored, it expires, it is
    #                revocable, and every use and every miss is logged. Every
    #                route is scoped to the one distributor that token resolves
    #                to and reads nothing else. Issuing and revoking links is
    #                NOT here: that is in distributors.py behind require_admin.
    app.include_router(auth.router)
    app.include_router(attendance.router)
    app.include_router(public_orders.router)
    app.include_router(wifi.router)
    app.include_router(profits.router)
    app.include_router(telephony_webhook.router)
    # paystack_webhook: a payment provider cannot hold a session token,
    # so the credential is a secret in the URL path. Registered here
    # WITHOUT the bearer dependency, deliberately and visibly.
    app.include_router(paystack_webhook.router)
    # whatsapp_webhook: same reasoning as paystack_webhook. Meta cannot
    # hold a session token, so the credential is a secret in the URL path
    # AND an HMAC signature on every delivery. Registered here WITHOUT
    # the bearer dependency, deliberately and visibly.
    app.include_router(whatsapp_webhook.router)
    app.include_router(portal.router)
    # field: distributor marketers, with accounts of their own. NOT public --
    # every route but sign-in and invite-registration requires a field token,
    # checked inside the router. It is mounted here rather than in the authed
    # block because a Bonnesante staff session must NOT be accepted on it.
    app.include_router(field.router)
    # verify_staff: the QR on the back of a staff ID card. The person
    # scanning it is a hospital storekeeper or a security guard with no
    # account here, so the long random token in the URL path IS the
    # credential -- only its sha256 is stored, every check is logged
    # including the ones matching nothing, and it is rate-limited by
    # address. It returns a fixed handful of public fields and NOT the
    # phone number printed on the card. Issuing and revoking cards is NOT
    # here: that is in idcards.py behind the module grant.
    # recruit_public: the three recruitment links -- the vacancy's
    # application form, a candidate's own page, and a new employee's
    # handbook, assessment and electronic signature. The people using them
    # are job applicants, so there is no account to sign in to and the long
    # random token in the URL path IS the credential; only an HMAC
    # fingerprint is stored, with the purpose in the message so one kind of
    # token cannot be replayed as another.
    #
    # Nothing here selects a question's correct option, model answer or
    # marking guide, no route returns another applicant's anything, and the
    # apply route caps submissions per address per hour. Advertising,
    # screening, scoring and deciding are NOT here: they are in
    # recruitment.py behind the module grant.
    app.include_router(verify_staff.router)
    app.include_router(recruit_public.router)

    # --- Admin only -------------------------------------------------------
    app.include_router(permissions.router, dependencies=admin_only)
    app.include_router(financial.router, dependencies=admin_only)
    app.include_router(audit.router, dependencies=admin_only)

    # --- Authenticated ----------------------------------------------------
    for _router in (
        batches, downstream, performance, inbox, command_centre,
        recalls, security_review, meetings, opportunities, customer_dedupe,
        messaging, quotations, staff_engagement, reservations, delivery,
        customer_timeline, payments_api, conversations, custody,
        consumables, consumption, replenishment,
        consumption_analytics, returns_settlement, staff_offboarding,
        vat, qms, clinical, payment_reconciliation, fulfilment, work,
        idcards, recruitment, calendar,
        staff, products, raw_materials, stock, warehouses, production, sales,
        stock_management, bom, settings, bulk_upload, notifications,
        production_consumables, machines_equipment, production_completions,
        marketing, hr_customercare, payment_tracking, procurement, logistics,
        warehouse_transfers, returns, damaged_transfers, receive_transfers,
        legacy_debts, communication, sop, production_tasks, announcements,
        radio, geo, regulatory, accounting, payroll, assets,
        budgeting, tax, maintenance, dashboard, costs, settlements,
        wallet, calls, geography, distributors,
    ):
        app.include_router(_router.router, dependencies=authed)
    app.include_router(assets.cash_router, dependencies=authed)
    # MAPD carries three routers: /api/payments (settlements.router, included
    # above), plus the configuration and reporting halves. Each route also
    # names its own dependency, so a missing entry here fails closed rather
    # than exposing an unguarded endpoint.
    app.include_router(settlements.finance_router, dependencies=authed)
    app.include_router(settlements.reports_router, dependencies=authed)

    # Verify every imported API module actually contributed routes.
    #
    # A module can be imported at the top of this block and then simply not
    # appear in any include_router call -- which is silent: the app boots,
    # health checks pass, and that module's endpoints just do not exist.
    # This happened when `budgeting` was added to the import list but not to
    # the tuple above. Compare what was imported against what registered.
    # Collecting the registered paths is version-sensitive. Up to FastAPI
    # 0.128 include_router() flattened a router's routes into app.routes; from
    # 0.141 it appends a single _IncludedRouter wrapper holding the router on
    # `original_router` instead. Reading only app.routes therefore finds NOTHING
    # on a newer FastAPI, and this guard -- which exists to catch a module that
    # registered no routes -- would report that every module had failed and
    # refuse to start. Walk both shapes so an upgrade cannot turn a safety net
    # into an outage.
    def _collect_api_paths(routes):
        found = set()
        for r in routes:
            path = getattr(r, "path", None)
            if isinstance(path, str) and path.startswith("/api"):
                found.add(path)
            inner = getattr(r, "original_router", None)
            if inner is None:
                inner = getattr(r, "routes", None)
            if inner is not None:
                found |= _collect_api_paths(getattr(inner, "routes", inner))
        return found

    _registered_prefixes = _collect_api_paths(app.routes)
    _missing = []
    for _name, _mod in list(vars().items()):
        if not (hasattr(_mod, "__name__")
                and str(getattr(_mod, "__name__", "")).startswith("app.api.")):
            continue
        _r = getattr(_mod, "router", None)
        _prefix = getattr(_r, "prefix", None) if _r is not None else None
        if not _prefix:
            continue
        if not any(p.startswith(_prefix) for p in _registered_prefixes):
            _missing.append(f"{_name} (prefix {_prefix})")
    if _missing:
        raise RuntimeError(
            "These API modules were imported but registered no routes, so "
            "their endpoints would silently 404: " + ", ".join(sorted(_missing))
        )

    print(f"All routers loaded — {len(_registered_prefixes)} API routes registered")
except Exception as e:
    # Previously this only printed. Because the import on the line above and
    # every include_router() call share one try block, a single bad import
    # produced a running app with ZERO API routes -- /api/health still returned
    # ok, every readiness probe passed, and the whole ERP 404'd. Fail loudly so
    # a broken deploy cannot go green.
    import traceback
    traceback.print_exc()
    raise RuntimeError(f"API router registration failed, refusing to start: {e}") from e


# Bootstrap geo columns (idempotent)
@app.on_event("startup")
async def _bootstrap_geo_schema():
    try:
        from app.db import AsyncSessionLocal
        from app.api.geo import bootstrap_geo_schema
        async with AsyncSessionLocal() as s:
            await bootstrap_geo_schema(s)
        print("✅ Geo schema bootstrap complete")
    except Exception as e:
        print(f"⚠️ Geo schema bootstrap failed: {e}")


# Bootstrap regulatory compliance tables (idempotent)
@app.on_event("startup")
async def _bootstrap_regulatory_schema():
    try:
        from app.db import AsyncSessionLocal
        from app.api.regulatory import bootstrap_regulatory_schema
        async with AsyncSessionLocal() as s:
            await bootstrap_regulatory_schema(s)
        print("✅ Regulatory Compliance schema bootstrap complete")
    except Exception as e:
        print(f"⚠️ Regulatory Compliance schema bootstrap failed: {e}")


# Background scheduler: auto clock-out at 17:10 Africa/Lagos
@app.on_event("startup")
async def _start_auto_clockout_scheduler():
    try:
        import asyncio
        from app.api.attendance import auto_clockout_scheduler
        app.state._auto_clockout_task = asyncio.create_task(auto_clockout_scheduler())
        print("✅ Auto clock-out scheduler started (17:10 Africa/Lagos)")
    except Exception as e:
        print(f"❌ Failed to start auto clock-out scheduler: {e}")


@app.on_event("shutdown")
async def _stop_auto_clockout_scheduler():
    task = getattr(app.state, "_auto_clockout_task", None)
    if task:
        task.cancel()


# Background scheduler: delete field marketers' expired position rows.
#
# Their consent was given on the promise of a retention limit. This is what
# keeps that promise, and it runs here rather than in a cron entry so it
# cannot be lost the next time the server is rebuilt.
@app.on_event("startup")
async def _start_field_purge_scheduler():
    try:
        import asyncio
        from app.services.field_portal import purge_scheduler
        app.state._field_purge_task = asyncio.create_task(purge_scheduler())
        print("✅ Field location purge scheduler started (daily)")
    except Exception as e:
        print(f"❌ Failed to start field purge scheduler: {e}")


@app.on_event("shutdown")
async def _stop_field_purge_scheduler():
    task = getattr(app.state, "_field_purge_task", None)
    if task:
        task.cancel()


# Background scheduler: draft last month's payroll once the month is over.
#
# It drafts only. Nobody is paid and nothing reaches the ledger until an admin
# approves it, which is where the money decision belongs. What this removes is
# the clerical step of remembering to press calculate, not the control.
@app.on_event("startup")
async def _start_payroll_monthly_scheduler():
    try:
        import asyncio
        from app.services.payroll_run import monthly_scheduler
        app.state._payroll_task = asyncio.create_task(monthly_scheduler())
        print("✅ Monthly payroll draft scheduler started (daily)")
    except Exception as exc:
        print(f"⚠️  Monthly payroll scheduler not started: {exc}")


@app.on_event("shutdown")
async def _stop_payroll_monthly_scheduler():
    task = getattr(app.state, "_payroll_task", None)
    if task:
        task.cancel()


# Background scheduler: give back stock whose hold has lapsed.
#
# Without this an abandoned basket holds stock forever and the warehouse reads
# as empty while being full -- a failure harder to diagnose than a plain stock
# error, because every individual number looks right.
@app.on_event("startup")
async def _start_reservation_expiry_scheduler():
    try:
        import asyncio
        from app.services.reservations import expiry_scheduler
        app.state._reservation_task = asyncio.create_task(expiry_scheduler())
        print("✅ Reservation expiry scheduler started (hourly)")
    except Exception as e:
        print(f"❌ Failed to start reservation expiry scheduler: {e}")


@app.on_event("shutdown")
async def _stop_reservation_expiry_scheduler():
    task = getattr(app.state, "_reservation_task", None)
    if task:
        task.cancel()


# Frontend HTML routes (after API routers but before catch-all)
if frontend_build_path.exists():
    @app.get("/")
    async def serve_frontend():
        index_path = frontend_build_path / "index.html"
        if index_path.exists():
            return FileResponse(
                str(index_path), 
                media_type="text/html",
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Pragma": "no-cache",
                    "Expires": "0"
                }
            )
        return {"error": "Frontend not found"}
    
    @app.get("/manifest.json")
    async def manifest():
        manifest_path = frontend_build_path / "manifest.json"
        if manifest_path.exists():
            return FileResponse(str(manifest_path), media_type="application/json")
        return {"error": "Manifest not found"}
    
    @app.get("/serviceWorker.js")
    async def service_worker():
        sw_path = frontend_build_path / "serviceWorker.js"
        if sw_path.exists():
            return FileResponse(
                str(sw_path), 
                media_type="application/javascript",
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Service-Worker-Allowed": "/"
                }
            )
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("// Service Worker not found", media_type="application/javascript", status_code=404)
    
    @app.get("/{filename}.png")
    async def serve_images(filename: str):
        """Serve PNG images (logos, icons) from build folder"""
        # Deny API paths
        if filename.startswith("api") or "/" in filename:
            return {"error": "Not found"}
        
        image_path = _safe_build_path(frontend_build_path, f"{filename}.png")
        if image_path is not None:
            return FileResponse(str(image_path), media_type="image/png")
        return {"error": "Image not found"}
    
    @app.get("/{filename}.ico")
    async def serve_favicon(filename: str):
        """Serve favicon"""
        favicon_path = _safe_build_path(frontend_build_path, f"{filename}.ico")
        if favicon_path is not None:
            return FileResponse(str(favicon_path), media_type="image/x-icon")
        return {"error": "Favicon not found"}
    
    @app.get("/{full_path:path}")
    async def serve_react_app(full_path: str):
        # Don't handle API routes here - let them pass to API routers
        if full_path.startswith("api/") or full_path.startswith("docs") or full_path.startswith("openapi"):
            raise HTTPException(status_code=404, detail="Not Found")
        
        # Serve static assets from build directory
        static_path = _safe_build_path(frontend_build_path, full_path)
        if static_path is not None and static_path.is_file():
            return FileResponse(str(static_path))
        
        index_path = frontend_build_path / "index.html"
        if index_path.exists():
            return FileResponse(
                str(index_path), 
                media_type="text/html",
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Pragma": "no-cache",
                    "Expires": "0"
                }
            )
        return {"error": "Frontend not found"}
else:
    @app.get("/")
    async def no_frontend():
        return {
            "message": "AstroBSM StockMaster Backend",
            "version": "1.0.0",
            "status": "Frontend build not found"
        }

print("🚀 AstroBSM StockMaster initialized successfully - no legacy imports")