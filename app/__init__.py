"""Application factory for the Persian software catalogue."""
import logging
import os
from pathlib import Path
import click
from flask import Flask, g, render_template, request
from markupsafe import Markup
from flask_login import current_user
from flask_wtf.csrf import CSRFError
from limits.storage import storage_from_string
from limits.strategies import STRATEGIES


def create_app(test_config=None):
    from dotenv import load_dotenv
    load_dotenv()
    app = Flask(__name__, instance_relative_config=True, static_folder=None)
    from config import Config
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    if app.config.get("TRUST_PROXY_HEADERS"):
        # Trust exactly one local reverse proxy. The HTTPS installer binds both
        # application backends to loopback before enabling this setting.
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    from .services.compression import compress_responses, compress_static
    compress_static(app)
    compress_responses(app)

    from .services.asset_version import asset_version

    @app.template_global("visitor_account")
    def visitor_account():
        """The visitor of this request, when there is one.

        The templates use it to show the account of the visitor in the
        head of the page. It never raises: a visitor who is not signed
        in simply has no account.
        """
        from .services.visitor_auth import current_visitor
        try:
            return current_visitor()
        except Exception:
            # Outside a request, or before the tables are ready, the
            # page is simply shown without an account.
            return None

    @app.template_global("asset")
    def asset(filename: str) -> str:
        """The address of a file of the appearance, with the number of today.

        The number is taken from the content of the built files, so it
        changes when they change. A browser that keeps an old file for a
        year therefore asks for the old address and still gets a file
        that belongs with the script it already has.
        """
        from flask import url_for
        url = url_for("static", filename=filename)
        version = asset_version(app)
        if not version:
            return url
        separator = "&" if "?" in url else "?"
        return f"{url}{separator}v={version}"

    from .extensions import db, migrate, login_manager, csrf, limiter
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    # The limiter is one object for the whole process, because the
    # routes are bound to it. Two things about it belong to the
    # application that is serving the request, and not to the process:
    #
    # * the flag that says whether the limiter is on at all. It is read
    #   when the request is served, and so it is set again before each
    #   request, from the configuration of the application that serves
    #   it. This hook is registered before the limiter is given the
    #   application, so that it runs before the limiter's own hook.
    # * the counter. It must begin empty for every new application;
    #   otherwise the counter of an earlier application would turn away
    #   the requests of a later one. The place of the counter is taken
    #   from the configuration when it is given, and so the counter of
    #   one application does not trouble the next.
    @app.before_request
    def _limiter_follows_the_application():
        limiter.enabled = bool(app.config.get("RATELIMIT_ENABLED", limiter.enabled))

    if app.config.get("RATELIMIT_STORAGE_URI"):
        limiter._storage_uri = app.config["RATELIMIT_STORAGE_URI"]
    limiter.init_app(app)
    # The limiter stops early when it is told not to work, and so it
    # leaves the place of the counter and the way it counts alone. Here
    # they are made afresh, so that the counter of this application is
    # its own and the counter of an earlier application cannot turn away
    # the requests of this one.
    limiter._strategy = limiter._strategy or app.config.get(
        "RATELIMIT_STRATEGY", "fixed-window"
    )
    limiter._storage = storage_from_string(
        limiter._storage_uri or "memory://", **limiter._storage_options
    )
    limiter._limiter = STRATEGIES[limiter._strategy](limiter._storage)

    from .models import AdminUser, CustomPage, MenuItem, SiteSetting, SocialLink
    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(AdminUser, int(user_id))

    from .public.routes import bp as public_bp
    from .public.account import bp as account_bp, samples_bp
    from .admin.routes import bp as admin_bp
    app.register_blueprint(public_bp)
    app.register_blueprint(account_bp)
    app.register_blueprint(samples_bp)
    app.register_blueprint(admin_bp)
    from .agent_api import bp as agent_api_bp, discovery as agent_discovery_bp
    app.register_blueprint(agent_api_bp)
    app.register_blueprint(agent_discovery_bp)
    csrf.exempt(agent_api_bp)

    @app.context_processor
    def global_content():
        from .services.public_origin import canonical_url, public_url, request_is_legacy_http, secure_origin
        settings = {row.key: row.value for row in SiteSetting.query.all()}
        socials = SocialLink.query.filter_by(is_published=True).order_by(SocialLink.position).all()
        pages = CustomPage.query.filter_by(status="published", menu_links_enabled=True).order_by(CustomPage.menu_order, CustomPage.title).all()
        custom_items = MenuItem.query.filter_by(is_enabled=True, parent_id=None).order_by(MenuItem.location, MenuItem.position).all()
        return {"site": settings, "socials": socials, "setting": lambda key, default="": settings.get(key) or default,
                "csp_nonce": g.get("csp_nonce", ""),
                "canonical_url": canonical_url,
                "public_url": public_url,
                "secure_origin": secure_origin,
                "legacy_http": request_is_legacy_http(),
                "linked_pages": lambda content_id: CustomPage.query.filter_by(parent_content_id=content_id, status="published").order_by(CustomPage.menu_order, CustomPage.title).all(),
                "page_menus": {location: [p for p in pages if getattr(p, "show_in_" + location)] for location in ("main", "hamburger", "footer")},
                "custom_menu_items": custom_items}

    @app.template_filter("fa_num")
    def fa_num(value):
        from .services.utils import persian_digits
        return persian_digits(value)

    @app.template_filter("fa_date")
    def fa_date(value):
        from .services.utils import persian_digits
        return persian_digits(value.strftime("%Y/%m/%d %H:%M")) if value else "—"

    @app.template_filter("text_or_empty")
    def text_or_empty(value):
        """Render a text column, never the string "None".

        Every description, summary and tag column is nullable. When an
        editor saves a record without a text, Jinja would print the Python
        value "None" straight into the page. This filter turns any missing
        or blank value into an empty string so that the page only ever
        shows real content.
        """
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        return value

    @app.template_filter("safe_html")
    def safe_html(value):
        return Markup(value or "")

    @app.template_filter("media_url")
    def media_url(path):
        from flask import url_for
        if not path:
            return ""
        if path.startswith(("static/", "http://", "https://")):
            return url_for("static", filename=path[7:]) if path.startswith("static/") else path
        return url_for("public.media", filename=path)

    def _sample_frame_hosts():
        """The hosts of the samples that may be drawn inside the page.

        The list is kept small and is read from the table of the
        samples. When the table is not there yet, no sample is allowed
        and the strict policy of the site stays as it is.
        """
        from .models import PortfolioLiveLink
        from .services.frame_sources import frame_hosts
        try:
            links = PortfolioLiveLink.query.filter_by(is_published=True).all()
        except Exception:
            return []
        return frame_hosts(links)

    @app.after_request
    def security_headers(response):
        from .services.https_upgrade import csp_connect_sources
        from .services.frame_sources import csp_frame_sources
        from .services.public_origin import secure_origin
        from .services.visitor_auth import write_cookie
        response = write_cookie(response)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        script_source = "script-src 'self'"
        if g.get("csp_nonce"):
            script_source += f" 'nonce-{g.csp_nonce}'"
        policy = (f"default-src 'self'; img-src 'self' data:; media-src 'self'; "
                  f"style-src 'self' 'unsafe-inline'; {script_source}; font-src 'self'; "
                  f"connect-src 'self'; object-src 'none'; base-uri 'self'; "
                  f"form-action 'self'; frame-ancestors 'none'")
        # A sample that is drawn inside the page comes from another
        # address. The policy has no ``frame-src`` of its own, and so
        # ``default-src 'self'`` would keep it out. Only the addresses
        # that the administrator has really registered are allowed, and
        # nothing else of the policy changes.
        policy = csp_frame_sources(policy, _sample_frame_hosts())
        # The legacy-HTTP page probes the secure origin from the browser. When
        # that origin is a different host it has to be allowed explicitly;
        # nothing else about the strict policy changes.
        if request.scheme != "https":
            secure = secure_origin()
            if secure:
                policy = csp_connect_sources(policy, secure)
        response.headers.setdefault("Content-Security-Policy", policy)
        if request.path.startswith("/admin"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(error):
        return render_template("errors/500.html"), 500

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        return render_template("errors/400.html", message="نشست فرم منقضی شده است. صفحه را تازه‌سازی و دوباره تلاش کنید."), 400

    @app.errorhandler(413)
    def upload_too_large(error):
        return render_template("errors/400.html", message="حجم فایل یا درخواست بیش از سقف مجاز است. فایل کوچک‌تری انتخاب کنید.", code="۴۱۳"), 413

    @app.errorhandler(429)
    def too_many_requests(error):
        return render_template("errors/400.html", message="تعداد تلاش‌ها بیش از حد مجاز است. لطفاً کمی بعد دوباره تلاش کنید.", code="۴۲۹"), 429

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("errors/400.html", message="شما مجوز دسترسی به این بخش را ندارید.", code="۴۰۳"), 403

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_admin(username, password):
        """Create the first administrator without hard-coded credentials."""
        if len(password) < 12:
            raise click.ClickException("رمز عبور باید حداقل ۱۲ نویسه باشد.")
        if AdminUser.query.filter_by(username=username).first():
            raise click.ClickException("این نام کاربری قبلاً ثبت شده است.")
        user = AdminUser(username=username, is_superadmin=True)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo("مدیر با موفقیت ساخته شد.")

    def _find_admin(username):
        """The administrator with this name, or a clear error.

        The error shows the names that are there, so that a person who
        does not remember the name is not left guessing.
        """
        user = AdminUser.query.filter_by(username=username.strip()).first()
        if user:
            return user
        names = [admin.username for admin in AdminUser.query.order_by(AdminUser.id).all()]
        if names:
            raise click.ClickException(
                f"مدیری با این نام کاربری پیدا نشد: {username}\n"
                f"نام‌های موجود: {', '.join(names)}"
            )
        raise click.ClickException(
            f"مدیری با این نام کاربری پیدا نشد: {username}\n"
            "هنوز هیچ مدیری ثبت نشده است."
        )

    @app.cli.command("reset-admin-password")
    @click.option("--username", prompt=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def reset_admin_password(username, password):
        """Give an existing administrator a new password.

        The old password cannot be shown, because only a one-way hash of
        it is kept. This command writes a new one in its place. It asks
        for the name, so that the wrong account is never changed.
        """
        if len(password) < 12:
            raise click.ClickException("رمز عبور باید حداقل ۱۲ نویسه باشد.")
        user = _find_admin(username)
        user.set_password(password)
        db.session.commit()
        click.echo(f"رمز عبور {user.username} عوض شد.")

    @app.cli.command("list-admins")
    def list_admins():
        """Show the names of the administrators.

        The password of an administrator cannot be shown, because only a
        one-way hash of it is kept. The name can be shown, and this
        command shows it, so that the right account can be found when a
        password is to be given or a name is to be changed.
        """
        admins = AdminUser.query.order_by(AdminUser.id).all()
        if not admins:
            click.echo("هیچ مدیری ثبت نشده است.")
            return
        click.echo("مدیران سایت:")
        for admin in admins:
            state = "فعال" if admin.is_active else "غیرفعال"
            kind = "مدیر کل" if admin.is_superadmin else "مدیر"
            last = admin.last_login_at.strftime("%Y-%m-%d %H:%M") if admin.last_login_at else "هنوز وارد نشده"
            click.echo(f"  {admin.id}. {admin.username}  |  {admin.display_name}  |  {kind}  |  {state}  |  آخرین ورود: {last}")

    @app.cli.command("rename-admin")
    @click.option("--username", prompt=True)
    @click.option("--new-username", prompt=True)
    def rename_admin(username, new_username):
        """Give an administrator a new name.

        The name is what the person types to sign in, and so a name
        that is hard to remember is a problem. This command writes a new
        one in its place. The old name is asked for, so that the wrong
        account is never changed.
        """
        new_username = new_username.strip()
        if not new_username:
            raise click.ClickException("نام کاربری تازه نمی‌تواند خالی باشد.")
        if len(new_username) > 80:
            raise click.ClickException("نام کاربری نمی‌تواند بیش از ۸۰ نویسه باشد.")
        if any(ch.isspace() for ch in new_username):
            raise click.ClickException("نام کاربری نمی‌تواند فاصله داشته باشد.")
        user = _find_admin(username)
        if user.username == new_username:
            click.echo(f"نام کاربری از پیش {new_username} است.")
            return
        taken = AdminUser.query.filter_by(username=new_username).first()
        if taken:
            raise click.ClickException(
                f"این نام کاربری از پیش برای مدیر دیگری ثبت شده است: {new_username}"
            )
        old = user.username
        user.username = new_username
        db.session.commit()
        click.echo(f"نام کاربری {old} به {new_username} عوض شد.")

    @app.cli.command("seed-content")
    def seed_content():
        """Idempotently seed repository analysis and editable initial content."""
        from scripts.seed_data import seed
        seed()
        click.echo("داده‌های اولیه ثبت/به‌روز شد.")

    @app.cli.command("status")
    @click.option("--cert-path", default=None, help="مسیر دستی فایل گواهی همسایه.")
    def status_command(cert_path):
        """Show the public address of the site and the state of its HTTPS."""
        from .services.tls_manager import collect_status

        cert_path = cert_path or app.config.get("TLS_CERT_PATH") or None
        public_port = app.config.get("HTTPS_PUBLIC_PORT")
        http_port = app.config.get("HTTP_PUBLIC_PORT")
        origin = app.config.get("PUBLIC_ORIGIN") or app.config.get("SITE_URL") or ""

        state = collect_status(
            explicit_cert_path=cert_path,
            public_port=public_port,
            http_port=http_port,
            site_url=origin,
        )

        click.echo("وضعیت سایت RunUp")
        click.echo("─────────────────")
        if state.site_url:
            click.echo(f"نشانی سایت: {state.site_url}")
        else:
            click.echo("نشانی سایت: در پیکربندی ثبت نشده است.")

        if state.enabled and state.certificate:
            click.echo("HTTPS: روشن")
            click.echo(f"اعتبار گواهی: {state.certificate.expires_in} (تا {state.certificate.not_after.strftime('%Y-%m-%d %H:%M')} UTC)")
            if state.source_path:
                click.echo(f"منبع گواهی: {state.source_path}")
            if state.public_port:
                click.echo(f"درگاه HTTPS: {state.public_port}")
            if state.http_port:
                click.echo(f"لینک قدیمی HTTP: درگاه {state.http_port} (به نشانی امن هدایت می‌شود)")
        else:
            click.echo("HTTPS: خاموش")
            click.echo(f"دلیل: {state.reason}")
            if state.detail:
                click.echo(f"توضیح: {state.detail}")
            click.echo("اقدام لازم: فایل گواهی همسایه باید در دسترس و خوانا باشد؛ سایت خودش هر چند دقیقه دوباره بررسی می‌کند.")

    logging.basicConfig(level=app.config["LOG_LEVEL"], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return app
