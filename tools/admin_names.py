"""Show the names of the administrators, and change a name.

This is a helper that can be run without the newer commands of the
application, for the case where the site has not been updated yet. It
does the same work as ``list-admins`` and ``rename-admin``.

    python tools/admin_names.py list
    python tools/admin_names.py rename OLD NEW

The password of an administrator cannot be shown, because only a
one-way hash of it is kept. The name can be shown, and it can be
changed.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _application():
    from app import create_app
    from app.extensions import db

    application = create_app()
    return application, db


def _list(db):
    from app.models import AdminUser

    admins = AdminUser.query.order_by(AdminUser.id).all()
    if not admins:
        print("هیچ مدیری ثبت نشده است.")
        return 0
    print("مدیران سایت:")
    for admin in admins:
        state = "فعال" if admin.is_active else "غیرفعال"
        kind = "مدیر کل" if admin.is_superadmin else "مدیر"
        last = admin.last_login_at.strftime("%Y-%m-%d %H:%M") if admin.last_login_at else "هنوز وارد نشده"
        print(f"  {admin.id}. {admin.username}  |  {admin.display_name}  |  {kind}  |  {state}  |  آخرین ورود: {last}")
    return 0


def _rename(db, old, new):
    from app.models import AdminUser

    new = new.strip()
    if not new:
        print("نام کاربری تازه نمی‌تواند خالی باشد.")
        return 1
    if len(new) > 80:
        print("نام کاربری نمی‌تواند بیش از ۸۰ نویسه باشد.")
        return 1
    if any(ch.isspace() for ch in new):
        print("نام کاربری نمی‌تواند فاصله داشته باشد.")
        return 1
    user = AdminUser.query.filter_by(username=old.strip()).first()
    if not user:
        names = [admin.username for admin in AdminUser.query.order_by(AdminUser.id).all()]
        print(f"مدیری با این نام کاربری پیدا نشد: {old}")
        print(f"نام‌های موجود: {', '.join(names)}" if names else "هنوز هیچ مدیری ثبت نشده است.")
        return 1
    if AdminUser.query.filter_by(username=new).first():
        print(f"این نام کاربری از پیش برای مدیر دیگری ثبت شده است: {new}")
        return 1
    previous = user.username
    user.username = new
    db.session.commit()
    print(f"نام کاربری {previous} به {new} عوض شد.")
    return 0


def main(argv):
    if not argv or argv[0] not in ("list", "rename"):
        print(__doc__)
        print("دستورها: list | rename OLD NEW")
        return 2
    application, db = _application()
    with application.app_context():
        if argv[0] == "list":
            return _list(db)
        if len(argv) < 3:
            print("نام قدیمی و نام تازه را بدهید: rename OLD NEW")
            return 2
        return _rename(db, argv[1], argv[2])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
