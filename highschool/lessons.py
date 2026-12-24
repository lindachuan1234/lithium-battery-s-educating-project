"""知识点、按班级统计、学习建议与视频进度。"""
from pathlib import Path

from flask import abort, jsonify, redirect, render_template, request, url_for

import ai
import db
from common import InvalidInput, current_user, now, require, teacher_classes, valid_id


def _rates(point, student=None, class_id=None):
    """未批改和答错分开表示。班级统计只汇总该班的作业。"""
    if not point:
        return []
    target, value = ("s.student_id", student) if student else ("a.class_id", class_id)
    rows = db.query(
        "SELECT k.name,AVG(r.correct) AS rate FROM knowledge_points k LEFT JOIN ("
        "SELECT q.knowledge_point_id,s.correct FROM questions q JOIN submissions s ON s.question_id=q.id "
        "JOIN assignments a ON a.id=s.assignment_id WHERE " + target + "=? "
        "AND (s.text_answer IS NOT NULL OR s.photo_path IS NOT NULL)) r ON r.knowledge_point_id=k.id "
        "WHERE k.grade_semester=? AND k.chapter=? GROUP BY k.id ORDER BY k.id",
        (value, point["grade_semester"], point["chapter"]))
    return [dict(name=r["name"], rate=round(r["rate"] * 100) if r["rate"] is not None else None)
            for r in rows]


def _teacher_data(aid):
    assignment = db.query(
        "SELECT a.*,c.name AS cname FROM assignments a JOIN classes c ON c.id=a.class_id "
        "WHERE a.id=? AND a.teacher_id=?", (aid, current_user()["id"]), one=True)
    if not assignment:
        abort(404)
    rows = db.query(
        "SELECT q.content,k.id AS kid,k.name,k.chapter,k.grade_semester,COUNT(s.id) AS submitted,"
        "COUNT(s.correct) AS graded,COALESCE(SUM(s.correct),0) AS correct "
        "FROM assignment_questions aq JOIN questions q ON q.id=aq.question_id "
        "LEFT JOIN knowledge_points k ON k.id=q.knowledge_point_id "
        "LEFT JOIN submissions s ON s.question_id=q.id AND s.assignment_id=aq.assignment_id "
        "AND (s.text_answer IS NOT NULL OR s.photo_path IS NOT NULL) "
        "WHERE aq.assignment_id=? GROUP BY aq.id ORDER BY aq.ord,aq.id", (aid,))
    points, questions = {}, []
    for r in rows:
        totals = points.setdefault(r["kid"], dict(name=r["name"] or "未分类", submitted=0, graded=0, correct=0))
        for key in ("submitted", "graded", "correct"):
            totals[key] += r[key]
        questions.append(dict(r))
    for item in questions + list(points.values()):
        item["rate"] = round(100 * item["correct"] / item["graded"]) if item["graded"] else None
    return assignment, list(points.values()), questions


def _student_data(kid):
    points = db.query("SELECT * FROM knowledge_points ORDER BY id")
    toc = {}
    for point in points:
        toc.setdefault(point["grade_semester"], {}).setdefault(point["chapter"], []).append(point)
    selected = next((p for p in points if p["id"] == kid), None) if kid else (points[0] if points else None)
    if kid and not selected:
        abort(404)
    return toc, selected, _rates(selected, student=current_user()["id"])


def register(app):
    @app.route("/student")
    @require("student")
    def student_dashboard():
        toc, point, rates = _student_data(valid_id(request.args.get("kp")))
        return render_template("student/dashboard.html", toc=toc, point=point, rates=rates)

    @app.route("/teacher")
    @require("teacher")
    def teacher_dashboard():
        return redirect(url_for("teacher_stats"))

    @app.route("/teacher/stats")
    @require("teacher")
    def teacher_stats():
        rows = db.query(
            "SELECT a.id,a.title,c.name AS cname,(SELECT kp.chapter FROM assignment_questions aq "
            "JOIN questions q ON q.id=aq.question_id JOIN knowledge_points kp ON kp.id=q.knowledge_point_id "
            "WHERE aq.assignment_id=a.id ORDER BY aq.ord,aq.id LIMIT 1) AS chapter "
            "FROM assignments a JOIN classes c ON a.class_id=c.id WHERE a.teacher_id=? ORDER BY a.id DESC",
            (current_user()["id"],))
        toc = {}
        for row in rows:
            toc.setdefault(row["chapter"] or "未分类", []).append(row)
        aid = valid_id(request.args.get("aid")) if "aid" in request.args else (rows[0]["id"] if rows else None)
        assignment, points, questions, rates = None, [], [], []
        if aid:
            assignment, points, questions = _teacher_data(aid)
            first = next((q for q in questions if q["kid"]), None)
            rates = _rates(first, class_id=assignment["class_id"])
        return render_template("teacher/stats.html", toc=toc, a=assignment, points=points, rates=rates,
                               questions=questions, classes=teacher_classes())

    @app.route("/api/summary/<int:item_id>", methods=["POST"])
    @require()
    def summary(item_id):
        # 只在用户需要时请求 AI，章节切换不再等待外部服务。
        if current_user()["role"] == "student":
            _, point, points = _student_data(item_id)
            context = "学生在「" + point["chapter"] + "」的学习"
        else:
            assignment, points, questions = _teacher_data(item_id)
            low = [q["content"][:60] for q in questions if q["rate"] is not None and q["rate"] <= 50]
            context = "班级在「" + assignment["title"] + "」的作业，易错题：" + "；".join(low[:10])
        lines = [p["name"] + "：" + ("暂无批改" if p["rate"] is None else str(p["rate"]) + "%")
                 for p in points]
        prompt = context + "。各知识点正确率：\n" + "\n".join(lines) + "\n请用200字以内的中文纯文本总结并提出建议，不推断未批改的成绩。"
        return jsonify(summary=ai.deepseek_chat([{"role": "user", "content": prompt}]).replace("**", ""))

    @app.route("/student/videos")
    @require("student")
    def student_videos():
        rows = db.query(
            "SELECT v.*,kp.name AS kp_name,kp.chapter,COALESCE(vv.status,'unwatched') AS status,"
            "COALESCE(vv.progress,0) AS progress FROM videos v LEFT JOIN knowledge_points kp ON kp.id=v.knowledge_point_id "
            "LEFT JOIN video_views vv ON vv.video_id=v.id AND vv.student_id=? ORDER BY v.id", (current_user()["id"],))
        folder = Path(app.config["VIDEO_FOLDER"])
        videos = [dict(r, exists=bool(r["filename"]) and (folder / r["filename"]).is_file()) for r in rows]
        return render_template("student/videos.html", videos=videos)

    @app.route("/student/videos/<int:vid>/progress", methods=["POST"])
    @require("student")
    def video_progress(vid):
        data = request.get_json(silent=True)
        percent = data.get("percent") if isinstance(data, dict) else None
        if type(percent) is not int or not 0 <= percent <= 100:
            raise InvalidInput("进度必须是 0 到 100 的整数。")
        if not db.query("SELECT id FROM videos WHERE id=?", (vid,), one=True):
            abort(404)
        uid = current_user()["id"]
        timestamp = now()
        # 多标签页或请求乱序时，保留最大已同步进度。
        with db.get_db() as conn:
            conn.execute(
                "INSERT INTO video_views(student_id,video_id,status,progress,first_viewed_at,last_viewed_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(student_id,video_id) DO UPDATE SET "
                "progress=MAX(COALESCE(progress,0),excluded.progress),last_viewed_at=excluded.last_viewed_at,"
                "status=CASE WHEN progress>=90 OR excluded.progress>=90 THEN 'watched' ELSE 'unwatched' END",
                (uid, vid, "watched" if percent >= 90 else "unwatched", percent, timestamp, timestamp))
            row = db.query("SELECT progress,status FROM video_views WHERE student_id=? AND video_id=?",
                           (uid, vid), one=True)
        return jsonify(ok=True, progress=row["progress"], watched=row["status"] == "watched")

    @app.route("/teacher/video_stats")
    @require("teacher")
    def teacher_video_stats():
        total = db.query("SELECT COUNT(*) AS n FROM videos", one=True)["n"]
        rows = db.query(
            "SELECT c.name AS cname,c.grade_semester,u.name AS student_name,"
            "COUNT(CASE WHEN vv.status='watched' THEN 1 END) AS watched,COALESCE(SUM(vv.progress),0) AS total_progress "
            "FROM classes c JOIN enrollments e ON e.class_id=c.id JOIN users u ON u.id=e.student_id "
            "LEFT JOIN video_views vv ON vv.student_id=u.id "
            "WHERE c.teacher_id=? GROUP BY c.id,u.id ORDER BY c.name,u.name", (current_user()["id"],))
        return render_template("teacher/video_stats.html", rows=rows, total_videos=total)
