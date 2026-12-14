# Build and deploy to production.
#
#   .\deploy.ps1              build the frontend, upload, restart, verify
#   .\deploy.ps1 -Check       read-only: what is on the droplet right now
#   .\deploy.ps1 -SkipBuild   deploy the existing frontend/build as-is
#   .\deploy.ps1 -BackendOnly skip the frontend entirely
#
# Target: droplet 159.89.29.45 (ASTROMARCHANT), serving
# https://erp.bonnesantemedicals.com. docker-compose bind-mounts ./backend into
# the container, so uploading files and restarting is enough -- no image
# rebuild, no git pull.
#
# WHAT THIS SCRIPT KNOWS THAT THE OBVIOUS VERSION DOES NOT
# --------------------------------------------------------
# Every one of these cost a broken deploy on this droplet:
#
#   * `ssh` inherits the console's stdin, and inside a PowerShell script that
#     handle never reaches EOF -- so ssh hangs forever while the identical
#     command at the prompt returns in a second. Every call here passes -n.
#     ConnectTimeout does NOT cover this; it bounds the TCP connect only.
#   * docker-compose 1.29.2 raises KeyError 'ContainerConfig' when RECREATING a
#     container against a modern Docker Engine. `restart` is safe; `up -d` is
#     not. If a restart leaves the app unreachable we fall back to
#     `rm -sf` + `up -d`, which works because there is no old container left to
#     migrate volumes from.
#   * The healthcheck inside the container can pass while the host cannot reach
#     the published port, which is what makes nginx return 502. So the probe
#     runs on the HOST, against 127.0.0.1 rather than localhost (localhost can
#     resolve to ::1 and miss the v4 publish).
#   * A 401 from an authenticated route is SUCCESS -- it proves the route
#     exists and is guarded. Only /api/health should return 200.

param(
    [string]$IP   = "159.89.29.45",
    [string]$User = "root",
    [string]$Site = "https://erp.bonnesantemedicals.com",
    [switch]$Check,
    [switch]$SkipBuild,
    [switch]$BackendOnly
)

$ErrorActionPreference = "Stop"
$root   = $PSScriptRoot
$stage  = Join-Path $env:TEMP "astroaxis-deploy"
$target = "${User}@${IP}"
$remote = "/root/astroaxis_control"

if (-not (Test-Path $stage)) { New-Item -ItemType Directory -Path $stage | Out-Null }

# -n: read stdin from null. See the header -- this is the difference between a
# deploy that finishes and one that hangs with no output.
$sshOpts = @('-o', 'ConnectTimeout=20', '-o', 'BatchMode=yes',
             '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=6')
$sshRun  = $sshOpts + @('-n')

function Step($n, $text) { Write-Host "`n[$n] $text" -ForegroundColor Cyan }
function Ok($text)       { Write-Host "  OK    $text" -ForegroundColor Green }
function Warn($text)     { Write-Host "  WARN  $text" -ForegroundColor Yellow }
function Fail($text)     { Write-Host "  FAIL  $text" -ForegroundColor Red }

# bash scripts must be written with LF only; CRLF gives "$'\r': command not
# found", which is a confusing way to lose a deploy.
function WriteRemoteScript($body, $path) {
    [System.IO.File]::WriteAllText($path, ($body -replace "`r`n", "`n"))
}

# ---------------------------------------------------------------------------
# THE MANIFEST -- edit this when a change touches different files.
#
# Listed explicitly rather than syncing the tree. About 40 backend files on
# that droplet were deployed by scp and never committed, so a bulk sync or a
# `git checkout` would quietly overwrite or revert somebody's work.
# ---------------------------------------------------------------------------
$backendFiles = @(
    # Customer outstanding debt on invoices
    'backend/app/services/customer_debt.py',
    'backend/app/api/sales.py',

    # MAPD payment distribution
    'backend/app/services/settlement.py',
    'backend/app/api/settlements.py',
    'backend/app/services/receivables.py',
    'backend/app/models.py',
    'backend/app/main.py',
    'backend/alembic/versions/s8901234567r_mapd_settlement.py',
    'backend/scripts/setup_mapd.py',
    'backend/scripts/provision_product_wallets.py',

    # Staff operational wallet. main.py imports app.api.wallet, and router
    # registration RE-RAISES on failure -- so shipping main.py without these
    # three files takes the whole ERP down rather than just hiding the module.
    # If you ever trim this list, these move or go together.
    'backend/app/services/wallet.py',
    'backend/app/api/wallet.py',
    'backend/alembic/versions/t9012345678s_staff_wallet.py',

    # Company call log and click-to-call bridging. Same rule as the wallet
    # above: main.py imports app.api.calls AND app.api.telephony_webhook, and
    # router registration re-raises, so a partial upload is an outage.
    'backend/app/api/calls.py',
    'backend/app/api/telephony_webhook.py',
    'backend/app/services/telephony.py',
    'backend/alembic/versions/u0123456789t_call_log.py',
    'backend/alembic/versions/v1234567890u_call_telephony.py',

    # Call recording. app/api/calls.py imports both of these, so they travel
    # with it or the container will not start.
    'backend/app/services/recording.py',
    'backend/app/services/objectstore.py',
    'backend/alembic/versions/w2345678901v_call_recording.py',

    # Distributor foundation: geography, territories, distributor identity.
    # main.py imports both routers, and registration re-raises, so these
    # travel together or the container will not start.
    'backend/app/services/geography.py',
    'backend/app/services/distributors.py',
    'backend/app/api/geography.py',
    'backend/app/api/distributors.py',
    'backend/alembic/versions/x3456789012w_distributor_foundation.py',

    # Distributor compliance, phase 3. app/api/distributors.py imports
    # services/compliance.py at module level, so shipping the API without the
    # service would take the whole ERP down on the next restart.
    'backend/app/services/compliance.py',
    'backend/alembic/versions/y4567890123x_distributor_compliance.py',

    # Territory applications, phase 4. app/api/geography.py imports
    # services/applications.py at module level.
    'backend/app/services/applications.py',
    'backend/alembic/versions/z5678901234y_territory_applications.py',

    # Distributor ordering portal, phase 5. main.py registers portal.router in
    # the PUBLIC block and router registration re-raises, so main.py without
    # these two files takes the whole ERP down on the next restart.
    'backend/app/api/portal.py',
    'backend/app/services/portal.py',
    'backend/app/services/registration.py',
    'backend/alembic/versions/a6789012345z_distributor_portal.py',

    # Batch traceability, phase 6. inventory.py now names batch_id on every
    # stock movement INSERT, so it and the migration must travel together --
    # shipping the service without the migration would break EVERY stock
    # movement in the system, not just batched ones.
    'backend/app/services/inventory.py',
    'backend/app/services/batches.py',
    'backend/app/api/batches.py',
    'backend/alembic/versions/b7890123456a_product_batches.py',

    # Downstream sales, phase 7.
    'backend/app/services/downstream.py',
    'backend/app/api/downstream.py',
    'backend/alembic/versions/c8901234567b_downstream_sales.py',

    # Performance engine, phase 8.
    'backend/app/services/performance.py',
    'backend/app/api/performance.py',
    'backend/alembic/versions/d9012345678c_performance.py',

    # Attention list and jobs, phase 9.
    'backend/app/services/inbox.py',
    'backend/app/services/jobs.py',
    'backend/app/api/inbox.py',
    'backend/alembic/versions/e0123456789d_inbox_jobs.py',

    # Command centre, phase 10. No migration: this phase stores nothing.
    'backend/app/services/command_centre.py',
    'backend/app/api/command_centre.py',

    # Recalls, returns and complaints, phase 11.
    'backend/app/services/recalls.py',
    'backend/app/api/recalls.py',
    'backend/alembic/versions/f1234567890e_recall_workflow.py',

    # Hardening, phase 12. No migration: the permissions matrix is derived
    # from the running app, and the miss-log cap is a code change only.
    'backend/app/api/security_review.py',

    # Distributor access restricted to admin/sales/customer care, and all 774
    # LGAs seeded. auth.py defines the new guard, so it must travel with the
    # routers that import it or the container will not start.
    'backend/app/api/auth.py',
    'backend/app/services/inbox.py',
    'backend/alembic/versions/g2345678901f_all_lgas.py',
    'backend/alembic/versions/h3456789012g_registration_links.py',
    'backend/alembic/versions/i4567890123h_registration_link_recoverable.py',
    'backend/alembic/versions/j5678901234i_skipped_is_not_settled.py',
    'backend/alembic/versions/k6789012345j_meetings.py',

    # Meetings. main.py imports app.api.meetings and router registration
    # re-raises, so shipping main.py without these takes the ERP down rather
    # than merely hiding the module.
    'backend/app/services/meetings.py',
    'backend/app/api/meetings.py',

    'backend/alembic/versions/l7890123456k_field_portal.py',

    # The field portal. Same reasoning as meetings: main.py imports
    # app.api.field, so these travel together or the API will not start.
    # FIELD_PORTAL_SECRET must be in the droplet .env before this ships --
    # without it the portal answers 503 rather than signing tokens with a
    # key that also opens the ERP.
    'backend/app/services/field_portal.py',
    'backend/app/api/field.py',

    'backend/alembic/versions/m8901234567l_payroll_payment.py',

    # Paying a payroll run, and hiding staff from displays. api/payroll.py
    # imports both services and api/staff.py imports staff_visibility, so
    # these travel together. models.py and schemas.py carry the new staff
    # columns; hr_customercare.py is what keeps hidden staff off the
    # dashboard birthday panel.
    'backend/app/services/payroll_payment.py',
    'backend/app/services/payroll_pdf.py',
    'backend/app/services/staff_visibility.py',
    'backend/app/api/payroll.py',
    'backend/app/api/staff.py',
    'backend/app/api/hr_customercare.py',
    'backend/app/models.py',
    'backend/app/schemas.py',

    'backend/alembic/versions/n9012345678m_marketing_scope.py',

    # Closing the marketing IDOR. marketing.py and staff.py both import
    # marketing_scope, and payroll_run.py carries the one-month guard.
    'backend/app/services/marketing_scope.py',
    'backend/app/services/payroll_run.py',
    'backend/app/api/marketing.py',

    'backend/alembic/versions/o0123456789n_opportunity_queue.py',

    # The opportunity queue. main.py imports app.api.opportunities and router
    # registration re-raises, so these travel together.
    'backend/app/services/opportunities.py',
    'backend/app/api/opportunities.py',

    'backend/alembic/versions/p0123456789o_customer_merge.py',

    # Customer deduplication. 21 of 102 live customer records shared a phone
    # number, which makes inbound WhatsApp identification impossible and
    # splits one customer's order history across several records.
    'backend/app/services/customer_merge.py',
    'backend/app/api/customer_dedupe.py',

    'backend/alembic/versions/q0123456789p_contact_consent.py',

    # Consent, contact details, the outbox and the kill switch. There is no
    # sender: the outbox is filled and nothing drains it, deliberately.
    'backend/app/services/messaging.py',
    'backend/app/api/messaging.py',

    'backend/alembic/versions/r0123456789q_quotations.py',

    # Quotations. The opportunity queue reads them for its "awaiting a
    # decision" finding, so opportunities.py ships with them.
    'backend/app/services/quotations.py',
    'backend/app/api/quotations.py',

    'backend/alembic/versions/s0123456789r_staff_engagement.py',

    # Staff birthdays and work anniversaries. Deliberately separate from
    # anything customer-facing; queues into the same outbox, which nothing
    # drains.
    'backend/app/services/staff_engagement.py',
    'backend/app/api/staff_engagement.py',

    'backend/alembic/versions/t0123456789s_inventory_reservations.py',

    # Stock reservations. The three modules below read reserved_stock and
    # were corrected in the same change -- a reservation system half the
    # application cannot see is worse than none.
    'backend/app/services/reservations.py',
    'backend/app/api/reservations.py',
    'backend/app/api/production.py',
    'backend/app/api/raw_materials.py',
    'backend/app/api/stock_management.py',

    'backend/alembic/versions/u1023456789t_delivery_workflow.py',

    # The delivery workflow. logistics.py's status endpoint now delegates to
    # the service, so it ships with them.
    'backend/app/services/delivery.py',
    'backend/app/api/delivery.py',
    'backend/app/api/logistics.py',

    # The customer timeline. No migration: it reads eleven existing tables and
    # stores nothing.
    'backend/app/services/customer_timeline.py',
    'backend/app/api/customer_timeline.py',
    # Receivables now span two books: invoices raised here and debts
    # carried over from before the ERP. Both of these read the total.
    'backend/app/api/financial.py',
    'backend/app/api/payment_tracking.py',

    'backend/alembic/versions/v1023456789u_payments.py',

    # Payments. main.py registers paystack_webhook in the PUBLIC block, so it
    # must ship with main.py or the callback URL 404s.
    'backend/app/services/paystack.py',
    'backend/app/services/payments.py',
    'backend/app/api/payments_api.py',
    'backend/app/api/paystack_webhook.py',

    # Conversations: the shared inbox and staff takeover.
    'backend/alembic/versions/w1023456789v_conversations.py',
    'backend/app/services/conversations.py',
    'backend/app/api/conversations.py',

    # WhatsApp Cloud API: the provider adapter and the inbound webhook.
    'backend/alembic/versions/x1023456789w_whatsapp.py',
    'backend/app/services/whatsapp.py',
    'backend/app/api/whatsapp_webhook.py',
    'backend/alembic/versions/y1023456789x_whatsapp_number.py',
    'backend/scripts/whatsapp_setup.py',
    'backend/scripts/whatsapp_register.py',

    # BOM requirement sheets, and production runs with actual usage.
    'backend/alembic/versions/z1023456789y_production_actuals.py',
    'backend/app/services/bom_requirements.py',
    'backend/app/services/production_runs.py',
    'backend/app/api/bom.py',
    'backend/alembic/versions/a2023456789z_production_output.py',
    'backend/alembic/versions/b2023456789a_status_case.py',

    # Chain of custody: release, transit, acceptance.
    'backend/alembic/versions/c2023456789b_custody_chain.py',
    'backend/app/services/custody.py',
    'backend/app/api/custody.py',
    'backend/alembic/versions/d2023456789c_approval_identity.py',

    # Security hardening: identity from the token, a role check that failed
    # open, and two routes that claimed 'admin only' while enforcing nothing.
    # These were uploaded by hand at the time; without them here a later
    # deploy would quietly ship the repo's older copies back over the fixes.
    'backend/app/api/procurement.py',
    'backend/app/api/warehouse_transfers.py',
    'backend/app/api/damaged_transfers.py',
    'backend/app/api/receive_transfers.py',
    'backend/app/api/returns.py',
    'backend/alembic/versions/e2023456789d_movement_accountability.py',
    'backend/alembic/versions/f2023456789e_custody_manifest.py',

    # Factory consumables: classification, units, reorder logic.
    'backend/alembic/versions/g2023456789f_consumables.py',
    'backend/app/services/consumables.py',
    'backend/app/api/consumables.py',
    'backend/alembic/versions/h2023456789g_consumption_records.py',
    'backend/app/services/consumption.py',
    'backend/app/api/consumption.py',
    'backend/alembic/versions/i2023456789h_replenishment.py',
    'backend/app/services/replenishment.py',
    'backend/app/api/replenishment.py',
    'backend/app/services/consumption_analytics.py',
    'backend/app/services/consumption_reports.py',
    'backend/app/api/consumption_analytics.py',

    # A return settles against what the customer owes; it is not a refund.
    'backend/alembic/versions/j2023456789i_return_settlement.py',
    'backend/app/services/returns_settlement.py',
    'backend/app/api/returns_settlement.py',

    # Batch, made-on and expiry travel to the invoice and are read back off
    # the cartons before goods leave.
    'backend/alembic/versions/k2023456789j_batch_traceability.py',
    'backend/app/services/receivables.py',

    # Salaried staff, the January rise, one payment per person per month,
    # and leaving the company as a recorded event.
    'backend/alembic/versions/l2023456789k_payroll_automation.py',
    'backend/alembic/versions/m2023456789l_staff_offboarding.py',
    'backend/app/services/payroll.py',
    'backend/app/services/payroll_run.py',
    'backend/app/api/payroll.py',
    'backend/app/services/staff_offboarding.py',
    'backend/app/api/staff_offboarding.py',

    # VAT treatment: zero-rated medical products, and the input VAT that
    # makes recoverable.
    'backend/alembic/versions/n2023456789m_vat_treatment.py',
    'backend/app/services/vat.py',
    'backend/app/api/vat.py',

    # What the quality system must hold, against what it holds.
    'backend/alembic/versions/o2023456789n_qms_requirements.py',
    'backend/app/services/qms_catalogue.py',
    'backend/app/services/qms.py',
    'backend/app/api/qms.py',
    # Clinical product information for the field.
    'backend/alembic/versions/p2023456789o_clinical_dossiers.py',
    'backend/app/services/clinical_content.py',
    'backend/app/services/clinical.py',
    'backend/app/api/clinical.py',
    # A receipt follows a recorded payment; it never stands in for one.
    'backend/alembic/versions/q2023456789p_receipt_payments.py',
    'backend/app/services/payment_reconciliation.py',
    # Who registered a customer, and who raised an order. Both were
    # authenticated all along and neither was written down.
    'backend/alembic/versions/r2023456789q_customer_created_by.py',
    # (backend/app/api/sales.py already listed above)
    # Who did it, where they were, and when -- for every write in the
    # app. The trigger lives in the migration; the middleware stamps
    # the actor onto the connection the write will run on.
    'backend/alembic/versions/s2023456789r_audit_trail.py',
    'backend/app/services/audit.py',
    'backend/app/middleware_audit.py',
    'backend/app/api/audit.py',
    # A merged customer must not come back on any list, or be pickable
    # for a new order through the public portal.
    'backend/app/api/public_orders.py',
    # Look for a duplicate at the moment of entry, and ask how much was
    # paid before marking an order paid.
    'backend/alembic/versions/t2023456789s_duplicate_ack.py',
    # The recorder's identity, not just the name they had that day.
    'backend/alembic/versions/u2023456789t_recorder_identity.py',
    # Order -> assembled -> handed over (two staff codes) ->
    # delivered (the customer's own QR or PIN). Who, when and where
    # on every step.
    'backend/alembic/versions/v2023456789u_dispatch_chain.py',
    'backend/app/services/fulfilment.py',
    'backend/app/api/fulfilment.py',

    # Tasks the admin hands out, requests staff send up, and the
    # append-only log of what was said and shown about each.
    'backend/alembic/versions/w2023456789v_tasks_and_requests.py',
    'backend/app/services/work.py',
    'backend/app/api/work.py',
    'backend/alembic/versions/x2023456789w_work_geo_and_performance.py',

    # The six digits a member of staff uses to authorise a
    # transaction. The staff code says who; this says they agree.
    'backend/alembic/versions/y2023456789x_transaction_pin.py',
    'backend/app/services/transaction_pin.py',
    'backend/app/services/sealed.py',

    # The customer's delivery code, minted when the order is created
    # and readable only by the admin and the order's creator.
    'backend/alembic/versions/z2023456789y_customer_code_at_order.py',
    'backend/app/services/customer_merge.py',
    'backend/app/schemas.py',
    'backend/app/db.py',
    'backend/app/api/payment_reconciliation.py',
    'backend/app/services/qms_drafts_qa.py',
    'backend/app/services/qms_drafts_qa_b.py',
    'backend/app/services/qms_validate.py',

    # Staff ID cards. The recruitment migration is the ID-card
    # migration's down_revision, so it must travel too or `alembic
    # upgrade head` cannot resolve the chain. It only creates tables --
    # no route or service on the droplet reads them yet.
    'backend/alembic/versions/a7023456789z_recruitment.py',
    'backend/alembic/versions/b1023456789a_staff_id_cards.py',
    'backend/app/services/idcards.py',
    'backend/app/services/idcard_pdf.py',
    'backend/app/api/idcards.py',
    # The public verify page's only endpoint. The token in the URL IS the
    # credential; this router must never gain an admin route.
    'backend/app/api/verify_staff.py',
    # Drawn onto every card by reportlab. JPEG on purpose -- reportlab
    # embeds JPEG with no imaging library, so the image needs no Pillow.
    'backend/app/static/idcard-logo.jpg',
    'backend/app/static/idcard-signature.jpg',

    # Recruitment and onboarding. The migration itself already ran on the
    # droplet (it travelled as the ID-card migration's down_revision), so
    # these are the services and routers that were missing -- without them
    # main.py imports app.api.recruitment, finds nothing, and the startup
    # guard refuses to start the application at all.
    'backend/app/services/recruitment.py',
    # The draft job profiles that fill the "Advertise a position" form.
    # api/recruitment.py imports this at module level, so leaving it out of
    # this list does not ship a form with nothing in it -- it stops the
    # backend importing at all, and the startup guard refuses to start.
    'backend/app/services/job_profiles.py',
    'backend/app/services/hiring.py',
    # The written question library. No language model is involved: a bank
    # is selected and shuffled from these, so this file IS the question
    # paper and must travel with the code that serves it.
    'backend/app/services/hiring_questions.py',
    'backend/app/services/handbook.py',
    # Offer letters: reading the policy, signing, and the hand-signed scan.
    # api/recruitment.py and api/recruit_public.py both import this at
    # module level, so a missing entry here does not ship a module without
    # the offer screens -- it stops the backend importing at all.
    'backend/app/services/offers.py',
    # The 18 handbook sections and the 43 exam questions. HB-18 lists the
    # figures management must still decide, and the handbook stays a draft
    # until a named person activates it -- deploying this does not publish
    # a staff handbook.
    'backend/app/services/handbook_content.py',
    'backend/app/api/recruitment.py',
    # Apply, sit a test, read an outcome, sign the handbook. Token in the
    # URL is the credential, exactly like verify_staff above; this router
    # must never gain a route that lists or scores anybody.
    'backend/app/api/recruit_public.py',

    # Company calendar. Stage 1 was the tables and the idempotent import;
    # stage 2 added the router, so main.py imports it and the startup guard
    # checks that it registers routes; stage 3 adds the outcome logs, the
    # action items and the attention list. app/api/calendar.py shadows
    # nothing: `import calendar` elsewhere in app/ still reaches the
    # standard library, because Python 3 has no implicit relative imports.
    #
    # c2023456789c has to be applied for stage 3 to work at all: it is what
    # makes one submitted log per event a database rule rather than a hope,
    # and without it a double submit writes two records.
    'backend/alembic/versions/c1023456789b_company_calendar.py',
    'backend/alembic/versions/c2023456789c_calendar_logging.py',
    #
    # Stage 5a: the rules a year can be generated FROM. c3023456789d adds
    # the template columns and the placements table; calendar_rules.py is
    # the recurrence vocabulary and calendar_templates.py derives the 48
    # rules from the 2027 seed. Nothing serves these yet -- there is no
    # API module and no generator -- so they travel ahead of the screen
    # that will use them, and the migration must be applied before
    # anything reads calendar_template_placements.
    'backend/alembic/versions/c3023456789d_calendar_template_rules.py',
    # Stops the audit trail redacting module_key, pass_mark, passed and
    # twenty-two other columns that hold no credential. Replaces the
    # trigger function; adds no table.
    'backend/alembic/versions/c4023456789e_audit_redaction.py',
    'backend/alembic/versions/c5023456789f_opening_categories.py',
    'backend/alembic/versions/c6023456789g_essay_answers.py',
    # offer_acceptances and offer_policy_reads, plus the append-only
    # trigger on the first. Nothing is backfilled: no offer in the database
    # has ever been signed through this route.
    'backend/alembic/versions/c7023456789h_offer_acceptance.py',
    'backend/app/services/calendar.py',
    'backend/app/services/calendar_logs.py',
    'backend/app/services/calendar_rules.py',
    'backend/app/services/calendar_templates.py',
    #
    # Stage 5b: the holiday engine. No migration -- stage 1 already created
    # calendar_years, calendar_holidays and calendar_blackouts, and this
    # fills them rather than extending them. calendar.py changes with it:
    # the two upserts now take a source and a blocks_major, so a re-import
    # of the 2027 seed corrects the Ramadan row that claimed no major event
    # could be scheduled for five weeks. Deploy the pair together.
    'backend/app/services/calendar_holidays.py',
    #
    # Stage 5c: the generator. calendar_conflicts.py is the eight rules that
    # decide whether a year may be published; calendar_generate.py puts 5a,
    # 5b and the rules together and produces a draft year. No migration.
    # calendar_templates.py changes with them: its is_major came from the
    # CADENCE and had to come from the title, or a generated year would
    # protect the board packs and leave the stock counts exposed.
    'backend/app/services/calendar_conflicts.py',
    'backend/app/services/calendar_generate.py',
    'backend/app/api/calendar.py',
    # The 2027 calendar itself. import_seed() reads these off disk, so a
    # deploy that leaves them behind means the calendar cannot be loaded --
    # and a test asserts they are present for exactly that reason. The .ics
    # is served as a download and never imported from.
    'backend/app/data/calendar/bonnesante_2027_calendar.json',
    'backend/app/data/calendar/bonnesante_2027_events.csv',
    'backend/app/data/calendar/bonnesante_2027_holidays.csv',
    'backend/app/data/calendar/bonnesante_2027.ics',

    'backend/requirements.txt'
)

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host " Deploy -- $(if ($Check) {'CHECK ONLY'} else {'APPLY'})" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host " Droplet : $IP"
Write-Host " Site    : $Site"
Write-Host " Backend : $($backendFiles.Count) file(s)"
Write-Host " Frontend: $(if ($BackendOnly) {'skipped'} elseif ($SkipBuild) {'existing build'} else {'rebuild'})"

# ---------------------------------------------------------------------------
# 1. SSH
# ---------------------------------------------------------------------------
Step 1 "Testing SSH..."
ssh @sshRun $target "echo ssh-ok"
if ($LASTEXITCODE -ne 0) {
    Fail "SSH to $target failed (exit $LASTEXITCODE)."
    Write-Host @"
  Diagnose:  ssh -v -o ConnectTimeout=20 $target "echo ok"

  If ping ALSO times out but the site still serves traffic, nothing on the
  droplet is blocking you -- it is upstream. Check the DigitalOcean panel:
  Networking -> Firewalls (something allowing 80/443 but not 22), or your home
  IP changed. The browser console at Droplets -> ASTROMARCHANT -> Access ->
  Launch Droplet Console works without SSH.
"@ -ForegroundColor Yellow
    exit 1
}
Ok "SSH reachable"

# ---------------------------------------------------------------------------
# 2. What is on the droplet now
# ---------------------------------------------------------------------------
Step 2 "Droplet state (read-only)..."
$preflight = @'
#!/bin/bash
cd /root/astroaxis_control || exit 1
compose() { if command -v docker-compose >/dev/null 2>&1; then docker-compose "$@"; else docker compose "$@"; fi; }
echo "--- container ---"
docker ps --filter name=astroaxis_backend --format '{{.Names}} | {{.Status}}'
echo "--- alembic ---"
compose exec -T backend alembic current 2>&1 | tail -2
echo "--- host reachability (this is what nginx sees) ---"
curl -s -o /dev/null -m 8 -w "  127.0.0.1:8004/api/health  HTTP %{http_code}\n" http://127.0.0.1:8004/api/health
echo "--- disk / memory ---"
df -h / | tail -1
free -m | head -2 | tail -1
'@
$pf = Join-Path $stage "preflight.sh"
WriteRemoteScript $preflight $pf
scp @sshOpts -q $pf "${target}:/root/deploy-preflight.sh"
ssh @sshRun $target 'bash /root/deploy-preflight.sh; rm -f /root/deploy-preflight.sh'

if ($Check) {
    Write-Host "`n CHECK ONLY -- nothing was changed." -ForegroundColor Yellow
    Write-Host " Run .\deploy.ps1 to build and deploy." -ForegroundColor Yellow
    exit 0
}

# ---------------------------------------------------------------------------
# 3. Build the frontend
# ---------------------------------------------------------------------------
if (-not $BackendOnly -and -not $SkipBuild) {
    Step 3 "Building frontend (npm run build)..."
    Push-Location (Join-Path $root 'frontend')
    try {
        # CI=false so warnings are not promoted to errors; GENERATE_SOURCEMAP=false
        # keeps the upload small and the maps off a public server.
        $env:CI = 'false'
        $env:GENERATE_SOURCEMAP = 'false'
        & npx --no-install react-scripts build
        if ($LASTEXITCODE -ne 0) { throw "react-scripts build failed (exit $LASTEXITCODE)" }
    } finally {
        Remove-Item Env:CI -ErrorAction SilentlyContinue
        Remove-Item Env:GENERATE_SOURCEMAP -ErrorAction SilentlyContinue
        Pop-Location
    }
    Ok "frontend built"
} else {
    Step 3 "Frontend build skipped"
}

# ---------------------------------------------------------------------------
# 4. Upload backend
# ---------------------------------------------------------------------------
Step 4 "Uploading backend files..."
# ONE CONNECTION, NOT ONE PER FILE.
# This used to scp each file separately -- around 180 SSH handshakes into a
# 1 GB droplet. It failed mid-run with "Connection closed" and left the
# backend half-updated: some files new, some old, migrations not yet run.
# A half-deployed app is worse than one that did not deploy, so the files
# now go up as a single tarball and are unpacked in one step.
# The explicit $backendFiles list is still the source of truth -- nothing
# is swept up that is not named there.
$missing = @()
foreach ($rel in $backendFiles) {
    if (-not (Test-Path (Join-Path $root $rel))) { $missing += $rel }
}
if ($missing.Count -gt 0) {
    Fail ("missing locally: " + ($missing -join ', '))
    exit 1
}

$payload = Join-Path $stage 'backend-files'
if (Test-Path $payload) { Remove-Item $payload -Recurse -Force }
New-Item -ItemType Directory -Path $payload -Force | Out-Null
foreach ($rel in $backendFiles) {
    $dst = Join-Path $payload $rel
    $dstDir = Split-Path $dst -Parent
    if (-not (Test-Path $dstDir)) {
        New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
    }
    Copy-Item (Join-Path $root $rel) $dst -Force
}

$btar = Join-Path $stage 'backend-files.tar.gz'
if (Test-Path $btar) { Remove-Item $btar -Force }
Push-Location $payload
tar -czf $btar .
Pop-Location
if (-not (Test-Path $btar)) { Fail "could not package backend files"; exit 1 }
Ok ("{0} files, {1} KB" -f $backendFiles.Count, [math]::Round((Get-Item $btar).Length / 1KB, 1))

scp @sshOpts -q $btar "${target}:/root/backend-files.tar.gz"
if ($LASTEXITCODE -ne 0) { Fail "backend upload failed"; exit 1 }

# Verified before anything restarts, so a torn transfer is caught by tar
# rather than by the app failing to import halfway through a migration.
$unpack = @'
set -e
cd /root/astroaxis_control
tar -tzf /root/backend-files.tar.gz >/dev/null
tar -xzf /root/backend-files.tar.gz -C /root/astroaxis_control
rm -f /root/backend-files.tar.gz
echo "unpacked"
'@
$up = Join-Path $stage 'unpack.sh'
WriteRemoteScript $unpack $up
scp @sshOpts -q $up "${target}:/root/deploy-unpack.sh"
if ($LASTEXITCODE -ne 0) { Fail "could not send unpack script"; exit 1 }
ssh @sshRun $target 'bash /root/deploy-unpack.sh; rm -f /root/deploy-unpack.sh'
if ($LASTEXITCODE -ne 0) { Fail "backend unpack failed"; exit 1 }
Ok "backend files in place"

# ---------------------------------------------------------------------------
# 5. Upload frontend
# ---------------------------------------------------------------------------
if (-not $BackendOnly) {
    Step 5 "Packaging and uploading frontend..."
    $buildDir = Join-Path $root 'frontend\build'
    if (-not (Test-Path (Join-Path $buildDir 'index.html'))) {
        Fail "frontend\build has no index.html. Run without -SkipBuild."
        exit 1
    }
    $tar = Join-Path $stage 'frontend-build.tar.gz'
    if (Test-Path $tar) { Remove-Item $tar -Force }
    Push-Location $buildDir
    tar -czf $tar .
    Pop-Location
    Ok ("frontend-build.tar.gz = {0} MB" -f [math]::Round((Get-Item $tar).Length / 1MB, 2))
    scp @sshOpts -q $tar "${target}:/root/frontend-build.tar.gz"
    if ($LASTEXITCODE -ne 0) { Fail "frontend upload failed"; exit 1 }
} else {
    Step 5 "Frontend upload skipped (-BackendOnly)"
}

# ---------------------------------------------------------------------------
# 6. Migrate, restart, verify -- on the droplet
# ---------------------------------------------------------------------------
Step 6 "Migrating and restarting..."
$doFrontend = if ($BackendOnly) { 'false' } else { 'true' }
$deploy = @"
#!/bin/bash
set -e
cd /root/astroaxis_control
compose() { if command -v docker-compose >/dev/null 2>&1; then docker-compose "`$@"; else docker compose "`$@"; fi; }

probe() { curl -s -o /dev/null -m 8 -w '%{http_code}' http://127.0.0.1:8004/api/health || echo 000; }

# The app bootstraps a number of schemas before it serves, and on this droplet
# (one core, 961MB) that takes well over a minute. Probing once after a fixed
# sleep reported a perfectly healthy deploy as a failure twice -- which is
# worse than useless, because a REAL failure looks identical and gets waved
# away. So wait for readiness rather than guessing how long it takes.
wait_ready() {
  i=0; c=000
  while [ `$i -lt `$1 ]; do
    c=`$(probe)
    [ "`$c" = "200" ] && { echo "`$c"; return 0; }
    i=`$((i+1)); sleep 3
  done
  echo "`$c"
}

if [ "$doFrontend" = "true" ]; then
  ts=`$(date +%Y%m%d_%H%M%S)
  if [ -d frontend/build ]; then mv frontend/build "frontend/build.backup.`$ts"; fi
  mkdir -p frontend/build
  tar -xzf /root/frontend-build.tar.gz -C frontend/build/
  rm -f /root/frontend-build.tar.gz
  echo "frontend deployed (previous kept as frontend/build.backup.`$ts)"
  # Keep only the three most recent backups; this box has 25 GB.
  ls -1dt frontend/build.backup.* 2>/dev/null | tail -n +4 | xargs -r rm -rf
fi

echo "--- migrations ---"
compose exec -T backend alembic upgrade head 2>&1 | grep -Ev '^INFO' || true
compose exec -T backend alembic current 2>&1 | tail -1

echo "--- restart ---"
# stderr folded into stdout ON THE DROPLET. docker-compose announces
# "Restarting astroaxis_backend ..." on stderr, and Windows PowerShell 5.1
# turns a native command's stderr into an error record -- which reported
# this deploy as FAILED twice while every migration and the restart had in
# fact succeeded. A deploy that cries wolf is a deploy nobody reads.
compose restart backend 2>&1
code=`$(wait_ready 40)
echo "after restart: HTTP `$code (waited up to 120s)"

# docker-compose 1.29.2 cannot RECREATE a container against a modern engine
# (KeyError 'ContainerConfig'), and a plain restart can leave the published
# port unbound -- which is a 502 at nginx even though the app is healthy
# inside. Removing the container first sidesteps both: there is no old
# container to migrate volumes from.
if [ "`$code" != "200" ]; then
  echo "not reachable on the host -- recreating the container"
  compose rm -sf backend 2>&1
  compose up -d backend 2>&1
  code=`$(wait_ready 60)
  echo "after recreate: HTTP `$code (waited up to 180s)"
fi

if [ "`$code" != "200" ]; then
  echo "STILL DOWN -- last 30 log lines:"
  compose logs --tail=30 backend 2>&1 | tail -30
  exit 1
fi

echo "--- route check (401 = exists and guarded) ---"
for p in /api/health /api/payments/health /api/wallet/me /api/calls/me /api/geography/states /api/distributors; do
  printf '  %-32s HTTP ' "`$p"
  curl -s -o /dev/null -m 8 -w '%{http_code}\n' "http://127.0.0.1:8004`$p" || echo 000
done
"@
$dp = Join-Path $stage 'deploy.sh'
WriteRemoteScript $deploy $dp
scp @sshOpts -q $dp "${target}:/root/deploy-run.sh"
ssh @sshRun $target 'bash /root/deploy-run.sh; rc=$?; rm -f /root/deploy-run.sh; exit $rc'
if ($LASTEXITCODE -ne 0) {
    Fail "Remote deploy failed -- see the log lines above."
    Write-Host @"
  The app may be running the new code but unreachable, or failing to import.
  Recover with:
      ssh -n $target "cd $remote && docker-compose rm -sf backend && docker-compose up -d backend"

  Do NOT `git checkout` backend/ -- roughly 40 files there were deployed by scp
  and never committed, so that would revert unrelated work.
"@ -ForegroundColor Yellow
    exit 1
}

# ---------------------------------------------------------------------------
# 7. External verification
# ---------------------------------------------------------------------------
Step 7 "External check..."
Start-Sleep -Seconds 4
$allGood = $true
foreach ($path in '/api/health', '/api/payments/health', '/api/wallet/me', '/api/calls/me', '/api/geography/states', '/api/distributors') {
    try {
        $r = Invoke-WebRequest -Uri "$Site$path" -Method GET -TimeoutSec 20 -UseBasicParsing
        Ok ("{0,-32} HTTP {1}" -f $path, $r.StatusCode)
    } catch {
        $code = $_.Exception.Response.StatusCode.value__
        if ($code -in 401, 403) {
            Ok ("{0,-32} HTTP {1} (guarded -- route exists)" -f $path, $code)
        } elseif ($code) {
            Warn ("{0,-32} HTTP {1}" -f $path, $code); $allGood = $false
        } else {
            Fail ("{0,-32} {1}" -f $path, $_.Exception.Message); $allGood = $false
        }
    }
}

if ($allGood) {
    Write-Host "`n==========================================" -ForegroundColor Green
    Write-Host " Deployed and verified." -ForegroundColor Green
    Write-Host "==========================================" -ForegroundColor Green
} else {
    Write-Host "`n Deployed, but the external check was not clean." -ForegroundColor Yellow
    Write-Host " The host probe passed, so the app is up -- suspect nginx." -ForegroundColor Yellow
    Write-Host " Check: ssh -n $target 'systemctl status nginx; nginx -t'" -ForegroundColor Yellow
}

Write-Host @"

Hard-refresh the browser (Ctrl+F5) -- the PWA service worker caches the old
bundle otherwise.
"@ -ForegroundColor Gray

# WHAT CHANGED: READ FROM GIT, NOT TYPED HERE
# -------------------------------------------
# This used to be ~290 lines of hand-written release notes. They were
# accurate the week they were written and then quietly rotted: by 11 Dec 2026
# every deploy was still announcing the distributor phases 1-12 and said
# nothing about the modules shipped after them. Worse, the notes had begun
# contradicting themselves -- one bullet said all 774 LGAs were seeded while
# the closing paragraph told the reader to go and import them. The database
# has 774. That paragraph would have sent somebody to re-import over live
# data on the strength of the deploy output.
#
# A fixed string cannot describe a particular deploy, so it no longer tries.
# The log is read from the repository, which cannot drift from what is in it.
Write-Host "What changed (most recent commits):" -ForegroundColor Gray
$log = & git -C $root log --oneline --no-decorate -8 2>$null
if ($LASTEXITCODE -eq 0 -and $log) {
    $log | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }
} else {
    Write-Host "  (git log unavailable here)" -ForegroundColor DarkGray
}
# Most of this droplet's backend was uploaded and never committed, so the log
# above routinely does NOT describe what was just deployed. Saying so is the
# difference between a useful log and a misleading one.
$dirty = @(& git -C $root status --porcelain 2>$null)
if ($LASTEXITCODE -eq 0 -and $dirty.Count -gt 0) {
    Write-Host ("  NOTE: {0} file(s) in the working tree are not committed." -f $dirty.Count) -ForegroundColor Yellow
    Write-Host "  The droplet has them now; git does not. The commits above do" -ForegroundColor Yellow
    Write-Host "  not describe what was just deployed." -ForegroundColor Yellow
}

# STANDING CAUTIONS
# -----------------
# Not a changelog. These are properties of the system that are true right
# now, cost money or trust if forgotten, and are visible on no screen. Each
# was checked against production on 11 Dec 2026. Delete an entry when it
# stops being true; do not add one here just because a feature shipped.
Write-Host @"

Standing cautions -- true between deploys, not a list of what is new:

  * EVERY SHAREABLE LINK IS A PASSWORD. Distributor ordering, job adverts, a
    candidate's own page, an onboarding pack, a delivery code, a meeting
    guest link: the token in the URL IS the credential. Each is shown ONCE
    when it is made and only its fingerprint is stored, so none can be
    recovered. Reissuing mints a new one and kills the old one, even if
    somebody is already holding it.

  * THE STAFF HANDBOOK IS NOT LIVE. Nothing is seeded in production. Loading
    it creates 18 DRAFTS, and a named person must activate them before
    anything reaches an employee. HB-18 lists every figure management has
    still to decide, and no lawyer has read the text.

  * STOCK THAT MOVED BEFORE BATCH TRACKING CANNOT BE TRACED. None of the 909
    historical stock movements carries a batch, and nothing invented one --
    that would be fabricating a traceability record. The screens report
    traceable and untraceable as two quantities, never as a percentage.

  * THE COMPLIANCE CHECKLIST IS COMPANY POLICY, NOT LAW. To mark an item
    regulatory you must name the authority imposing it; the database refuses
    a regulatory claim without one. The app does not write your contracts
    either -- paste in text your legal adviser has approved.

  * NO REGULATOR IS EVER NOTIFIED AUTOMATICALLY. An adverse-event flag
    records that a reporting duty may have arisen. A person discharges it.
"@ -ForegroundColor Gray
