"""API app factory. Run with: uvicorn --factory app.api.main:create_app"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.api import admin, email_login, pages, purge, trial
from app import founder, trial_rules
from app.applog import show_app_logs
from app.api.errors import install_error_handlers
from app.api.mail import Mailer
from app.api.routes import MAX_BODY_BYTES, NAME_CHECKS_PER_MINUTE, PerKeyLimit, router
from app.api.service import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_SITES_PER_KEY,
    Clock,
    SiteService,
    TrialLimits,
    system_clock,
)
from app.api.trial import TrialKeys, origin_of
from app.api.turnstile import TurnstileVerifier, Verifier
from app.config import Settings, get_settings, load_zone
from app.legal import Legal
from app.siteurl import sites_frame_source
from app.storage import mime
from app.storage.layout import Layout
from app.ui import Analytics
from app.ui import seo
from app.ui.pages import (
    AI_BUILDER_PATH,
    PRICING_PATH,
    SECURITY_PATH,
    AGENTACK_FAVICON_LINKS,
    DataFacts,
    ProductFacts,
    TrialInfo,
    about_page,
    ai_builder_page,
    app_not_found_page,
    build_page,
    cv_page,
    mcp_page,
    personal_page,
    ways_page,
    ag_header,
    api_home,
    api_landing,
    connect_page,
    dashboard_page,
    pricing_page,
    privacy_page,
    security_page,
    signed_in_start,
    site_footer,
    terms_page,
)


def data_facts(settings: Settings, analytics: Analytics) -> DataFacts:
    """The Privacy Policy's numbers, from the constants and settings that enforce them."""
    return DataFacts(
        link_minutes=int(email_login.LINK_TTL.total_seconds() // 60),
        link_records_hours=int(email_login.LINK_RECORDS_KEPT.total_seconds() // 3600),
        browser_cookie=email_login.BROWSER_COOKIE,
        browser_cookie_minutes=int(email_login.HOUR.total_seconds() // 60),
        session_cookie=email_login.SESSION_COOKIE,
        session_days=email_login.SESSION_TTL.days,
        expired_notice_days=purge.MARKER_DAYS,
        purge_minutes=max(1, round(settings.purge_interval_seconds / 60)),
        guest_ip_hash_days=purge.TRIAL_IP_HASH_DAYS,
        ga=analytics.enabled,
        clarity=analytics.enabled and bool(analytics.clarity_id),
    )


def create_app(
    settings: Settings | None = None,
    *,
    clock: Clock = system_clock,
    turnstile: Verifier | None = None,
    mailer: Mailer | None = None,
) -> FastAPI:
    """clock, turnstile and mailer are for tests: a fake clock, a verifier that never calls
    Cloudflare, and a mailer that never sends. Trial keys are on only when
    TURNSTILE_SECRET_KEY is set; email sign-in only with a mailer (Resend settings, or a
    localhost API URL) and IP_HASH_SALT."""
    settings = settings or get_settings()
    show_app_logs()
    limits = trial_rules.limits_from(settings)
    service = SiteService(
        Layout(settings.data_dir),
        settings.sites_base_url,
        clock,
        limits,
        settings.contact_email,
        sites_domain=settings.sites_domain,
    )
    trial_keys = None
    if settings.turnstile_secret_key:
        verifier = turnstile or TurnstileVerifier(settings.turnstile_secret_key)
        trial_keys = TrialKeys(service, settings, verifier)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Creates sites/ and slugs/, then runs crash recovery before serving anything.
        await run_in_threadpool(service.recover)
        yield

    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        lifespan=lifespan,
    )
    app.state.service = service
    # POST /v1/build-tokens checks that browser requests come from here (routes.from_this_origin).
    app.state.api_origin = origin_of(settings.api_base_url)
    app.state.name_checks = PerKeyLimit(NAME_CHECKS_PER_MINUTE)
    app.state.trial_keys = trial_keys
    mailer = mailer or email_login.make_mailer(settings)
    app.state.email_login = (
        email_login.EmailLogin(service, settings, mailer)
        if mailer is not None and len(settings.ip_hash_salt) >= trial.MIN_SALT_LENGTH
        else None
    )
    # /admin exists only when ADMIN_PASSWORD is set (and long enough). An unknown
    # AGENTACK_ADMIN_TIMEZONE stops the start either way.
    admin_zone = load_zone(settings.admin_timezone)
    app.state.admin = (
        admin.AdminAuth(
            settings.admin_password,
            settings.api_base_url,
            settings.client_ip_header,
            clock,
            settings.data_dir,
            zone=admin_zone,
        )
        if settings.admin_password
        else None
    )
    analytics = Analytics.from_settings(settings)
    app.state.analytics = analytics
    legal = Legal.from_settings(settings)
    app.state.home_csp = pages.page_csp(analytics)
    app.state.dashboard_csp = pages.page_csp(analytics, ga_only=True)
    # HTML pages are built once here, from settings and the real limits.
    app.state.docs_page = api_landing(
        settings.api_base_url,
        settings.sites_base_url,
        max_body_bytes=MAX_BODY_BYTES,
        max_file_bytes=MAX_FILE_BYTES,
        max_files=MAX_FILES,
        max_sites_per_key=MAX_SITES_PER_KEY,
        extensions=mime.CONTENT_TYPES,
        trial_key_minutes=settings.trial_key_ttl_minutes if trial_keys else None,
        trial_info=TrialInfo.from_settings(settings) if trial_keys else None,
        analytics=analytics,
        mcp_url=settings.mcp_url,
        legal=legal,
        sites_domain=settings.sites_domain,
    )
    facts = ProductFacts(
        settings.api_base_url,
        settings.sites_base_url,
        max_body_bytes=MAX_BODY_BYTES,
        max_file_bytes=MAX_FILE_BYTES,
        max_files=MAX_FILES,
        max_sites_per_key=MAX_SITES_PER_KEY,
        extensions=tuple(mime.CONTENT_TYPES),
        trial=TrialInfo.from_settings(settings) if trial_keys else None,
        index_user_sites=settings.index_user_sites,
        mcp_url=settings.mcp_url,
        github_url=settings.github_url,
        legal=legal,
        founder=founder.from_settings(settings),
        sites_domain=settings.sites_domain,
        build_url=settings.build_url,
        build_providers=settings.build_providers,
    )
    # The founder's photo, read once above; served from memory at /about/founder.<ext>.
    app.state.founder_photo = facts.founder.photo if facts.founder is not None else None
    app.state.home_page = api_home(facts, analytics)
    # About, Privacy and Terms: no script, no analytics; the Privacy numbers come from the code.
    app.state.about_page = about_page(facts)
    # The 404 a browser gets for a page that does not exist (API clients still get JSON).
    app.state.not_found_page = app_not_found_page(facts)
    app.state.privacy_page = privacy_page(facts, data_facts(settings, analytics))
    app.state.terms_page = terms_page(facts)
    # Pricing and Security; security.txt (RFC 9116) only with an abuse address, its Expires
    # computed now, at startup.
    app.state.security_txt = seo.security_txt(settings.api_base_url, settings.abuse_email, clock())
    app.state.pricing_page = pricing_page(facts, seo.PAGE_UPDATED[PRICING_PATH])
    app.state.security_page = security_page(
        facts, seo.PAGE_UPDATED[SECURITY_PATH], security_txt=app.state.security_txt is not None
    )
    # Guides for people, and the MCP server page for developers (only with an MCP URL).
    app.state.personal_page = personal_page(facts)
    app.state.cv_page = cv_page(facts)
    app.state.ways_page = ways_page(facts)
    # The AI website builder page explains /build, so it exists only with a build URL.
    app.state.ai_builder_page = (
        ai_builder_page(facts, seo.PAGE_UPDATED[AI_BUILDER_PATH]) if settings.build_url else None
    )
    app.state.mcp_page = mcp_page(facts) if settings.mcp_url else None
    # /connect (steps to add AgenTack to a chat app) exists only with a hosted MCP server.
    app.state.connect_page = (
        connect_page(facts, settings.trial_max_sites, settings.contact_email, analytics) if settings.mcp_url else None
    )
    app.state.robots_txt = seo.robots_txt(settings.api_base_url).encode()
    app.state.sitemap_xml = seo.sitemap_xml(
        settings.api_base_url, connect=bool(settings.mcp_url), build=bool(settings.build_url)
    ).encode()
    app.state.llms_txt = seo.llms_txt(facts).encode()
    app.state.llms_full_txt = seo.llms_full_txt(facts).encode()
    # "Try as a guest" needs free keys: the sites home page makes them (it runs the bot check).
    # The secret is what turns them on here; the site key is the sites server's setting.
    free_keys = bool(settings.turnstile_secret_key)
    # "Keep my sites" confirms an email, so it needs email sign-in as well as the setting.
    keep_on = settings.keep_enabled and app.state.email_login is not None
    app.state.dashboard_page = dashboard_page(
        settings.sites_base_url,
        keep_on,
        analytics,
        guest_url=settings.sites_base_url.rstrip("/") + "/guest" if free_keys else "",
        trial_minutes=settings.trial_key_ttl_minutes,
        trial_max_sites=settings.trial_max_sites,
        header_html=ag_header(facts),
        email_login=app.state.email_login is not None,
        contact_email=settings.contact_email,
        legal=legal,
        sites_domain=settings.sites_domain,
        build=bool(settings.build_url),
    )
    # The email sign-in pages (/auth/verify) use the same light header.
    app.state.ag_header_html = ag_header(facts)
    app.state.agentack_favicon_links = AGENTACK_FAVICON_LINKS
    app.state.people_footer = site_footer(legal, build=bool(settings.build_url))
    # A browser that sends a session cookie starts on "Loading your sites…" (no sign-in flash).
    app.state.dashboard_page_session = signed_in_start(app.state.dashboard_page)
    app.state.agents_dashboard_page = dashboard_page(
        settings.sites_base_url, keep_on, analytics, agents=True, legal=legal, sites_domain=settings.sites_domain
    )
    # Build with AI (README "Build with AI"): /build and /build.js only with a build URL. Its
    # CSP may connect to the build service and frame its drafts and the sites; no other page's may.
    # /build's sign-in card is /login's: guest first (with free keys on), then email, then the key.
    build_signin = {
        "guest_url": settings.sites_base_url.rstrip("/") + "/guest" if free_keys else "",
        "email_login": app.state.email_login is not None,
        "keep_enabled": keep_on,
    }
    app.state.build_page = build_page(facts, ag_header(facts), **build_signin) if settings.build_url else None
    app.state.build_page_session = (
        build_page(facts, ag_header(facts), signed_in=True, **build_signin) if settings.build_url else None
    )
    app.state.build_csp = (
        pages.build_csp(origin_of(settings.build_url), sites_frame_source(settings.sites_base_url, settings.sites_domain))
        if settings.build_url
        else None
    )
    install_error_handlers(app)
    app.include_router(router)
    app.include_router(trial.router)
    app.include_router(email_login.router)
    app.include_router(pages.router)
    app.include_router(admin.router)
    return app
