# 高中数学学习平台

中文学生端与教师端，基于 Flask、SQLite、Waitress 和原生 HTML/CSS/JavaScript。页面插图、图标和雷达图均使用本地 SVG，不依赖外部前端服务。

## 运行

Windows 安装 Python 3.8 或更高版本（推荐 3.11+）。解压后双击 `start.bat`，第一次会创建 `.venv` 并安装所需依赖。浏览器打开 <http://127.0.0.1:8080>，在终端按 `Ctrl+C` 可停止服务。

也可在项目根目录用 PowerShell 运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

已经安装过依赖的项目只需运行最后一行。`HOST` 和 `PORT` 可覆盖默认地址及端口。开发调试也可运行 `python app.py`。

首次启动自动建立 `data/app.db`，写入六个学期的 78 个知识点、高一上 24 道基础题和 6 条视频目录。已有数据库会自动补齐缺失字段。会话密钥取自 `SECRET_KEY` 或自动生成的 `data/secret_key`。迁移现有实例时，请一起保留 `data/`、`uploads/` 和 `videos/`。

## 使用流程

1. 注册时选择「老师」，在「班级管理」创建班级并复制 8 位邀请码。
2. 学生凭邀请码注册，或在「我的班级」加入其他班级。邀请码不区分大小写。每个已加入的班级下会显示其他同学的姓名。
3. 在「题目库」浏览或手动添加题目，选择题每行一个选项，按 A、B、C 顺序填写。可上传题目照片，核对识别结果后确认入库。
4. 在「作业」选择班级、填写标题、按章节或套卷勾选题目。点击题干预览。截止时间使用服务器本地时间，留空则不限时。套卷支持文字版 DOCX、PDF 和单张图片。
5. 学生可分次提交。选择题自动判分，解答题可上传多张照片。空白题保留原作答；提交新照片会替换本题旧照片。已修改的题目重新批改，其他题目的分数保持不变。
6. 老师在「批改」按学生查看作答、判对错、打分，分数为非负数且以 0.5 为单位。「学情分析」显示作业各题、各知识点统计和本班首个关联章节的正确率。未批改题目不计入正确率。
7. 师生可通过「消息」互发和回复消息，收件人来自共同班级。

## 文件和可选服务

- 本地视频：参照 [videos/说明.txt](videos/说明.txt) 放置 MP4 文件。平台保存最远播放进度，达到 90% 标记为已看。源代码包不含视频文件。
- 上传：单次请求总大小上限 8 MB（含表单），支持 JPG、PNG、GIF、WebP。作答照片仅本人和对应老师可见；待确认题目照片仅上传老师可见。
- AI 问答、学习建议与套卷拆题需要 DeepSeek。照片识别需要 PaddleOCR，拍照分析题目需要两者。可在启动前设置环境变量：

```powershell
$env:DEEPSEEK_API_KEY = "你的 DeepSeek API Key"
$env:PADDLEOCR_API_KEY = "你的 PaddleOCR API Key"
.\.venv\Scripts\python.exe run.py
```

旧变量 `paddleocr_api_key` 也可用。未配置时，相关操作会提示服务未启用。学习建议按需生成，不影响打开知识目录和报表。文件解析在后台执行，完成后页面会提示刷新；解析失败时可查看错误原因。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `app.py`、`run.py` | 应用工厂、账号、聊天、媒体访问、错误处理与服务入口 |
| `common.py`、`db.py` | 公共校验、身份与时间、SQLite 连接、建表与升级 |
| `classroom.py` | 班级、邀请码、师生消息 |
| `lessons.py` | 知识目录、学情统计、学习建议、视频进度 |
| `assignments.py` | 发布作业、提交、批改与作答识别 |
| `bank.py`、`uploads.py`、`ai.py` | 手动与 AI 入库、文件解析、后台任务、外部服务 |
| `seed.py`、`seed_data/` | 六学期基础内容 |
| `templates/`、`static/` | 公共模板、角色页面、响应式样式、脚本和插图 |

## 回归测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试使用临时数据库和目录，覆盖注册与加入班级、作业提交和重新批改、班级统计隔离、消息、视频、上传与文档解析等流程。外部 API 使用模拟响应，不需真实密钥。
