"""作业发布、提交和批改。每次表单提交作为一个事务处理。"""
import math

from flask import abort, flash, redirect, render_template, request, url_for

import ai
import bank
import db
import uploads
from common import (InvalidInput, current_user, is_overdue, now, read_deadline,
                    require, teacher_classes, text_field, valid_id)


def _assignment(aid):
    user = current_user()
    condition = ("a.teacher_id=?" if user["role"] == "teacher" else
                 "EXISTS(SELECT 1 FROM enrollments WHERE class_id=a.class_id AND student_id=?)")
    row = db.query("SELECT a.*,c.name AS cname,c.grade_semester FROM assignments a "
                   "JOIN classes c ON c.id=a.class_id WHERE a.id=? AND " + condition,
                   (aid, user["id"]), one=True)
    if not row:
        abort(403)
    return row


def _student(assignment, sid):
    student = db.query("SELECT u.id,u.name FROM users u JOIN enrollments e ON e.student_id=u.id "
                       "WHERE e.class_id=? AND u.id=?", (assignment["class_id"], sid), one=True)
    if not student:
        abort(404)
    return student


def _questions(aid, sid=None):
    questions = db.query("SELECT q.* FROM questions q JOIN assignment_questions aq ON aq.question_id=q.id "
                         "WHERE aq.assignment_id=? ORDER BY aq.ord,aq.id", (aid,))
    answers = {s["question_id"]: s for s in db.query(
        "SELECT * FROM submissions WHERE assignment_id=? AND student_id=?", (aid, sid))
        if s["text_answer"] or s["photo_path"]} if sid else {}
    return [dict(q, options=bank.options(q["options"]), sub=answers.get(q["id"])) for q in questions]


def _publish():
    uid = current_user()["id"]
    cid = valid_id(request.form.get("class_id"))
    if not db.query("SELECT 1 FROM classes WHERE id=? AND teacher_id=?", (cid, uid), one=True):
        raise InvalidInput("请先选择自己的班级。")
    title = text_field("title", "作业标题", 150, True)
    description = text_field("description", "作业说明", 2000)
    due = read_deadline()
    qids = list(dict.fromkeys(valid_id(i) for i in request.form.getlist("question_ids")))
    if not 1 <= len(qids) <= 500 or None in qids:
        raise InvalidInput("请勾选 1 至 500 道有效题目。")
    with db.get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = db.query(
            "SELECT id,knowledge_point_id FROM questions WHERE id IN (" + ",".join("?" * len(qids)) +
            ") AND (paper_id IS NULL OR paper_id IN (SELECT id FROM papers WHERE teacher_id=?))",
            qids + [uid])
        if len(rows) != len(qids):
            raise InvalidInput("部分题目已不可用，请刷新后重新选择。")
        aid = conn.execute(
            "INSERT INTO assignments(class_id,teacher_id,title,description,due_at) VALUES(?,?,?,?,?)",
            (cid, uid, title, description, due)).lastrowid
        conn.executemany("INSERT INTO assignment_questions(assignment_id,question_id,ord) VALUES(?,?,?)",
                         [(aid, qid, i) for i, qid in enumerate(qids)])
        conn.executemany("INSERT INTO assignment_kps(assignment_id,knowledge_point_id) VALUES(?,?)",
                         {(aid, r["knowledge_point_id"]) for r in rows if r["knowledge_point_id"]})


def _submit(aid, sid, questions):
    answered = 0
    replaced = []
    with uploads.file_batch() as save, db.get_db() as conn:
        for index, q in enumerate(questions, 1):
            qid, old = q["id"], q["sub"]
            text = text_field(f"answer_{qid}", f"第 {index} 题答案", 10000)
            files = request.files.getlist(f"photo_{qid}")
            if any(f.filename for f in files) and q["type"] != "answer":
                raise InvalidInput("仅解答题支持上传照片。")
            photos = save(files)
            if not text and not photos:
                if old and (old["text_answer"] or old["photo_path"]):
                    answered += 1
                continue
            answered += 1
            if old and not photos and text == (old["text_answer"] or ""):
                continue
            correct = None
            if q["type"] == "choice":
                text = text.upper()
                if text not in [opt[0].upper() for opt in q["options"]]:
                    raise InvalidInput(f"第 {index} 题选项无效。")
                if q["correct_option"]:
                    correct = int(text == q["correct_option"].upper())
            if old:
                if photos:
                    replaced.append(old["photo_path"])
                # 只重置有改动题目的批改状态，保留原图对应的 OCR。
                conn.execute(
                    "UPDATE submissions SET text_answer=?,photo_path=?,correct=?,ocr_text=?,ocr_status=?,"
                    "score=NULL,graded_by=NULL,graded_at=NULL,submitted_at=? WHERE id=?",
                    (text or None, photos or old["photo_path"], correct, None if photos else old["ocr_text"],
                     None if photos else old["ocr_status"], now(), old["id"]))
            else:
                conn.execute(
                    "INSERT INTO submissions(assignment_id,student_id,question_id,text_answer,photo_path,correct) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(assignment_id,student_id,question_id) DO UPDATE SET "
                    "text_answer=excluded.text_answer,photo_path=excluded.photo_path,correct=excluded.correct,"
                    "submitted_at=excluded.submitted_at,score=NULL,graded_at=NULL,graded_by=NULL,"
                    "ocr_text=NULL,ocr_status=NULL WHERE text_answer IS NULL AND photo_path IS NULL",
                    (aid, sid, qid, text or None, photos or None, correct))
        if not answered:
            raise InvalidInput("请至少完成一道题，或上传解答照片后再提交。")
    for paths in replaced:
        uploads.remove_files(paths)
    return answered


def _grade(questions):
    updates = []
    for index, q in enumerate(questions, 1):
        sub = q["sub"]
        if not sub or not (sub["text_answer"] or sub["photo_path"]):
            continue
        key = str(q["id"])
        corr = request.form.get("correct_" + key, sub["correct"])
        raw = request.form.get("score_" + key, sub["score"])
        if corr not in (None, "", "1", "0", 1, 0):
            raise InvalidInput(f"第 {index} 题批改状态无效。")
        try:
            score = float(raw) if raw not in (None, "") else None
            if score is not None and (not math.isfinite(score) or score < 0 or score % 0.5):
                raise ValueError
        except (ValueError, OverflowError):
            raise InvalidInput(f"第 {index} 题得分应为非负数，最小单位为 0.5。")
        updates.append((None if corr == "" else corr, score, current_user()["id"], now(), sub["id"]))
    if not updates:
        raise InvalidInput("还没有可批改的作答。")
    with db.get_db() as conn:
        conn.executemany("UPDATE submissions SET correct=?,score=?,graded_by=?,graded_at=? WHERE id=?", updates)


def register(app):
    @app.route("/student/assignments")
    @require("student")
    def student_assignments():
        uid = current_user()["id"]
        rows = db.query(
            "SELECT a.*,c.name AS cname,c.grade_semester,"
            "(SELECT COUNT(*) FROM assignment_questions WHERE assignment_id=a.id) AS total,"
            "(SELECT COUNT(*) FROM submissions WHERE assignment_id=a.id AND student_id=? "
            "AND (text_answer IS NOT NULL OR photo_path IS NOT NULL)) AS submitted "
            "FROM assignments a JOIN classes c ON c.id=a.class_id JOIN enrollments e ON e.class_id=c.id "
            "WHERE e.student_id=? ORDER BY a.id DESC", (uid, uid))
        return render_template("student/assignments.html", assignments=rows)

    @app.route("/student/assignments/<int:aid>")
    @require("student")
    def student_do_assignment(aid):
        return render_template("student/do_assignment.html", a=_assignment(aid),
                               questions=_questions(aid, current_user()["id"]))

    @app.route("/student/assignments/<int:aid>/submit", methods=["POST"])
    @require("student")
    def student_submit_assignment(aid):
        assignment = _assignment(aid)
        if is_overdue(assignment["due_at"]):
            flash("已过截止时间，本次修改未提交。", "error")
        else:
            sid = current_user()["id"]
            questions = _questions(aid, sid)
            try:
                count = _submit(aid, sid, questions)
            except InvalidInput as exc:
                flash(str(exc), "error")
                return render_template("student/do_assignment.html", a=assignment, questions=questions), 400
            flash(f"已提交 {count} / {len(questions)} 题。")
        return redirect(url_for("student_assignment_result", aid=aid))

    @app.route("/student/assignments/<int:aid>/result")
    @require("student")
    def student_assignment_result(aid):
        assignment = _assignment(aid)
        questions = _questions(aid, current_user()["id"])
        scores = [q["sub"]["score"] for q in questions if q["sub"] and q["sub"]["score"] is not None]
        return render_template("student/assignment_result.html", a=assignment, questions=questions,
                               total_score=sum(scores), scored_count=len(scores))

    @app.route("/teacher/homework", methods=["GET", "POST"])
    @require("teacher")
    def teacher_homework():
        if request.method == "POST":
            try:
                _publish()
                flash("作业已发布。")
                return redirect(request.path)
            except InvalidInput as exc:
                flash(str(exc), "error")
        query = request.args.get("q", "").strip()
        rows = db.query(
            "SELECT a.*,c.name AS cname,c.grade_semester,COUNT(aq.id) AS nq "
            "FROM assignments a JOIN classes c ON c.id=a.class_id "
            "LEFT JOIN assignment_questions aq ON aq.assignment_id=a.id "
            "WHERE a.teacher_id=? AND a.title LIKE ? GROUP BY a.id ORDER BY a.id DESC",
            (current_user()["id"], "%" + query + "%"))
        chapters, papers = bank.catalog()
        return render_template("teacher/homework.html", classes=teacher_classes(), assignments=rows,
                               chapters=chapters, papers=papers, q=query)

    @app.route("/teacher/homework/<int:aid>/extend", methods=["POST"])
    @require("teacher")
    def teacher_homework_extend(aid):
        _assignment(aid)
        try:
            db.execute("UPDATE assignments SET due_at=? WHERE id=?", (read_deadline(), aid))
            flash("截止时间已更新。")
        except InvalidInput as exc:
            flash(str(exc), "error")
        return redirect(url_for("teacher_homework", _anchor="published"))

    @app.route("/teacher/grading")
    @require("teacher")
    def teacher_grading():
        rows = db.query(
            "SELECT a.*,c.name AS cname,c.grade_semester,"
            "(SELECT COUNT(*) FROM assignment_questions WHERE assignment_id=a.id) AS nq,"
            "COUNT(s.id) AS n_sub, COUNT(s.correct) AS n_graded "
            "FROM assignments a JOIN classes c ON c.id=a.class_id "
            "LEFT JOIN submissions s ON s.assignment_id=a.id AND (s.text_answer IS NOT NULL OR s.photo_path IS NOT NULL) "
            "WHERE a.teacher_id=? GROUP BY a.id ORDER BY a.id DESC", (current_user()["id"],))
        return render_template("teacher/grading.html", rows=rows)

    @app.route("/teacher/homework/<int:aid>")
    @require("teacher")
    def teacher_homework_detail(aid):
        assignment = _assignment(aid)
        students = db.query(
            "SELECT u.id,u.name,COUNT(s.id) AS done,COUNT(s.correct) AS graded "
            "FROM enrollments e JOIN users u ON u.id=e.student_id "
            "LEFT JOIN submissions s ON s.student_id=u.id AND s.assignment_id=? "
            "AND (s.text_answer IS NOT NULL OR s.photo_path IS NOT NULL) "
            "WHERE e.class_id=? GROUP BY u.id ORDER BY u.name", (aid, assignment["class_id"]))
        return render_template("teacher/homework_detail.html", a=assignment, qs=_questions(aid), students=students)

    @app.route("/teacher/homework/<int:aid>/grade/<int:sid>", methods=["GET", "POST"])
    @require("teacher")
    def teacher_grade(aid, sid):
        assignment = _assignment(aid)
        student = _student(assignment, sid)
        questions = _questions(aid, sid)
        if request.method == "POST":
            try:
                _grade(questions)
                flash("批改已保存。")
                return redirect(request.path)
            except InvalidInput as exc:
                flash(str(exc), "error")
        return render_template("teacher/grade.html", a=assignment, student=student, questions=questions)

    @app.route("/teacher/homework/<int:aid>/grade/<int:sid>/ocr", methods=["POST"])
    @require("teacher")
    def teacher_trigger_ocr(aid, sid):
        _student(_assignment(aid), sid)
        rows = db.query("SELECT id,photo_path FROM submissions WHERE assignment_id=? AND student_id=? "
                        "AND photo_path IS NOT NULL", (aid, sid))
        if not rows:
            flash("没有需要识别的作答照片。", "error")
        elif not ai.ocr_key():
            flash("图片识别尚未启用，请配置 PADDLEOCR_API_KEY。", "error")
        else:
            for row in rows:
                db.execute("UPDATE submissions SET ocr_status='analyzing' WHERE id=?", (row["id"],))
                uploads.enqueue(uploads.recognize_submission, row["id"], row["photo_path"])
            flash("已开始识别作答照片。")
        return redirect(url_for("teacher_grade", aid=aid, sid=sid))
