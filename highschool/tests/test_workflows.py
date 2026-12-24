"""使用独立 SQLite 文件和临时上传目录，绝不触碰现有学生记录。"""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from docx import Document

import ai
import bank
import db
import lessons
import seed
import uploads
from app import create_app


class PlatformTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = dict(TESTING=True, DATABASE=str(self.root / "test.db"),
                           UPLOAD_FOLDER=str(self.root / "uploads"), VIDEO_FOLDER=str(self.root / "videos"))
        self.app = create_app(self.config)
        self.teacher = self.register("teacher", "teacher")
        self.post(self.teacher, "/teacher/classes", name="一班", grade_semester="高一上")
        self.code = self.row("SELECT invite_code FROM classes")[0]
        self.student = self.register("student", "student", self.code.lower())

    def row(self, sql, *args):
        with self.app.app_context():
            return db.query(sql, args, one=True)

    def post(self, client, url, **data):
        with client.session_transaction() as session:
            token = session["_csrf_token"]
        return client.post(url, data=dict(data, _csrf_token=token), follow_redirects=True)

    def api(self, url, body):
        with self.student.session_transaction() as session:
            token = session["_csrf_token"]
        return self.student.post(url, json=body, headers={"X-CSRF-Token": token})

    def register(self, role, login, code=""):
        client = self.app.test_client()
        client.get("/register")
        response = self.post(client, "/register", username=login, name=login, role=role,
                             password="class-demo", invite_code=code)
        self.assertEqual(response.status_code, 200)
        return client

    def publish(self, ids, cid="1", **extra):
        return self.post(self.teacher, "/teacher/homework", title="练习", class_id=cid,
                         question_ids=ids, **extra)

    def test_first_start_and_restart(self):
        self.assertEqual(self.row("SELECT count(*) FROM questions")[0], len(seed.QUESTIONS))
        self.assertEqual(self.row("SELECT count(DISTINCT grade_semester) FROM knowledge_points")[0], 6)
        create_app(self.config)
        self.assertEqual(self.row("SELECT count(*) FROM questions")[0], len(seed.QUESTIONS))
        self.assertEqual(self.row("SELECT count(*) FROM enrollments")[0], 1)
        self.assertEqual(self.post(self.student, "/join_class", invite_code=self.code).status_code, 400)
        self.assertEqual(self.student.get("/teacher/homework").status_code, 403)
        self.student.get("/logout", follow_redirects=True)
        page = self.post(self.student, "/login", username="student", password="class-demo")
        self.assertEqual(page.request.path, "/student")

    def test_publish_grade_and_resubmit(self):
        self.publish(["1", "999999"])
        self.publish(["1"], due_at="2020-01-01T12:00")
        self.publish(["1"], due_at="not-a-date")
        self.assertEqual(self.row("SELECT count(*) FROM assignments")[0], 0)
        self.publish(["1", "1", "3"])
        self.assertEqual(self.row("SELECT count(*) FROM assignment_questions")[0], 2)
        submit = "/student/assignments/1/submit"
        grade = "/teacher/homework/1/grade/2"
        self.assertEqual(self.post(self.student, submit, answer_3=" ").status_code, 400)
        self.assertEqual(self.post(self.student, submit, answer_1="Q").status_code, 400)
        self.post(self.student, submit, answer_1="A")
        self.assertEqual(self.row("SELECT count(*) FROM submissions")[0], 1)
        self.assertEqual(self.row("SELECT correct FROM submissions")[0], 1)
        self.post(self.student, submit, answer_3="草稿")
        self.post(self.teacher, grade, score_1="4", score_3="NaN")
        self.assertEqual(self.row("SELECT count(score) FROM submissions")[0], 0)
        self.post(self.teacher, grade, correct_1="1", score_1="4", correct_3="0", score_3="1.5")
        self.post(self.student, submit, answer_1="A", answer_3="新答案")
        self.assertEqual(self.row("SELECT score FROM submissions WHERE question_id=1")[0], 4)
        self.assertIsNone(self.row("SELECT score FROM submissions WHERE question_id=3")[0])
        self.assertEqual(self.teacher.get("/teacher/stats?aid=1").status_code, 200)
        self.assertEqual(self.teacher.get("/teacher/homework/1").status_code, 200)
        with self.app.app_context():
            db.execute("UPDATE assignments SET due_at='2001-01-01T12:00'")
        self.post(self.student, submit, answer_1="B")
        self.assertEqual(self.row("SELECT text_answer FROM submissions WHERE question_id=1")[0], "A")

    def test_classmates_are_grouped_by_current_enrollment(self):
        def roster():
            return self.student.get("/join_class").get_data(as_text=True)

        self.assertIn("班里暂时还没有其他同学", roster())
        self.register("student", "一班同学", self.code)
        self.post(self.teacher, "/teacher/classes", name="二班", grade_semester="高一上")
        code = self.row("SELECT invite_code FROM classes WHERE id=2")[0]
        self.register("student", "二班同学", code)
        self.assertNotIn("二班同学", roster())
        self.post(self.student, "/join_class", invite_code=code)
        page = roster()
        self.assertEqual(page.count("同学名单 · 1 人"), 2)
        self.assertEqual(page.count("一班同学"), 1)
        self.assertEqual(page.count("二班同学"), 1)
        self.post(self.teacher, "/teacher/classes/1/remove_student", student_id=2)
        self.assertNotIn("一班同学", roster())

    def test_class_statistics_do_not_mix(self):
        self.post(self.teacher, "/teacher/classes", name="二班", grade_semester="高一上")
        other = self.register("student", "other", self.row("SELECT invite_code FROM classes WHERE id=2")[0])
        self.publish(["1"])
        self.publish(["1"], "2")
        self.post(self.student, "/student/assignments/1/submit", answer_1="A")
        self.post(other, "/student/assignments/2/submit", answer_1="B")
        with self.app.app_context():
            point = db.query("SELECT * FROM knowledge_points WHERE id=1", one=True)
            self.assertEqual(lessons._rates(point, class_id=1)[0]["rate"], 100)
            self.assertEqual(lessons._rates(point, class_id=2)[0]["rate"], 0)
        self.assertEqual(self.teacher.get("/teacher/homework/1/grade/3").status_code, 404)

    def test_chat_and_video_api(self):
        url = "/student/videos/1/progress"
        for invalid in ([], {}, {"percent": True}, {"percent": -1}, {"percent": 101}):
            self.assertEqual(self.api(url, invalid).status_code, 400)
        self.assertEqual(self.api("/student/videos/999/progress", {"percent": 15}).status_code, 404)
        self.assertTrue(self.api(url, {"percent": 90}).json["watched"])
        self.assertEqual(self.api(url, {"percent": 10}).json["progress"], 90)
        self.assertEqual(self.api("/api/chat", {"message": []}).status_code, 400)
        with patch.object(ai, "deepseek_chat", side_effect=ai.AIError("服务不可用")):
            self.assertEqual(self.api("/api/chat", {"message": "问题"}).status_code, 503)
        self.assertEqual(self.student.get("/api/chat/history").json["history"], [])
        with patch.object(ai, "deepseek_chat", return_value="学习建议"):
            self.assertEqual(self.api("/api/chat", {"message": "问题"}).json["reply"], "学习建议")
            self.assertEqual(self.api("/api/summary/1", {}).json["summary"], "学习建议")
        self.assertEqual(len(self.student.get("/api/chat/history").json["history"]), 2)

    def test_messages(self):
        self.post(self.student, "/student/messages", recipient_id=1, body="请问老师")
        self.assertEqual(self.teacher.get("/message/1").status_code, 200)
        self.assertIsNotNone(self.row("SELECT read_at FROM messages")[0])
        self.post(self.teacher, "/teacher/messages", recipient_id=2, body="回复")
        self.post(self.teacher, "/teacher/messages", recipient_id=1, body="无效")
        self.assertEqual(self.row("SELECT count(*) FROM messages")[0], 2)

    def test_question_import_and_attachments(self):
        self.post(self.teacher, "/teacher/questions", type="choice", knowledge_point_id=1, content="测试",
                  options_text="是\n否", correct_option="b")
        self.assertEqual(self.row("SELECT correct_option FROM questions WHERE content='测试'")[0], "B")
        self.post(self.teacher, "/teacher/questions/photo", photos=(io.BytesIO(b"bad"), "empty.jpg"))
        self.assertEqual(self.row("SELECT count(*) FROM pending_questions")[0], 0)
        image = b"\x89PNG\r\n\x1a\n" + bytes(20)
        with patch.object(uploads, "enqueue"):
            self.post(self.teacher, "/teacher/questions/photo", photos=(io.BytesIO(image), "question.png"))
        path = self.row("SELECT photo_path FROM pending_questions")[0]
        media = "/media/" + uploads.filenames(path)[0]
        with self.teacher.get(media) as response:
            self.assertEqual(response.data, image)
        self.assertEqual(self.student.get(media).status_code, 404)
        with self.app.app_context(), patch.object(uploads, "extract", return_value="测试"), \
                patch.object(ai, "deepseek_chat", return_value='{"type":"fill","content":"1+1","standard_answer":2}'):
            bank._analyze(1, path, False)
        self.assertEqual(self.teacher.get("/teacher/questions").status_code, 200)
        self.post(self.teacher, "/teacher/questions/pending/1/confirm", type="choice", knowledge_point_id=1, content="1+1")
        self.assertEqual(self.row("SELECT status FROM pending_questions")[0], "pending")
        self.post(self.teacher, "/teacher/questions/pending/1/confirm", type="fill", knowledge_point_id=1,
                  content="1+1", standard_answer="2")
        self.assertEqual(self.row("SELECT standard_answer FROM questions WHERE content='1+1'")[0], "2")

    def test_document_import_and_rollback(self):
        folder = self.root / "uploads"
        word = Document()
        word.add_paragraph("Example")
        word.save(str(folder / "sample.docx"))
        with fitz.open() as pdf:
            pdf.new_page().insert_text((32, 32), "Example")
            pdf.save(str(folder / "sample.pdf"))
        with self.app.app_context():
            self.assertEqual(uploads.extract("uploads/sample.docx"), "Example")
            self.assertEqual(uploads.extract("uploads/sample.pdf"), "Example")
            db.execute("INSERT INTO papers(teacher_id,title) VALUES(1,'试卷')")
            with patch.object(ai, "deepseek_chat", return_value='[{"type":"fill","content":"x"},{}]'):
                bank._analyze(1, "uploads/sample.docx", True)
            self.assertEqual(db.query("SELECT status FROM papers", one=True)[0], "error")
            self.assertEqual(db.query("SELECT count(*) FROM questions WHERE paper_id=1", one=True)[0], 0)
            db.execute("INSERT INTO papers(teacher_id,title) VALUES(1,'套卷')")
            with patch.object(ai, "deepseek_chat", return_value='[{"type":"fill","content":"y"}]'):
                bank._analyze(2, "uploads/sample.pdf", True)
            question = db.query("SELECT id FROM questions WHERE paper_id=2", one=True)
        self.publish([str(question["id"])])
        self.post(self.teacher, "/teacher/papers/delete/2")
        self.assertEqual(self.row("SELECT status FROM papers WHERE id=2")[0], "ready")


if __name__ == "__main__":
    unittest.main()
