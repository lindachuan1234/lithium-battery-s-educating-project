"""各页面共用的登录状态、输入校验与日期处理。"""
import secrets
from datetime import datetime
from functools import wraps

from flask import abort, g, redirect, request, session, url_for

import db

SEMESTERS = ("高一上", "高一下", "高二上", "高二下", "高三上", "高三下")
TYPES = {"choice": "选择题", "fill": "填空题", "answer": "解答题"}


class InvalidInput(ValueError):
    """只放可直接展示的校验提示。"""


def current_user():
    if "user" not in g:
        uid = session.get("user_id")
        g.user = db.query("SELECT id, name, role FROM users WHERE id=?", (uid,), one=True) if uid else None
    return g.user


def csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(16)
    return session["_csrf_token"]


def wants_json():
    return request.is_json or request.path.startswith("/api/") or request.path.endswith("/progress")


def require(role=None):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if not user:
                if wants_json():
                    abort(401)
                return redirect(url_for("login"))
            if role and user["role"] != role:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def valid_id(value):
    text = str(value)
    if text.isascii() and text.isdigit() and len(text) <= 19 and 0 < int(text) < 2**63:
        return int(text)
    return None


def text_field(field, label, limit, required=False):
    value = request.form.get(field, "").strip()
    if required and not value:
        raise InvalidInput(f"请填写{label}。")
    if len(value) > limit:
        raise InvalidInput(f"{label}不能超过 {limit} 个字符。")
    return value


def now():
    return datetime.now().isoformat(" ", timespec="seconds")


def is_overdue(value):
    if not value:
        return False
    try:
        deadline = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return datetime.now(deadline.tzinfo) >= deadline


def read_deadline():
    value = request.form.get("due_at", "").strip()
    if not value:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise InvalidInput("请填写有效的截止日期和时间。")
    if is_overdue(value):
        raise InvalidInput("截止时间应晚于当前时间，留空表示不限时。")
    return value


def teacher_classes():
    return db.query(
        "SELECT c.*, (SELECT COUNT(*) FROM enrollments WHERE class_id=c.id) AS students, "
        "(SELECT COUNT(*) FROM assignments WHERE class_id=c.id) AS assignments "
        "FROM classes c WHERE teacher_id=? ORDER BY c.id DESC", (current_user()["id"],))
