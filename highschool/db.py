# -*- coding: utf-8 -*-
"""数据库连接与建表（SQLite）。"""
import os
import sqlite3

import flask

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('teacher','student')),
    name          TEXT NOT NULL,
    email         TEXT,
    created_at    TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS classes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id     INTEGER NOT NULL REFERENCES users(id),
    grade_semester TEXT NOT NULL,
    name           TEXT NOT NULL,
    invite_code    TEXT UNIQUE NOT NULL,
    created_at     TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS enrollments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES users(id),
    class_id   INTEGER NOT NULL REFERENCES classes(id),
    joined_at  TEXT DEFAULT (datetime('now','localtime')),
    UNIQUE (student_id, class_id)
);

CREATE TABLE IF NOT EXISTS knowledge_points (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    grade_semester TEXT NOT NULL,
    chapter        TEXT NOT NULL,
    name           TEXT NOT NULL,
    description    TEXT,
    definition     TEXT,
    key_points     TEXT,
    example        TEXT,
    example_answer TEXT
);

CREATE TABLE IF NOT EXISTS videos (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    grade_semester     TEXT NOT NULL,
    knowledge_point_id INTEGER REFERENCES knowledge_points(id),
    title              TEXT NOT NULL,
    filename           TEXT,
    url                TEXT,
    description        TEXT,
    created_at         TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS video_views (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id      INTEGER NOT NULL REFERENCES users(id),
    video_id        INTEGER NOT NULL REFERENCES videos(id),
    status          TEXT NOT NULL DEFAULT 'unwatched',
    progress        INTEGER DEFAULT 0,
    first_viewed_at TEXT,
    last_viewed_at  TEXT,
    UNIQUE (student_id, video_id)
);

CREATE TABLE IF NOT EXISTS questions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    grade_semester    TEXT NOT NULL,
    knowledge_point_id INTEGER REFERENCES knowledge_points(id),
    type              TEXT NOT NULL,   -- choice / fill / answer
    content           TEXT NOT NULL,
    options           TEXT,            -- JSON 数组（选择题）
    correct_option    TEXT,            -- 选择题正确答案字母
    standard_answer   TEXT,
    explanation       TEXT,
    difficulty        TEXT DEFAULT '中',
    paper_id          INTEGER
);

CREATE TABLE IF NOT EXISTS pending_questions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id        INTEGER NOT NULL,
    grade_semester    TEXT DEFAULT '高一上',
    photo_path        TEXT,
    kp_name           TEXT,
    knowledge_point_id INTEGER,
    type              TEXT,
    content           TEXT,
    options           TEXT,
    correct_option    TEXT,
    standard_answer   TEXT,
    explanation       TEXT,
    ocr_text          TEXT,
    status            TEXT DEFAULT 'analyzing',
    error             TEXT,
    created_at        TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS papers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id        INTEGER NOT NULL,
    title             TEXT,
    file_path         TEXT,
    status            TEXT DEFAULT 'analyzing',
    error             TEXT,
    created_at        TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS assignments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    class_id    INTEGER NOT NULL REFERENCES classes(id),
    teacher_id  INTEGER NOT NULL REFERENCES users(id),
    title       TEXT NOT NULL,
    description TEXT,
    due_at      TEXT,
    created_at  TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS assignment_questions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id),
    question_id   INTEGER NOT NULL REFERENCES questions(id),
    ord           INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS assignment_kps (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id     INTEGER NOT NULL REFERENCES assignments(id),
    knowledge_point_id INTEGER NOT NULL REFERENCES knowledge_points(id)
);

CREATE TABLE IF NOT EXISTS submissions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id),
    student_id    INTEGER NOT NULL REFERENCES users(id),
    question_id   INTEGER NOT NULL REFERENCES questions(id),
    text_answer   TEXT,
    photo_path    TEXT,
    ocr_text      TEXT,
    correct       INTEGER,          -- 0/1/NULL（NULL=未批改）
    score         REAL,
    graded_by     INTEGER REFERENCES users(id),
    graded_at     TEXT,
    submitted_at  TEXT DEFAULT (datetime('now','localtime')),
    UNIQUE (assignment_id, student_id, question_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id    INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    subject      TEXT,
    body         TEXT NOT NULL,
    read_at      TEXT,
    created_at   TEXT DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    role       TEXT NOT NULL,       -- user / assistant
    content    TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
"""


def get_db_path():
    return flask.current_app.config["DATABASE"]


def get_db():
    if "db" not in flask.g:
        flask.g.db = sqlite3.connect(get_db_path(), timeout=10)
        flask.g.db.row_factory = sqlite3.Row
        flask.g.db.execute("PRAGMA foreign_keys = ON")
    return flask.g.db


def close_db(_e=None):
    db = flask.g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(get_db_path())
    db.executescript(SCHEMA)
    db.commit()
    db.close()


def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    lastrowid = cur.lastrowid
    cur.close()
    return lastrowid


def init_app(app):
    app.teardown_appcontext(close_db)
    os.makedirs(os.path.dirname(os.path.abspath(app.config["DATABASE"])), exist_ok=True)
    with app.app_context():
        init_db()
        # 逐列升级旧数据库，包括以前只完成了部分升级的数据库。
        columns = {
            "video_views": {"progress": "INTEGER DEFAULT 0"},
            "videos": {"filename": "TEXT"},
            "submissions": {"ocr_text": "TEXT", "ocr_status": "TEXT"},
            "knowledge_points": dict.fromkeys(
                ("definition", "key_points", "example", "example_answer"), "TEXT"),
            "questions": {"paper_id": "INTEGER"},
        }
        for table, fields in columns.items():
            existing = {row["name"] for row in query(f"PRAGMA table_info({table})")}
            for field, kind in fields.items():
                if field not in existing:
                    execute(f"ALTER TABLE {table} ADD COLUMN {field} {kind}")
