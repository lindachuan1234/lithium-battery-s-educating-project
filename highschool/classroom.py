"""班级、邀请码及师生消息。"""
import secrets

from flask import abort, flash, redirect, render_template, request, url_for

import db
from common import (SEMESTERS, InvalidInput, current_user, now, require,
                    teacher_classes, text_field, valid_id)


def invited_class():
    code = text_field("invite_code", "班级邀请码", 8, True).upper()
    cls = db.query("SELECT * FROM classes WHERE invite_code=?", (code,), one=True)
    if not cls:
        raise InvalidInput("班级邀请码无效，请向老师核对 8 位邀请码。")
    return cls


def _teacher_class(cid):
    cls = db.query("SELECT * FROM classes WHERE id=? AND teacher_id=?",
                   (cid, current_user()["id"]), one=True)
    if not cls:
        abort(403)
    return cls


def _student_classes(student_id):
    """从本人的选课记录查同班同学，保留暂时只有自己一人的班级。"""
    rows = db.query(
        "SELECT c.id, c.grade_semester, c.name, teacher.name AS teacher, peer.name AS classmate "
        "FROM enrollments mine JOIN classes c ON c.id=mine.class_id "
        "JOIN users teacher ON teacher.id=c.teacher_id "
        "LEFT JOIN enrollments others ON others.class_id=mine.class_id AND others.student_id<>mine.student_id "
        "LEFT JOIN users peer ON peer.id=others.student_id AND peer.role='student' "
        "WHERE mine.student_id=? ORDER BY mine.id DESC, peer.name COLLATE NOCASE, peer.id",
        (student_id,))
    classes = {}
    for row in rows:
        cid = row["id"]
        if cid not in classes:
            classes[cid] = dict(name=row["name"], grade_semester=row["grade_semester"],
                                teacher=row["teacher"], classmates=[])
        if row["classmate"] is not None:
            classes[cid]["classmates"].append(row["classmate"])
    return list(classes.values())


def _contacts(user):
    if user["role"] == "teacher":
        return db.query(
            "SELECT u.id,u.name,group_concat(c.name,'、') AS classes FROM users u "
            "JOIN enrollments e ON e.student_id=u.id JOIN classes c ON c.id=e.class_id "
            "WHERE c.teacher_id=? GROUP BY u.id ORDER BY u.name", (user["id"],))
    return db.query(
        "SELECT DISTINCT u.id,u.name FROM users u JOIN classes c ON c.teacher_id=u.id "
        "JOIN enrollments e ON e.class_id=c.id WHERE e.student_id=? ORDER BY u.name", (user["id"],))


def _mailbox():
    user = current_user()
    contacts = _contacts(user)
    error = None
    if request.method == "POST":
        try:
            recipient = valid_id(request.form.get("recipient_id"))
            if not any(c["id"] == recipient for c in contacts):
                raise InvalidInput("请选择本班的收件人。")
            subject = text_field("subject", "主题", 100)
            body = text_field("body", "正文", 5000, True)
            db.execute("INSERT INTO messages(sender_id,recipient_id,subject,body) VALUES(?,?,?,?)",
                       (user["id"], recipient, subject or None, body))
            flash("消息已发送。")
            return redirect(request.path)
        except InvalidInput as exc:
            error = str(exc)
    rows = db.query(
        "SELECT m.*,s.name AS sender_name,r.name AS recipient_name FROM messages m "
        "JOIN users s ON s.id=m.sender_id JOIN users r ON r.id=m.recipient_id "
        "WHERE m.sender_id=? OR m.recipient_id=? ORDER BY m.id DESC", (user["id"], user["id"]))
    return render_template("messages.html", contacts=contacts, error=error,
                           inbox=[m for m in rows if m["recipient_id"] == user["id"]],
                           sent=[m for m in rows if m["sender_id"] == user["id"]]), 400 if error else 200


def register(app):
    for role in ("student", "teacher"):
        app.add_url_rule(f"/{role}/messages", f"{role}_messages", require(role)(_mailbox),
                         methods=["GET", "POST"])

    @app.route("/message/<int:mid>")
    @require()
    def message_detail(mid):
        uid = current_user()["id"]
        message = db.query(
            "SELECT m.*,s.name AS sender_name,r.name AS recipient_name FROM messages m "
            "JOIN users s ON s.id=m.sender_id JOIN users r ON r.id=m.recipient_id "
            "WHERE m.id=? AND ? IN (m.sender_id,m.recipient_id)", (mid, uid), one=True)
        if not message:
            abort(403)
        if not message["read_at"] and message["recipient_id"] == uid:
            db.execute("UPDATE messages SET read_at=? WHERE id=?", (now(), mid))
        return render_template("message_detail.html", m=message)

    @app.route("/join_class", methods=["GET", "POST"])
    @require("student")
    def join_class():
        uid = current_user()["id"]
        error = None
        if request.method == "POST":
            try:
                cls = invited_class()
                with db.get_db() as conn:
                    result = conn.execute("INSERT OR IGNORE INTO enrollments(student_id,class_id) VALUES(?,?)",
                                          (uid, cls["id"]))
                if not result.rowcount:
                    raise InvalidInput("你已加入该班级，无需重复加入。")
                flash("已加入 " + cls["name"] + "。")
                return redirect(url_for("student_dashboard"))
            except InvalidInput as exc:
                error = str(exc)
        return render_template("join_class.html", classes=_student_classes(uid),
                               error=error), 400 if error else 200

    @app.route("/teacher/classes", methods=["GET", "POST"])
    @require("teacher")
    def teacher_classes_view():
        classes = teacher_classes()
        if request.method == "POST":
            grade = request.form.get("grade_semester")
            name = request.form.get("name", "").strip()
            if grade not in SEMESTERS or not 1 <= len(name) <= 50:
                flash("请选择学期，并填写 1 至 50 个字符的班级名称。", "error")
            elif any(c["grade_semester"] == grade and c["name"] == name for c in classes):
                flash("当前学期已存在同名班级。", "error")
            else:
                code = secrets.token_hex(4).upper()
                while db.query("SELECT 1 FROM classes WHERE invite_code=?", (code,), one=True):
                    code = secrets.token_hex(4).upper()
                db.execute("INSERT INTO classes(teacher_id,grade_semester,name,invite_code) VALUES(?,?,?,?)",
                           (current_user()["id"], grade, name, code))
                flash("班级已创建，分享邀请码即可邀请学生。")
                return redirect(request.path)
        return render_template("teacher/classes.html", classes=classes)

    @app.route("/teacher/classes/<int:cid>")
    @require("teacher")
    def teacher_class_detail(cid):
        cls = _teacher_class(cid)
        students = db.query("SELECT u.id,u.name,u.username,u.email,e.joined_at FROM enrollments e "
                            "JOIN users u ON u.id=e.student_id WHERE e.class_id=? ORDER BY u.name", (cid,))
        return render_template("teacher/class_detail.html", c=cls, students=students)

    @app.route("/teacher/classes/<int:cid>/remove_student", methods=["POST"])
    @require("teacher")
    def teacher_remove_student(cid):
        _teacher_class(cid)
        with db.get_db() as conn:
            result = conn.execute("DELETE FROM enrollments WHERE class_id=? AND student_id=?",
                                  (cid, valid_id(request.form.get("student_id"))))
        if result.rowcount:
            flash("已移出学生。")
        else:
            flash("该学生不在本班。", "error")
        return redirect(url_for("teacher_class_detail", cid=cid))
