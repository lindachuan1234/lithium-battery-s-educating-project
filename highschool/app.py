"""高中数学平台入口、账户与共享 API。"""
import os
import re
import secrets
import sqlite3
import stat
from pathlib import Path

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import ai
import assignments
import bank
import classroom
import db
import lessons
import seed
import uploads
from common import (SEMESTERS, TYPES, InvalidInput, csrf_token, current_user,
                    is_overdue, require, text_field, valid_id, wants_json)


def _local_key(folder):
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def _initialize(app):
    path = Path(app.config["DATABASE"])
    for suffix in ("", "-journal", "-wal", "-shm"):
        target = Path(str(path) + suffix)
        if target.exists() and not os.access(target, os.W_OK):
            target.chmod(stat.S_IWRITE | stat.S_IREAD)
    db.init_app(app)
    with app.app_context():
        # 必须在增量同步之前判断是否首次启动，否则知识点写入后会跳过题目。
        if not db.query("SELECT 1 FROM knowledge_points LIMIT 1", one=True):
            seed.seed(path)
        else:
            seed.sync_knowledge_points()
            seed.sync_videos()
            seed.seed_questions(db.get_db())


def create_app(config=None):
    app = Flask(__name__)
    base = Path(app.root_path)
    app.config.update(
        DATABASE=str(base / "data" / "app.db"), UPLOAD_FOLDER=str(base / "uploads"),
        VIDEO_FOLDER=str(base / "videos"), MAX_CONTENT_LENGTH=8 * 1024 * 1024,
        SECRET_KEY=os.getenv("SECRET_KEY", "").strip())
    app.config.update(config or {})
    if not app.secret_key:
        app.secret_key = _local_key(Path(app.config["DATABASE"]).parent)
    for folder in ("UPLOAD_FOLDER", "VIDEO_FOLDER"):
        Path(app.config[folder]).mkdir(exist_ok=True, parents=True)
    _initialize(app)
    app.jinja_env.globals.update(current_user=current_user, csrf_token=csrf_token,
                                 grade_semesters=SEMESTERS, question_types=TYPES)
    app.jinja_env.filters.update(is_overdue=is_overdue, photos=uploads.filenames)

    @app.before_request
    def validate_request():
        if any(isinstance(v, int) and not valid_id(v) for v in (request.view_args or {}).values()):
            abort(404)
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return
        token = session.get("_csrf_token")
        sent = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
        if not token or not sent or not sent.isascii() or not secrets.compare_digest(sent, token):
            abort(400, "页面已过期，请刷新后重试。")

    @app.errorhandler(HTTPException)
    @app.errorhandler(ai.AIError)
    @app.errorhandler(InvalidInput)
    def show_error(exc):
        if isinstance(exc, HTTPException):
            status = exc.code
            message = {401: "登录已过期，请重新登录。", 403: "你没有权限访问此内容。",
                       404: "找不到页面或资源。", 405: "操作方式不正确。",
                       413: "本次提交超过 8 MB，请压缩文件或减少数量后重试。",
                       500: "服务暂时不可用，请稍后重试。"}.get(status, exc.description)
        else:
            status = 503 if isinstance(exc, ai.AIError) else 400
            message = str(exc)
        if wants_json():
            return jsonify(error=message), status
        return render_template("error.html", status=status, message=message), status

    @app.route("/")
    def index():
        user = current_user()
        return redirect(url_for(user["role"] + "_dashboard" if user else "login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = db.query("SELECT * FROM users WHERE username=?", (username,), one=True)
        if user and password and check_password_hash(user["password_hash"], password):
            return _sign_in(user["id"], user["role"])
        return render_template("login.html", error="用户名或密码错误，请重新输入。"), 400

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            try:
                return _register_user()
            except InvalidInput as exc:
                return render_template("register.html", error=str(exc)), 400
            except sqlite3.IntegrityError:
                return render_template("register.html", error="用户名已存在，请更换。"), 409
        return render_template("register.html")

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/api/chat", methods=["POST"])
    @require()
    def api_chat():
        uid = current_user()["id"]
        data = request.get_json(silent=True)
        message = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 4000:
            raise InvalidInput("请输入 1 至 4000 个字符的问题。")
        message = message.strip()
        messages = _history(uid, 11) + [{"role": "user", "content": message}]
        reply = ai.deepseek_chat(messages)
        # 网络失败时不把错误文本或半轮对话存入上下文。
        with db.get_db() as conn:
            conn.executemany("INSERT INTO chat_messages(user_id,role,content) VALUES(?,?,?)",
                             [(uid, "user", message), (uid, "assistant", reply)])
        return jsonify(reply=reply)

    @app.route("/api/chat/history")
    @require()
    def api_chat_history():
        return jsonify(history=_history(current_user()["id"], 30))

    @app.route("/videos/<path:filename>")
    @require()
    def serve_video(filename):
        return send_from_directory(app.config["VIDEO_FOLDER"], filename, conditional=True)

    @app.route("/media/<path:filename>")
    @require()
    def media(filename):
        user = current_user()
        target = ",uploads/" + filename + ","
        allowed = db.query(
            "SELECT 1 FROM submissions s JOIN assignments a ON a.id=s.assignment_id "
            "WHERE instr(',' || s.photo_path || ',', ?) AND (s.student_id=? OR a.teacher_id=?) "
            "UNION ALL SELECT 1 FROM pending_questions WHERE teacher_id=? "
            "AND instr(',' || photo_path || ',', ?) LIMIT 1",
            (target, user["id"], user["id"], user["id"], target), one=True)
        if not allowed:
            abort(404)
        return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

    for module in (classroom, lessons, bank, assignments):
        module.register(app)
    return app


def _history(uid, limit):
    rows = db.query("SELECT role,content FROM chat_messages WHERE user_id=? ORDER BY id DESC LIMIT ?",
                    (uid, limit))
    return [dict(row) for row in reversed(rows)]


def _sign_in(uid, role):
    session.clear()
    session.update(user_id=uid, role=role)
    return redirect(url_for(role + "_dashboard"))


def _register_user():
    role = request.form.get("role")
    if role not in ("student", "teacher"):
        raise InvalidInput("请选择身份。")
    username = text_field("username", "用户名", 64, True)
    name = text_field("name", "姓名", 50, True)
    email = text_field("email", "邮箱", 254)
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise InvalidInput("请填写有效的邮箱地址。")
    password = request.form.get("password", "")
    if not password.strip() or not 6 <= len(password) <= 128:
        raise InvalidInput("密码需为 6 至 128 位，不能全为空格。")
    cls = classroom.invited_class() if role == "student" else None
    with db.get_db() as conn:
        uid = conn.execute(
            "INSERT INTO users(username,password_hash,role,name,email) VALUES(?,?,?,?,?)",
            (username, generate_password_hash(password), role, name, email)).lastrowid
        if cls:
            conn.execute("INSERT INTO enrollments(student_id,class_id) VALUES(?,?)", (uid, cls["id"]))
    return _sign_in(uid, role)


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8080)
