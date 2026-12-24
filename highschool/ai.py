# -*- coding: utf-8 -*-
"""AI 能力封装：DeepSeek 文本问答 + PaddleOCR 图像识别。"""
import json
import os
import re
import urllib.request

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
SYSTEM_PROMPT = (
    "你是一名面向高中学生的数学学习助手。"
    "回答要简洁、准确、友好，使用中文；涉及数学公式时用可读的文本或 LaTeX 表示，"
    "并适当给出解题思路。"
)


def _get_api_key():
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    return key


class AIError(RuntimeError):
    """可向用户显示的服务错误。"""


def deepseek_chat(messages, timeout=120):
    """调用 DeepSeek 对话接口。messages 为 [{'role','content'}, ...]。"""
    key = _get_api_key()
    if not key:
        raise AIError("AI 服务尚未启用，请联系管理员配置 DEEPSEEK_API_KEY。")

    body = {
        "model": "deepseek-chat",
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        "stream": False,
    }
    req = urllib.request.Request(
        DEEPSEEK_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except (OSError, ValueError) as exc:
        raise AIError("暂时无法连接 AI 服务，请稍后重试。") from exc

    try:
        data = json.loads(raw)
        reply = data["choices"][0]["message"]["content"]
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError
        return reply.strip()
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise AIError("AI 返回内容无效，请重试。") from exc


def recognize_image(photo_path):
    """调用 PaddleOCR 在线 API 识别图片中的文字（含手写）。

    环境变量：
        paddleocr_api_key —— PaddleOCR API Key（必填）

    流程：提交识别任务 -> 轮询状态 -> 下载 JSONL 结果 -> 拼接 markdown 文本。
    返回：{"status": "ok"|"error"|"not_configured", "text": "识别出的文字"}
    """
    key = ocr_key()
    if not key:
        return {"status": "not_configured", "text": ""}

    try:
        import time

        import requests
    except ImportError:
        return {"status": "error", "text": "缺少 requests 库，请执行：pip install requests"}

    job_url = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
    model = "PaddleOCR-VL-1.6"
    headers = {"Authorization": "bearer " + key}
    optional_payload = {
        "useDocOrientationClassify": False,
        "useDocUnwarping": False,
        "useChartRecognition": False,
    }

    try:
        # 1) 提交识别任务（上传本地图片文件）
        with open(photo_path, "rb") as f:
            data = {"model": model, "optionalPayload": json.dumps(optional_payload)}
            resp = requests.post(job_url, headers=headers, data=data,
                                 files={"file": f}, timeout=60)
        if resp.status_code != 200:
            return {"status": "error", "text": "提交识别失败：" + resp.text[:200]}

        job_id = resp.json()["data"]["jobId"]

        # 2) 轮询任务状态，直到完成
        jsonl_url = None
        for _ in range(40):  # 最多约 40×3s = 120 秒
            time.sleep(3)
            r = requests.get(job_url + "/" + job_id, headers=headers, timeout=30)
            if r.status_code != 200:
                continue
            j = r.json()
            state = j["data"]["state"]
            if state == "done":
                jsonl_url = j["data"]["resultUrl"]["jsonUrl"]
                break
            if state == "failed":
                return {"status": "error",
                        "text": "识别失败：" + str(j["data"].get("errorMsg", ""))}

        if not jsonl_url:
            return {"status": "error", "text": "识别超时，请稍后重试"}

        # 3) 下载 JSONL 结果并拼接文字
        r = requests.get(jsonl_url, timeout=60)
        r.raise_for_status()
        parts = []
        for line in r.text.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            for res in obj.get("result", {}).get("layoutParsingResults", []):
                text = res.get("markdown", {}).get("text", "")
                if text:
                    parts.append(latex_to_unicode(text))
        return {"status": "ok", "text": "\n".join(parts)}

    except Exception as e:  # noqa: BLE001
        return {"status": "error", "text": "识别异常：" + str(e)}


_LATEX_MAP = {
    r"\leq": "≤", r"\geq": "≥", r"\ne": "≠", r"\neq": "≠",
    r"\in": "∈", r"\notin": "∉", r"\ni": "∋",
    r"\cup": "∪", r"\cap": "∩", r"\subseteq": "⊆", r"\supseteq": "⊇",
    r"\subset": "⊂", r"\supset": "⊃",
    r"\emptyset": "∅", r"\varnothing": "∅",
    r"\forall": "∀", r"\exists": "∃",
    r"\times": "×", r"\cdot": "·", r"\div": "÷", r"\pm": "±", r"\mp": "∓",
    r"\infty": "∞", r"\to": "→", r"\rightarrow": "→", r"\leftarrow": "←",
    r"\Rightarrow": "⇒", r"\Leftrightarrow": "⇔", r"\implies": "⇒", r"\iff": "⇔",
    r"\angle": "∠", r"\parallel": "∥", r"\perp": "⊥",
    r"\circ": "°", r"\degree": "°",
    r"\pi": "π", r"\alpha": "α", r"\beta": "β", r"\gamma": "γ",
    r"\delta": "δ", r"\theta": "θ", r"\lambda": "λ", r"\mu": "μ",
    r"\sigma": "σ", r"\omega": "ω", r"\phi": "φ", r"\varphi": "φ",
    r"\sum": "∑", r"\prod": "∏", r"\int": "∫",
    r"\approx": "≈", r"\equiv": "≡", r"\propto": "∝", r"\sim": "∼",
    r"\sin": "sin", r"\cos": "cos", r"\tan": "tan", r"\cot": "cot",
    r"\log": "log", r"\ln": "ln", r"\lg": "lg",
    r"\left": "", r"\right": "", r"\big": "",
    r"\,": " ", r"\;": " ", r"\ ": " ", r"\quad": " ", r"\qquad": " ",
}

_SUP = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_SUB = str.maketrans("0123456789+-=()nim", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₙᵢₘ")


def latex_to_unicode(text):
    """把 LaTeX 数学转成可读的 Unicode 符号。"""
    if not text:
        return text
    s = text
    s = s.replace("$$", "").replace("$", "")
    s = s.replace(r"\(", "").replace(r"\)", "").replace(r"\[", "").replace(r"\]", "")
    s = s.replace(r"\{", "{").replace(r"\}", "}").replace(r"\_", "_").replace(r"\%", "%")
    for cmd in (r"\text", r"\mathrm", r"\mathbf", r"\operatorname", r"\mathit", r"\mathsf"):
        s = re.sub(re.escape(cmd) + r"\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", s)
    s = re.sub(r"\\sqrt\{([^{}]*)\}", r"√(\1)", s)
    for cmd in sorted(_LATEX_MAP, key=len, reverse=True):
        s = s.replace(cmd, _LATEX_MAP[cmd])
    s = re.sub(r"\^\{([^}]*)\}", lambda m: m.group(1).translate(_SUP), s)
    s = re.sub(r"\^([0-9n+\-=()]+)", lambda m: m.group(1).translate(_SUP), s)
    s = re.sub(r"_\{([^}]*)\}", lambda m: m.group(1).translate(_SUB), s)
    s = re.sub(r"_([0-9nim+\-=()]+)", lambda m: m.group(1).translate(_SUB), s)
    s = s.replace("^°", "°")
    return s.strip()


def _extract_json(text):
    """从 DeepSeek 回复中提取 JSON（对象或数组，容忍 markdown 代码块等）。"""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 2:
            text = parts[1].strip()
            if text.startswith("json"):
                text = text[4:].strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    # 保留最外层数组，避免把一套试卷误解析为首道题。
    start = re.search(r"[\[{]", text)
    if start:
        try:
            return json.JSONDecoder().raw_decode(text, start.start())[0]
        except ValueError:
            return None
    return None

'''识图板块'''
def ocr_key():
    return (os.getenv("PADDLEOCR_API_KEY") or os.getenv("paddleocr_api_key", "")).strip()


def _question(item):
    if not isinstance(item, dict):
        raise AIError("无法解析题目，请重试。")
    types = {"选择题": "choice", "填空题": "fill", "解答题": "answer"}
    kind = str(item.get("type", "")).strip()
    options = item.get("options")
    fields = ("knowledge_point", "content", "standard_answer", "explanation", "correct_option")
    result = {key: latex_to_unicode(str(item[key])) if item.get(key) is not None else ""
              for key in fields}
    result["type"] = types.get(kind, kind)
    result["options"] = [latex_to_unicode(str(o)) for o in options] if isinstance(options, list) else []
    return result


def analyze_question(ocr_text):
    """用 DeepSeek 把题目文字分析成结构化字段，返回 dict 或 None。

    返回字段：knowledge_point / type(choice|fill|answer) / content /
    options(数组) / correct_option / standard_answer / explanation
    """
    prompt = (
        "你是一名高中数学老师。请分析下面这道题，返回严格的 JSON 对象（不要任何多余文字、不要 markdown 代码块）：\n"
        "{\n"
        '  "knowledge_point": "知识点名称（从高一数学知识点里选，尽量准确，如：集合的概念、基本不等式、函数的单调性与最值、指数函数、三角函数的概念等）",\n'
        '  "type": "choice 或 fill 或 answer",\n'
        '  "content": "题干（只要题目本身，不含选项和答案）",\n'
        '  "options": ["A. ...", "B. ...", "C. ...", "D. ..."],\n'
        '  "correct_option": "A/B/C/D 或空字符串",\n'
        '  "standard_answer": "正确答案或参考答案",\n'
        '  "explanation": "解析或解题思路"\n'
        "}\n"
        "注意：数学符号请直接用可读的 Unicode 符号写（如 √、x²、≤、α、π、∈、∪、∩、∅、≠），不要用 LaTeX 命令。\n\n"
        "题目文字：\n" + ocr_text
    )
    reply = deepseek_chat([{"role": "user", "content": prompt}])
    data = _extract_json(reply)
    if not isinstance(data, dict):
        return None
    return _question(data)


def analyze_paper(full_text):
    """把一套卷的完整文字拆成题目数组，返回 list[dict] 或 None。

    每项：knowledge_point / type(choice|fill|answer) / content /
    options(数组) / correct_option / standard_answer / explanation
    """
    prompt = (
        "你是一名高中数学老师。下面是一份试卷/练习的完整文字，请把它拆解成一道一道的题目，"
        "返回严格的 JSON 数组（不要任何多余文字、不要 markdown 代码块）。"
        "数组中每个元素格式：\n"
        "{\n"
        '  "knowledge_point": "知识点名称（从高一数学知识点里选，如：集合的概念、基本不等式、函数的单调性与最值、指数函数、三角函数的概念等）",\n'
        '  "type": "choice 或 fill 或 answer",\n'
        '  "content": "题干（只要题目本身，不含选项和答案）",\n'
        '  "options": ["A. ...", "B. ...", "C. ...", "D. ..."],\n'
        '  "correct_option": "A/B/C/D 或空字符串",\n'
        '  "standard_answer": "正确答案或参考答案",\n'
        '  "explanation": "解析或解题思路"\n'
        "}\n"
        "要求：\n"
        "1. 每道题都要完整，不要漏题、不要合并成一道。\n"
        "2. 选择题要列出所有选项并给出 correct_option。\n"
        "3. 填空题/解答题给出 standard_answer 和 explanation。\n"
        "4. 请你直接解题，得出每道题的正确答案和解析。\n"
        "5. 数学符号请直接用可读的 Unicode 符号写（如 √、x²、≤、α、π、∈、∪、∩、∅、≠），不要用 LaTeX 命令。\n\n"
        "试卷文字：\n" + full_text
    )
    reply = deepseek_chat([{"role": "user", "content": prompt}])
    data = _extract_json(reply)
    if not isinstance(data, list):
        return None
    return [_question(item) for item in data]
