"""题库、拍照录入及套卷导入。手工题和 AI 题共用入库规则。"""
import json
import re
from string import ascii_uppercase

from flask import abort, current_app, flash, redirect, render_template, request, url_for

import ai
import db
import uploads
from common import TYPES, InvalidInput, current_user, require, text_field, valid_id


def options(value):
    try:
        values = json.loads(value) if value else []
    except (ValueError, TypeError):
        return []
    return [o for o in values if isinstance(o, str) and o.strip()] if isinstance(values, list) else []


def _insert(conn, fields, kp, paper_id=None):
    kind = fields.get("type")
    body = fields.get("content", "").strip()
    if kind not in TYPES or not 1 <= len(body) <= 10000:
        raise InvalidInput("请选择题型，填写 1 至 10000 个字符的题干。")
    choices, correct = None, None
    if kind == "choice":
        lines = [line.strip() for line in fields["options"] if line.strip()]
        correct = fields.get("correct_option", "").strip().upper()
        if not 2 <= len(lines) <= 26 or len(correct) != 1 or correct not in ascii_uppercase[:len(lines)]:
            raise InvalidInput("选择题需有 2 至 26 个选项，正确答案应为对应的单个字母。")
        labeled = []
        for letter, line in zip(ascii_uppercase, lines):
            value = re.sub(r"^" + letter + r"[.、．:：)]\s*", "", line, flags=re.I)
            if not value:
                raise InvalidInput("选项内容不能为空。")
            labeled.append(f"{letter}. {value}")
        choices = json.dumps(labeled, ensure_ascii=False)
    conn.execute(
        "INSERT INTO questions(grade_semester,knowledge_point_id,type,content,options,"
        "correct_option,standard_answer,explanation,paper_id) VALUES(?,?,?,?,?,?,?,?,?)",
        (kp["grade_semester"] if kp else "高一上", kp["id"] if kp else None, kind, body, choices,
         correct, fields.get("standard_answer") or None, fields.get("explanation") or None, paper_id))


def _save_form(pid=None):
    kp = db.query("SELECT * FROM knowledge_points WHERE id=?",
                  (valid_id(request.form.get("knowledge_point_id")),), one=True)
    if not kp:
        raise InvalidInput("请选择有效的知识点。")
    fields = request.form.to_dict()
    fields["options"] = text_field("options_text", "选项", 10000).splitlines()
    fields["standard_answer"] = text_field("standard_answer", "参考答案", 10000)
    fields["explanation"] = text_field("explanation", "解析", 10000)
    with db.get_db() as conn:
        if pid:
            pending = db.query("SELECT * FROM pending_questions WHERE teacher_id=? AND id=?",
                               (current_user()["id"], pid), one=True)
            if not pending:
                abort(404)
            removed = conn.execute("DELETE FROM pending_questions WHERE id=? AND status='pending'", (pid,))
            if not removed.rowcount:
                raise InvalidInput("请等待识别完成后再确认。")
        _insert(conn, fields, kp)
    if pid:
        uploads.remove_files(pending["photo_path"])
    flash("题目已加入题库。")
    return redirect(url_for("teacher_questions"))


def _match(name):
    if not name:
        return None
    return db.query("SELECT * FROM knowledge_points WHERE name=? OR instr(name,?) OR instr(?,name) "
                    "ORDER BY (name=?) DESC,length(name) DESC LIMIT 1", (name, name, name, name), one=True)


def _analyze(pid, paths, paper):
    table = "papers" if paper else "pending_questions"
    try:
        text = uploads.extract(paths)
        result = ai.analyze_paper(text) if paper else ai.analyze_question(text)
        if not result:
            raise InvalidInput("未能提取题目，请检查原文件或改用手动录入。")
        with db.get_db() as conn:
            if paper:
                # 在同一事务中认领记录、写入全部题目。删除和解析并发时避免孤立题目。
                updated = conn.execute("UPDATE papers SET status='ready',error=NULL "
                                       "WHERE id=? AND status='analyzing'", (pid,))
                if updated.rowcount:
                    for item in result:
                        _insert(conn, item, _match(item["knowledge_point"]), pid)
            else:
                kp = _match(result["knowledge_point"])
                conn.execute(
                    "UPDATE pending_questions SET kp_name=?,knowledge_point_id=?,type=?,content=?,"
                    "options=?,correct_option=?,standard_answer=?,explanation=?,ocr_text=?,status='pending' "
                    "WHERE id=?", (result["knowledge_point"], kp["id"] if kp else None, result["type"],
                                   result["content"] or text, json.dumps(result["options"]),
                                   result["correct_option"], result["standard_answer"], result["explanation"],
                                   text, pid))
    except Exception as exc:
        message = "文件解析失败，请检查文件后重试。"
        if isinstance(exc, (InvalidInput, ai.AIError)):
            message = str(exc)
        else:
            current_app.logger.exception("导入失败")
        db.execute(f"UPDATE {table} SET status='error',error=? WHERE id=?", (message, pid))


def _upload(paper):
    files = request.files.getlist("file" if paper else "photos")
    uid = current_user()["id"]
    if not files or not any(f.filename for f in files):
        raise InvalidInput("请先选择要上传的文件。")
    with uploads.file_batch() as save:
        paths = save(files[:1] if paper else files, paper)
        if paper:
            title = text_field("title", "套卷标题", 150) or files[0].filename
            pid = db.execute("INSERT INTO papers(teacher_id,title,file_path) VALUES(?,?,?)",
                             (uid, title, paths))
        else:
            pid = db.execute("INSERT INTO pending_questions(teacher_id,photo_path) VALUES(?,?)",
                             (uid, paths))
    uploads.enqueue(_analyze, pid, paths, paper)
    flash("文件已上传，正在后台解析。")
    return redirect(url_for("teacher_homework" if paper else "teacher_questions"))


def catalog():
    """共享题库与当前老师的套卷分开列出，同一题只显示一次。"""
    uid = current_user()["id"]
    papers = {p["id"]: dict(p, questions=[]) for p in db.query(
        "SELECT * FROM papers WHERE teacher_id=? ORDER BY id DESC", (uid,))}
    rows = db.query(
        "SELECT q.*,k.name AS kp_name,k.chapter FROM questions q "
        "LEFT JOIN knowledge_points k ON k.id=q.knowledge_point_id "
        "WHERE q.paper_id IS NULL OR q.paper_id IN (SELECT id FROM papers WHERE teacher_id=?) "
        "ORDER BY k.id,q.id", (uid,))
    chapters = {}
    for row in rows:
        item = dict(row, options=options(row["options"]))
        if row["paper_id"] is None:
            chapter = row["grade_semester"] + " · " + (row["chapter"] or "未分类")
            chapters.setdefault(chapter, []).append(item)
        elif row["paper_id"] in papers:
            papers[row["paper_id"]]["questions"].append(item)
    return chapters, list(papers.values())


def register(app):
    @app.route("/teacher/questions", methods=["GET", "POST"])
    @require("teacher")
    def teacher_questions():
        if request.method == "POST":
            try:
                return _save_form()
            except InvalidInput as exc:
                flash(str(exc), "error")
        kps = db.query("SELECT * FROM knowledge_points ORDER BY id")
        rows = db.query("SELECT * FROM pending_questions WHERE teacher_id=? ORDER BY id DESC",
                        (current_user()["id"],))
        pending = [dict(p, options_text="\n".join(options(p["options"]))) for p in rows]
        chapters, _ = catalog()
        return render_template("teacher/questions.html", kps=kps, pending=pending, chapters=chapters)

    @app.route("/teacher/questions/photo", methods=["POST"])
    @require("teacher")
    def teacher_question_photo():
        return _upload(False)

    @app.route("/teacher/questions/pending/<int:pid>/confirm", methods=["POST"])
    @require("teacher")
    def teacher_question_confirm(pid):
        return _save_form(pid)

    @app.route("/teacher/questions/pending/<int:pid>/delete", methods=["POST"])
    @require("teacher")
    def teacher_question_pending_delete(pid):
        pending = db.query("SELECT * FROM pending_questions WHERE id=? AND teacher_id=?",
                           (pid, current_user()["id"]), one=True)
        if not pending:
            abort(404)
        db.execute("DELETE FROM pending_questions WHERE id=?", (pid,))
        uploads.remove_files(pending["photo_path"])
        flash("已移除该记录。")
        return redirect(url_for("teacher_questions"))

    @app.route("/teacher/papers/upload", methods=["POST"])
    @require("teacher")
    def teacher_paper_upload():
        return _upload(True)

    @app.route("/teacher/papers/delete/<int:pid>", methods=["POST"])
    @require("teacher")
    def teacher_paper_delete(pid):
        paper = db.query("SELECT * FROM papers WHERE id=? AND teacher_id=?",
                         (pid, current_user()["id"]), one=True)
        if not paper:
            abort(404)
        with db.get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if db.query("SELECT 1 FROM questions q JOIN assignment_questions aq ON aq.question_id=q.id "
                        "WHERE q.paper_id=? LIMIT 1", (pid,), one=True):
                flash("该套卷的题目已用于作业，无法删除。", "error")
            else:
                conn.execute("DELETE FROM questions WHERE paper_id=?", (pid,))
                conn.execute("DELETE FROM papers WHERE id=?", (pid,))
                flash("套卷已删除。")
        if not db.query("SELECT id FROM papers WHERE id=?", (pid,), one=True):
            uploads.remove_files(paper["file_path"])
        return redirect(url_for("teacher_homework"))
