"""文件校验、批量保存与后台 OCR；任务始终使用发起请求的应用配置。"""
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from flask import current_app

import ai
import db
from common import InvalidInput

IMAGES = {"png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff",
          "gif": b"GIF8", "webp": b"RIFF"}
POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="study")


def filenames(value):
    return [Path(p.strip()).name for p in (value or "").split(",") if p.strip()]


def _extension(file, paper):
    ext = Path(file.filename).suffix[1:].lower()
    header = file.read(16)
    file.seek(0)
    if ext in IMAGES and header.startswith(IMAGES[ext]) and len(header) == 16:
        if ext != "webp" or header[8:12] == b"WEBP":
            return ext
    if paper and ext == "pdf" and header.startswith(b"%PDF-"):
        return ext
    if paper and ext == "docx":
        try:
            with ZipFile(file.stream) as doc:
                if "word/document.xml" in doc.namelist():
                    return ext
        except BadZipFile:
            pass
        finally:
            file.seek(0)
    formats = "JPG、PNG、GIF、WebP" + ("、PDF 或 DOCX" if paper else "")
    raise InvalidInput("文件为空、格式不符或已损坏，请上传 " + formats + " 文件。")


@contextmanager
def file_batch():
    """校验或数据库事务失败时，一并清理本次新建的文件。"""
    created = []

    def save(files, paper=False):
        paths = []
        for file in files:
            if not file or not file.filename:
                continue
            ext = _extension(file, paper)
            path = Path(current_app.config["UPLOAD_FOLDER"]) / (uuid4().hex + "." + ext)
            created.append(path)
            file.save(str(path))
            paths.append("uploads/" + path.name)
        return ",".join(paths)

    try:
        yield save
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def remove_files(paths):
    for name in filenames(paths):
        try:
            (Path(current_app.config["UPLOAD_FOLDER"]) / name).unlink(missing_ok=True)
        except OSError:
            logging.exception("无法清理已删除的附件")


def enqueue(task, *args):
    app = current_app._get_current_object()

    def run():
        with app.app_context():
            task(*args)

    POOL.submit(run)


def extract(paths):
    folder = Path(current_app.config["UPLOAD_FOLDER"])
    names = filenames(paths)
    if len(names) == 1 and names[0].endswith(".docx"):
        from docx import Document
        doc = Document(str(folder / names[0]))
        parts = [p.text for p in doc.paragraphs]
        parts.extend("  ".join(c.text for c in row.cells) for t in doc.tables for row in t.rows)
    elif len(names) == 1 and names[0].endswith(".pdf"):
        import fitz
        with fitz.open(str(folder / names[0])) as doc:
            parts = [page.get_text() for page in doc]
    else:
        if not ai.ocr_key():
            raise ai.AIError("图片识别尚未启用，请配置 PADDLEOCR_API_KEY。")
        parts = []
        for name in names:
            result = ai.recognize_image(str(folder / name))
            if result.get("status") != "ok" or not result.get("text"):
                raise ai.AIError("图片识别失败，请检查清晰度或稍后重试。")
            parts.append(result["text"])
    text = "\n".join(parts).strip()
    if not text:
        raise InvalidInput("没有提取到文字，请使用文字版文档或清晰照片。")
    return text


def recognize_submission(sid, paths):
    # 作答可能已重新提交；旧任务不能覆盖新照片的识别结果。
    try:
        text = extract(paths)
        status = "ready"
    except Exception:
        logging.exception("作答识别失败")
        text, status = None, "error"
    db.execute("UPDATE submissions SET ocr_text=COALESCE(?,ocr_text),ocr_status=? "
               "WHERE id=? AND photo_path=?", (text, status, sid, paths))
