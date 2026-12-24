# -*- coding: utf-8 -*-
"""初始化种子数据：六个学期知识点、题目、本地视频与知识点详细内容。"""
import json
import sqlite3
import sys

from db import SCHEMA

import seed_data.sem_gaoyishang as _sem_gys
import seed_data.sem_gaoyixia as _sem_gyx
import seed_data.sem_gaoershang as _sem_ges
import seed_data.sem_gaoerxia as _sem_gex
import seed_data.sem_gaosanshang as _sem_gss
import seed_data.sem_gaosanxia as _sem_gsx

# 兼容旧引用：高一上数据已移至 seed_data/sem_gaoyishang.py
GRADE = _sem_gys.GRADE
CHAPTERS = _sem_gys.CHAPTERS
QUESTIONS = _sem_gys.QUESTIONS
VIDEOS = _sem_gys.VIDEOS
KNOWLEDGE_CONTENT = _sem_gys.KNOWLEDGE_CONTENT

# ---------------------------------------------------------------------------
# 六个学期的章节与详细内容：均来自 seed_data/ 包中的 sem_*.py
# （高一上=必修第一册、高一下=必修第二册、高二上=选择性必修一、
# 高二下=选择性必修二、高三上=选择性必修第三册、高三下=高考总复习专题）。
# ---------------------------------------------------------------------------
SEMESTER_CHAPTERS = {
    _sem_gys.GRADE: _sem_gys.CHAPTERS,
    _sem_gyx.GRADE: _sem_gyx.CHAPTERS,
    _sem_ges.GRADE: _sem_ges.CHAPTERS,
    _sem_gex.GRADE: _sem_gex.CHAPTERS,
    _sem_gss.GRADE: _sem_gss.CHAPTERS,
    _sem_gsx.GRADE: _sem_gsx.CHAPTERS,
}

SEMESTER_CONTENT = {
    _sem_gys.GRADE: {name: (d, k, e, a) for name, d, k, e, a in _sem_gys.KNOWLEDGE_CONTENT},
    _sem_gyx.GRADE: _sem_gyx.KNOWLEDGE_CONTENT,
    _sem_ges.GRADE: _sem_ges.KNOWLEDGE_CONTENT,
    _sem_gex.GRADE: _sem_gex.KNOWLEDGE_CONTENT,
    _sem_gss.GRADE: _sem_gss.KNOWLEDGE_CONTENT,
    _sem_gsx.GRADE: _sem_gsx.KNOWLEDGE_CONTENT,
}


def seed(db_path):
    db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row

    # 知识点（六个学期）
    kp_id = {}
    for grade, chapters in SEMESTER_CHAPTERS.items():
        content = SEMESTER_CONTENT[grade]
        for chapter, points in chapters:
            for name, desc in points:
                d, k, e, a = content.get(name, ("", "", "", ""))
                cur = db.execute(
                    "INSERT INTO knowledge_points(grade_semester, chapter, name, description, definition, key_points, example, example_answer) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (grade, chapter, name, desc, d, k, e, a),
                )
                kp_id[(grade, name)] = cur.lastrowid

    seed_questions(db)

    # 本地视频（高一上）
    for kp, title, fname, desc in VIDEOS:
        db.execute(
            "INSERT INTO videos(grade_semester, knowledge_point_id, title, filename, url, description) VALUES(?,?,?,?,?,?)",
            (GRADE, kp_id.get((GRADE, kp)), title, fname, '', desc),
        )

    db.commit()
    db.close()
    print("种子数据写入完成：", db_path)


def seed_questions(conn):
    """修复旧版首次启动只写入知识点、没有题目的数据库。"""
    if conn.execute("SELECT 1 FROM questions LIMIT 1").fetchone():
        return
    points = dict(conn.execute("SELECT name,id FROM knowledge_points WHERE grade_semester=?", (GRADE,)))
    with conn:
        conn.executemany(
            "INSERT INTO questions(grade_semester, knowledge_point_id, type, content, options, correct_option, "
            "standard_answer, explanation, difficulty) VALUES(?,?,?,?,?,?,?,?,?)",
            [(GRADE, points.get(kp), kind, content, json.dumps(opts, ensure_ascii=False) if opts else None,
              correct, answer, explanation, difficulty)
             for kind, kp, content, opts, correct, answer, explanation, difficulty in QUESTIONS])


def sync_videos():
    """把已有数据库里的视频同步为本地文件名（按知识点匹配，保留视频 ID，避免破坏观看记录）。"""
    from db import query, execute
    for kp, title, fname, desc in VIDEOS:
        kp_row = query("SELECT id FROM knowledge_points WHERE name=?", (kp,), one=True)
        if not kp_row:
            continue
        vid = query(
            "SELECT id, title, filename, description FROM videos WHERE knowledge_point_id=?",
            (kp_row["id"],), one=True)
        if vid:
            # 内容一致时不写库，避免每次启动都写数据库（也避免只读库启动崩溃）
            if (vid["title"] == title and vid["filename"] == fname
                    and vid["description"] == desc):
                continue
            execute("UPDATE videos SET title=?, filename=?, description=? WHERE id=?",
                    (title, fname, desc, vid["id"]))
        else:
            execute("INSERT INTO videos(grade_semester, knowledge_point_id, title, filename, url, description) VALUES(?,?,?,?,?,?)",
                    (GRADE, kp_row["id"], title, fname, '', desc))


def sync_knowledge_points():
    """把六个学期的章节/知识点增量写入已有数据库（新增学期、缺失知识点、内容更新）。"""
    from db import query, execute
    for grade, chapters in SEMESTER_CHAPTERS.items():
        content = SEMESTER_CONTENT[grade]
        for chapter, points in chapters:
            for name, desc in points:
                d, k, e, a = content.get(name, ("", "", "", ""))
                row = query(
                    "SELECT id, chapter, description, definition, key_points, example, example_answer "
                    "FROM knowledge_points WHERE grade_semester=? AND name=?",
                    (grade, name), one=True)
                if row:
                    # 内容一致时不写库，避免每次启动都写数据库（也避免只读库启动崩溃）
                    if (row["chapter"] == chapter and row["description"] == desc
                            and row["definition"] == d and row["key_points"] == k
                            and row["example"] == e and row["example_answer"] == a):
                        continue
                    execute(
                        "UPDATE knowledge_points SET chapter=?, description=?, definition=?, key_points=?, example=?, example_answer=? WHERE id=?",
                        (chapter, desc, d, k, e, a, row["id"]))
                else:
                    execute(
                        "INSERT INTO knowledge_points(grade_semester, chapter, name, description, definition, key_points, example, example_answer) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (grade, chapter, name, desc, d, k, e, a))


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "data/app.db"
    seed(path)