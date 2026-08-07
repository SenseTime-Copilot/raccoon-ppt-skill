#!/usr/bin/env python3

import argparse
import json
import os
import re
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional
from urllib import error, request
from urllib.parse import urlparse

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None


VERSION_FILE = Path(__file__).resolve().parents[1] / "version.txt"
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)\."
    r"(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


def load_skill_version() -> str:
    """从仓库根目录的 version.txt 加载唯一的 Skill 版本号。"""
    try:
        version = VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(f"无法读取版本文件: {VERSION_FILE}") from exc
    if not SEMVER_PATTERN.fullmatch(version):
        raise RuntimeError(f"version.txt 不是合法的 SemVer 版本号: {version!r}")
    return version


SKILL_VERSION = load_skill_version()


class APIError(Exception):
    def __init__(
        self,
        message: str,
        code: Optional[Any] = None,
        detail: Optional[Any] = None,
        outcome_unknown: bool = False,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail
        self.outcome_unknown = outcome_unknown


AGENT_TYPE = "open_chat_ppt_agent"
INTERCEPT_ASK_TYPE = "select_mode"
STOPPED_STATUSES = {"idle", "terminated", "paused", "error"}
STOP_CONFIRMED_STATUSES = {"idle", "terminated", "paused"}
SESSION_STATUSES = {
    "running",
    "waiting_user_input",
    "terminating",
    "terminated",
    "paused",
    "idle",
    "error",
}
EXPORT_STATUSES = {"not_created", "queued", "running", "succeeded", "failed"}
FORCE_EXPORT_PENDING_STATES = {
    "force_export_submitting",
    "force_export_polling",
    "force_export_unknown",
}
FORCE_EXPORT_STATES = FORCE_EXPORT_PENDING_STATES | {
    "force_export_failed",
    "none",
}
FORCE_EXPORT_SCHEMA_VERSION = 1
FORCE_EXPORT_CONTEXT_FIELDS = {
    "force_export",
    "force_export_baseline_generation",
    "force_export_claimed_generation",
    "force_export_error",
    "force_export_schema_version",
}
DEFAULT_STATE_PATH = "./output/ppt_session_state.json"
DEFAULT_ROLE = "企业管理者 (CEO/总监/经理)"
DEFAULT_SCENE = "工作汇报"
DEFAULT_AUDIENCE = "投资人"
DEFAULT_PAGE_COUNT_DESC = "5分钟 (约5-10页)"
# 前台状态检查的默认轮询间隔，单位为秒。
DEFAULT_POLL_INTERVAL = 10
# 创建、回答或追问后默认只检查三轮，
# 避免长时间占用当前交互。
DEFAULT_MAX_POLLS = 3
# stop 后确认任务停止的最大轮询次数：
# 10 秒 × 24 次，最长约 4 分钟。
DEFAULT_STOP_MAX_POLLS = 24
# PPTX 导出任务的最大轮询次数：10 秒 × 120 次，最长约 20 分钟。
DEFAULT_EXPORT_MAX_POLLS = 120
# 未命中标准值或别名时，
# 自定义 role、scene、audience 的最大字符数。
MAX_CUSTOM_CATEGORY_LENGTH = 10


CATEGORY_OPTIONS = {
    "role": [
        "企业管理者 (CEO/总监/经理)",
        "学生",
        "研究人员",
        "销售",
        "市场",
        "营销",
        "产品经理",
        "项目经理",
        "教师",
        "培训师",
        "财务",
        "会计",
        "行政",
        "人力资源",
    ],
    "scene": [
        "工作汇报",
        "市场调研",
        "培训教学",
        "学术演讲",
        "商业提案",
        "活动策划",
    ],
    "audience": [
        "公司内部",
        "外部客户",
        "投资人",
        "学生",
        "大众群体",
        "专业人士",
    ],
}

CATEGORY_ALIASES = {
    "role": {
        "老板": "企业管理者 (CEO/总监/经理)",
        "高管": "企业管理者 (CEO/总监/经理)",
        "总监": "企业管理者 (CEO/总监/经理)",
        "经理": "企业管理者 (CEO/总监/经理)",
        "主管": "企业管理者 (CEO/总监/经理)",
        "创业者": "企业管理者 (CEO/总监/经理)",
        "创始人": "企业管理者 (CEO/总监/经理)",
        "联合创始人": "企业管理者 (CEO/总监/经理)",
        "博士": "研究人员",
        "研究员": "研究人员",
        "科研": "研究人员",
        "学者": "研究人员",
        "商务": "销售",
        "市场运营": "市场",
        "运营": "营销",
        "增长": "营销",
        "产品": "产品经理",
        "产品负责人": "产品经理",
        "项目": "项目经理",
        "项目负责人": "项目经理",
        "老师": "教师",
        "讲师": "教师",
        "授课": "教师",
        "培训": "培训师",
        "教练": "培训师",
        "finance": "财务",
        "出纳": "会计",
        "助理": "行政",
        "hr": "人力资源",
        "hrbp": "人力资源",
        "招聘": "人力资源",
        "人力": "人力资源",
    },
    "scene": {
        "汇报": "工作汇报",
        "复盘": "工作汇报",
        "总结": "工作汇报",
        "周报": "工作汇报",
        "月报": "工作汇报",
        "季度": "工作汇报",
        "年终": "工作汇报",
        "调研": "市场调研",
        "竞品": "市场调研",
        "洞察": "市场调研",
        "分析": "市场调研",
        "培训": "培训教学",
        "内训": "培训教学",
        "课程": "培训教学",
        "workshop": "培训教学",
        "教学": "培训教学",
        "学术": "学术演讲",
        "答辩": "学术演讲",
        "论文": "学术演讲",
        "研究汇报": "学术演讲",
        "路演": "商业提案",
        "pitch": "商业提案",
        "提案": "商业提案",
        "融资": "商业提案",
        "客户方案": "商业提案",
        "活动": "活动策划",
        "发布会": "活动策划",
        "沙龙": "活动策划",
        "峰会": "活动策划",
        "策划": "活动策划",
    },
    "audience": {
        "内部": "公司内部",
        "上级": "公司内部",
        "同事": "公司内部",
        "团队": "公司内部",
        "员工": "公司内部",
        "客户": "外部客户",
        "甲方": "外部客户",
        "合作伙伴": "外部客户",
        "渠道": "外部客户",
        "投资机构": "投资人",
        "vc": "投资人",
        "学员": "学生",
        "本科生": "学生",
        "研究生": "学生",
        "大众": "大众群体",
        "公众": "大众群体",
        "小白": "大众群体",
        "新手": "大众群体",
        "专家": "专业人士",
        "同行": "专业人士",
        "从业者": "专业人士",
        "专业": "专业人士",
    },
}


def stderr(message: str) -> None:
    print(message, file=sys.stderr)


def normalize_category(kind: str, value: str) -> Dict[str, str]:
    """归一化标准中文值和常见别名，其他输入原样透传。"""
    raw = (value or "").strip()
    if not raw:
        raise APIError(f"{kind} 不能为空")

    options = CATEGORY_OPTIONS[kind]
    if raw in options:
        return {"value": raw, "source": "exact"}

    aliases = CATEGORY_ALIASES[kind]
    if raw in aliases:
        return {"value": aliases[raw], "source": "alias"}

    # 标准值和别名可能较长；仅限制未匹配的自定义输入。
    if len(raw) > MAX_CUSTOM_CATEGORY_LENGTH:
        raise APIError(
            f"{kind} 不能超过 {MAX_CUSTOM_CATEGORY_LENGTH} 个字符，"
            f"当前为 {len(raw)} 个字符"
        )

    return {"value": raw, "source": "passthrough"}


def save_state(state: Dict[str, Any], path: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Optional[Path] = None
    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        set_private_file_permissions(file_descriptor, temporary_path)
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary:
            json.dump(state, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, target)
        temporary_path = None
        if hasattr(os, "O_DIRECTORY"):
            directory_descriptor: Optional[int] = None
            try:
                directory_descriptor = os.open(
                    target.parent,
                    os.O_RDONLY | os.O_DIRECTORY,
                )
                os.fsync(directory_descriptor)
            except OSError:
                pass
            finally:
                if directory_descriptor is not None:
                    os.close(directory_descriptor)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def load_state(path: str) -> Dict[str, Any]:
    state = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        raise APIError("状态文件根节点必须是对象")
    return state


def set_private_file_permissions(
    descriptor: int,
    path: Path,
) -> None:
    if hasattr(os, "fchmod"):
        os.fchmod(descriptor, 0o600)
    elif hasattr(os, "chmod"):
        os.chmod(path, 0o600)


def select_file_lock_backend(
    platform_name: Optional[str] = None,
) -> str:
    platform_name = os.name if platform_name is None else platform_name
    if platform_name == "nt":
        if _msvcrt is not None:
            return "windows"
    elif _fcntl is not None:
        return "posix"
    raise APIError("当前平台不支持安全文件锁，无法操作状态文件")


def acquire_file_lock(descriptor: int, backend: str) -> None:
    if backend == "posix":
        if _fcntl is None:
            raise APIError("当前平台不支持安全文件锁，无法操作状态文件")
        _fcntl.flock(
            descriptor,
            _fcntl.LOCK_EX | _fcntl.LOCK_NB,
        )
        return
    if backend == "windows":
        if _msvcrt is None:
            raise APIError("当前平台不支持安全文件锁，无法操作状态文件")
        if os.fstat(descriptor).st_size < 1:
            os.lseek(descriptor, 0, os.SEEK_SET)
            os.write(descriptor, b"\0")
            os.fsync(descriptor)
        os.lseek(descriptor, 0, os.SEEK_SET)
        _msvcrt.locking(descriptor, _msvcrt.LK_NBLCK, 1)
        return
    raise APIError("未知文件锁后端，无法操作状态文件")


def release_file_lock(descriptor: int, backend: str) -> None:
    if backend == "posix":
        if _fcntl is None:
            raise APIError("当前平台不支持安全文件锁，无法释放状态文件")
        _fcntl.flock(descriptor, _fcntl.LOCK_UN)
        return
    if backend == "windows":
        if _msvcrt is None:
            raise APIError("当前平台不支持安全文件锁，无法释放状态文件")
        os.lseek(descriptor, 0, os.SEEK_SET)
        _msvcrt.locking(descriptor, _msvcrt.LK_UNLCK, 1)
        return
    raise APIError("未知文件锁后端，无法释放状态文件")


@contextmanager
def state_command_lock(state_path: str):
    target = Path(state_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(f".{target.name}.lock")
    lock_descriptor = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR,
        0o600,
    )
    locked = False
    backend: Optional[str] = None
    try:
        set_private_file_permissions(lock_descriptor, lock_path)
        backend = select_file_lock_backend()
        try:
            acquire_file_lock(lock_descriptor, backend)
        except OSError as exc:
            raise APIError(
                "该状态文件正在操作，请稍后重试"
            ) from exc
        locked = True
        yield
    finally:
        try:
            if locked and backend is not None:
                release_file_lock(lock_descriptor, backend)
        finally:
            os.close(lock_descriptor)


def require_session_id(state: Dict[str, Any]) -> str:
    session_id = state.get("session_id")
    if not isinstance(session_id, str) or not session_id.strip():
        if state.get("generation_state") in {
            "session_creating",
            "session_create_unknown",
        }:
            raise APIError(
                "会话创建结果未知，当前无法自动恢复或安全重试"
            )
        raise APIError("状态文件缺少有效 session_id")
    return session_id


def guard_generate_start(state_path: str) -> None:
    path = Path(state_path)
    if not path.exists():
        return
    state = load_state(state_path)
    if state.get("generation_state") in {
        "session_creating",
        "session_create_unknown",
    }:
        raise APIError(
            "上一次会话创建结果未知，禁止自动重试；"
            "请人工确认后处理"
        )


def valid_select_questions(questions: Any) -> bool:
    if not isinstance(questions, list) or not questions:
        return False
    question_ids = set()
    for question in questions:
        if not isinstance(question, dict):
            return False
        question_id = question.get("id")
        if not isinstance(question_id, str) or not question_id.strip():
            return False
        if question_id in question_ids:
            return False
        question_ids.add(question_id)
        question_text = question.get("question")
        if not isinstance(question_text, str) or not question_text.strip():
            return False
        raw_options = question.get("options", [])
        if raw_options is None:
            options = []
        elif isinstance(raw_options, list):
            options = raw_options
        else:
            return False
        allow_free_text_value = question.get("allow_free_text", False)
        if not isinstance(allow_free_text_value, bool):
            return False
        allow_free_text = allow_free_text_value
        valid_options = all(
            isinstance(option, dict)
            and isinstance(option.get("label"), str)
            and bool(option["label"].strip())
            for option in options
        )
        if not valid_options or (not allow_free_text and not options):
            return False
    return True


def should_intercept_waiting(status_data: Dict[str, Any]) -> bool:
    if status_data.get("status") != "waiting_user_input":
        return False
    ask_info = status_data.get("ask_user_info")
    if not isinstance(ask_info, dict):
        return False
    if ask_info.get("ask_type") != INTERCEPT_ASK_TYPE:
        return False
    return valid_select_questions(ask_info.get("questions"))


def question_key(session_id: str, ask_info: Dict[str, Any]) -> str:
    ids = [str(item.get("id", "")) for item in ask_info.get("questions", [])]
    return f"{session_id}:{ask_info.get('ask_type', '')}:{','.join(ids)}"


class PPTClient:
    REQUEST_TIMEOUT = 180

    def __init__(self, host: Optional[str] = None, token: Optional[str] = None):
        self.host = (
            host or os.environ.get("RACCOON_API_HOST", "https://xiaohuanxiong.com")
        ).rstrip("/")
        self.token = token or os.environ.get("RACCOON_API_TOKEN", "")
        if not self.token:
            raise APIError("未设置 RACCOON_API_TOKEN")

    @property
    def base_url(self) -> str:
        return f"{self.host}/api/open/office/v2"

    def _request(
        self, method: str, path: str, payload: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        has_side_effects = method.upper() not in {"GET", "HEAD", "OPTIONS"}
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Authorization": f"Bearer {self.token.strip()}",
            "Accept": "application/json",
            "User-Agent": f"raccoon-ppt-skill/{SKILL_VERSION}",
            "X-Raccoon-PPT-Skill-Version": SKILL_VERSION,
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"
        req = request.Request(
            f"{self.base_url}{path}", data=body, headers=headers, method=method
        )
        try:
            with request.urlopen(req, timeout=self.REQUEST_TIMEOUT) as response:
                raw = response.read().decode("utf-8")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            outcome_unknown = has_side_effects and exc.code >= 500
            try:
                parsed = json.loads(detail)
                if not isinstance(parsed, dict):
                    raise APIError(
                        f"HTTP {exc.code}: {detail}",
                        outcome_unknown=outcome_unknown,
                    ) from exc
                raise APIError(
                    parsed.get("message") or detail,
                    code=parsed.get("code"),
                    detail=parsed.get("detail"),
                    outcome_unknown=outcome_unknown,
                ) from exc
            except json.JSONDecodeError:
                raise APIError(
                    f"HTTP {exc.code}: {detail}",
                    outcome_unknown=outcome_unknown,
                ) from exc
        except (error.URLError, TimeoutError, ConnectionError) as exc:
            raise APIError(
                f"请求失败: {exc}", outcome_unknown=True
            ) from exc
        except UnicodeDecodeError as exc:
            raise APIError(
                "响应不是合法 UTF-8",
                outcome_unknown=has_side_effects,
            ) from exc

        try:
            envelope = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise APIError(
                "响应不是合法 JSON",
                outcome_unknown=has_side_effects,
            ) from exc
        if not isinstance(envelope, dict) or "code" not in envelope:
            raise APIError(
                "响应缺少合法 envelope",
                outcome_unknown=has_side_effects,
            )
        if envelope.get("code") != 0:
            raise APIError(
                envelope.get("message") or "请求失败",
                code=envelope.get("code"),
                detail=envelope.get("detail"),
            )
        data = envelope.get("data")
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise APIError(
                "响应 data 不是对象",
                outcome_unknown=has_side_effects,
            )
        return data

    def create_session(self, title: str) -> Dict[str, Any]:
        result = self._request(
            "POST",
            "/agent/pptx/sessions",
            {"title": title.strip(), "agent_type": AGENT_TYPE},
        )
        session_id = result.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            raise APIError(
                "创建会话响应缺少有效 session_id",
                outcome_unknown=True,
            )
        return result

    def async_chat(
        self, session_id: str, input_type: str, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"/agent/pptx/sessions/{session_id}/async_chat",
            {
                "input_type": input_type,
                "payload": payload,
                "enable_web_search": True,
                "enable_deep_research": True,
            },
        )

    def get_session_status(self, session_id: str) -> Dict[str, Any]:
        result = self._request("GET", f"/agent/pptx/sessions/{session_id}/status")
        if result.get("status") not in SESSION_STATUSES:
            raise APIError("会话状态响应缺少有效 status")
        return result

    def stop_session(self, session_id: str) -> Dict[str, Any]:
        return self._request("POST", f"/agent/pptx/sessions/{session_id}/stop")

    def create_export_task(
        self, session_id: str, force_regenerate: bool = False
    ) -> Dict[str, Any]:
        path = f"/agent/pptx/sessions/{session_id}/artifacts/export_task"
        if force_regenerate:
            result = self._request(
                "POST", path, {"force_regenerate": True}
            )
        else:
            result = self._request("POST", path)
        try:
            return validate_export_result(result)
        except APIError as exc:
            if force_regenerate:
                exc.outcome_unknown = True
            raise

    def get_export_task(self, session_id: str) -> Dict[str, Any]:
        result = self._request(
            "GET", f"/agent/pptx/sessions/{session_id}/artifacts/export_task"
        )
        return validate_export_result(result)


def validate_export_result(result: Dict[str, Any]) -> Dict[str, Any]:
    status = result.get("status")
    if status not in EXPORT_STATUSES:
        raise APIError("导出任务响应缺少有效 status")
    export_generation(result)
    if status == "succeeded":
        download_url = result.get("download_url")
        if not isinstance(download_url, str) or not download_url.strip():
            raise APIError("导出成功响应缺少有效 download_url")
    if status == "failed":
        error_message = result.get("error_message")
        if not isinstance(error_message, str) or not error_message.strip():
            result = dict(result)
            result["error_message"] = "导出任务失败"
    return result


def export_generation(result: Dict[str, Any]) -> int:
    generation = result.get("generation")
    if isinstance(generation, bool) or not isinstance(generation, int):
        raise APIError("导出任务响应缺少有效 generation（必须为整数）")
    if generation < 0:
        raise APIError("导出任务响应 generation 不能小于 0")
    if result.get("status") == "not_created":
        if generation != 0:
            raise APIError("导出任务未创建时 generation 必须为 0")
    elif generation == 0:
        raise APIError("导出任务已创建时 generation 必须大于 0")
    return generation


def export_file_name(result: Dict[str, Any], session_id: str) -> str:
    raw_name = result.get("file_name")
    if isinstance(raw_name, str):
        name = raw_name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    else:
        name = ""
    if name in {"", ".", ".."}:
        name = session_id
    if not name.lower().endswith(".pptx"):
        name += ".pptx"
    return name


def force_export_file_name(
    result: Dict[str, Any],
    session_id: str,
) -> str:
    generation = export_generation(result)
    ordinary_name = Path(export_file_name(result, session_id))
    return (
        f"{ordinary_name.stem}.generation-{generation}"
        f"{ordinary_name.suffix}"
    )


def existing_local_export(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    export = state.get("export")
    if not isinstance(export, dict):
        return None
    local_path = export.get("local_path")
    if not isinstance(local_path, str) or not local_path.strip():
        return None
    path = Path(local_path)
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if not path.is_file() or size <= 0:
        return None
    result = dict(export)
    result["local_path"] = str(path.resolve())
    result["file_size"] = size
    return result


def download_export(
    result: Dict[str, Any],
    session_id: str,
    state_path: str,
) -> Dict[str, Any]:
    download_url = result.get("download_url")
    if not isinstance(download_url, str) or not download_url.strip():
        raise APIError("导出成功响应缺少有效 download_url")
    parsed_url = urlparse(download_url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        raise APIError("PPTX 下载地址必须是有效的 HTTP 或 HTTPS URL")

    output_dir = Path(state_path).resolve().parent
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / export_file_name(result, session_id)
    temporary_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output_dir,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            with request.urlopen(
                download_url, timeout=PPTClient.REQUEST_TIMEOUT
            ) as response:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    temporary.write(chunk)
        size = temporary_path.stat().st_size
        if size <= 0:
            raise APIError("PPTX 下载结果为空文件")
        temporary_path.replace(target)
    except APIError:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
    except (error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise APIError(f"PPTX 下载失败: {exc}") from exc

    return {
        "local_path": str(target.resolve()),
        "file_size": target.stat().st_size,
    }


def deliver_export(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    existing = existing_local_export(state)
    if existing is not None:
        state["export"] = existing
        return state

    previous = state.get("export")
    if isinstance(previous, dict) and previous.get("status") == "succeeded":
        result = validate_export_result(previous)
    elif (
        isinstance(previous, dict)
        and previous.get("status") in {"queued", "running"}
    ):
        result = validate_export_result(
            client.get_export_task(state["session_id"])
        )
    else:
        result = validate_export_result(
            client.create_export_task(state["session_id"])
        )

    if result.get("status") == "not_created":
        result = validate_export_result(
            client.create_export_task(state["session_id"])
        )

    for _index in range(max_polls):
        state["export"] = result
        save_state(state, state_path)
        if result.get("status") in {"succeeded", "failed"}:
            break
        if poll_interval:
            time.sleep(poll_interval)
        result = validate_export_result(
            client.get_export_task(state["session_id"])
        )

    state["export"] = result
    save_state(state, state_path)
    if result.get("status") == "failed":
        raise APIError(result.get("error_message") or "导出任务失败")
    if result.get("status") == "succeeded":
        result = {
            **result,
            **download_export(
                result,
                state["session_id"],
                state_path,
            ),
        }
        state["export"] = result
        save_state(state, state_path)
    return state


def force_export_unknown_error(message: str) -> APIError:
    message = sanitize_force_error_text(message)
    return APIError(
        f"{message}。请稍后查询导出状态，暂时不要重复提交强制导出",
        outcome_unknown=True,
    )


def force_export_result_is_claimable(
    result: Dict[str, Any], baseline_generation: int
) -> bool:
    generation = export_generation(result)
    if generation > baseline_generation:
        return True
    return (
        generation == baseline_generation
        and result.get("status") in {"queued", "running"}
    )


def save_force_export_unknown(
    state: Dict[str, Any],
    state_path: str,
    message: str,
    result: Optional[Dict[str, Any]] = None,
) -> None:
    message = sanitize_force_error_text(message)
    state["force_export_state"] = "force_export_unknown"
    state["force_export_error"] = message
    if result is not None:
        state["force_export"] = result
    save_state(state, state_path)


def sanitize_force_error_text(message: str) -> str:
    sanitized = re.sub(
        r"https?://[^\s]+",
        "[已隐藏地址]",
        str(message),
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"(?i)\bBearer\s+\S+",
        "Bearer [已隐藏凭证]",
        sanitized,
    )


def safe_force_api_error(exc: APIError) -> str:
    return sanitize_force_error_text(format_api_error(exc))


def safe_force_api_exception(exc: APIError) -> APIError:
    return APIError(
        sanitize_force_error_text(exc.message or "请求失败"),
        code=exc.code,
        outcome_unknown=exc.outcome_unknown,
    )


def sanitize_force_export_result(
    result: Dict[str, Any],
) -> Dict[str, Any]:
    if result.get("status") != "failed":
        return result
    sanitized = dict(result)
    sanitized["error_message"] = sanitize_force_error_text(
        result.get("error_message") or "导出任务失败"
    )
    return sanitized


def force_export_claimed_generation(
    state: Dict[str, Any],
) -> Optional[int]:
    generation = state.get("force_export_claimed_generation")
    if generation is None:
        return None
    if (
        isinstance(generation, bool)
        or not isinstance(generation, int)
        or generation <= 0
    ):
        raise APIError("强制导出状态缺少有效 claimed generation")
    return generation


def fail_pending_force_state(
    state: Dict[str, Any],
    state_path: str,
    message: str,
) -> None:
    state["force_export_state"] = "force_export_unknown"
    state["force_export_error"] = message
    save_state(state, state_path)
    raise force_export_unknown_error(message)


def validate_pending_force_state(
    state: Dict[str, Any],
    state_path: str,
) -> bool:
    force_state = state.get("force_export_state")
    if force_state is None:
        if any(field in state for field in FORCE_EXPORT_CONTEXT_FIELDS):
            fail_pending_force_state(
                state,
                state_path,
                "强制导出上下文字段缺少对应状态",
            )
        return False
    if not isinstance(force_state, str) or force_state not in FORCE_EXPORT_STATES:
        fail_pending_force_state(
            state,
            state_path,
            "强制导出状态包含未知枚举值",
        )
    if force_state == "none":
        if any(field in state for field in FORCE_EXPORT_CONTEXT_FIELDS):
            fail_pending_force_state(
                state,
                state_path,
                "已清理强制导出状态仍包含上下文字段",
            )
        return False
    if force_state == "force_export_failed":
        return False

    schema_version = state.get("force_export_schema_version")
    if schema_version is not None and (
        isinstance(schema_version, bool)
        or schema_version != FORCE_EXPORT_SCHEMA_VERSION
    ):
        fail_pending_force_state(
            state,
            state_path,
            "强制导出状态包含未知 schema version",
        )

    baseline_generation = state.get("force_export_baseline_generation")
    if (
        isinstance(baseline_generation, bool)
        or not isinstance(baseline_generation, int)
        or baseline_generation < 0
    ):
        fail_pending_force_state(
            state,
            state_path,
            "强制导出状态缺少有效 baseline generation",
        )

    try:
        claimed_generation = force_export_claimed_generation(state)
    except APIError as exc:
        fail_pending_force_state(state, state_path, exc.message)
    if (
        claimed_generation is not None
        and claimed_generation < baseline_generation
    ):
        fail_pending_force_state(
            state,
            state_path,
            "强制导出 claimed generation 小于 baseline generation",
        )

    result = state.get("force_export")
    if result is not None:
        if not isinstance(result, dict):
            fail_pending_force_state(
                state,
                state_path,
                "强制导出任务响应不是对象",
            )
        try:
            result = validate_export_result(result)
        except APIError:
            fail_pending_force_state(
                state,
                state_path,
                "强制导出任务响应不符合协议",
            )

    if claimed_generation is not None:
        if result is None:
            fail_pending_force_state(
                state,
                state_path,
                "已认领强制导出缺少任务响应",
            )
        if export_generation(result) != claimed_generation:
            fail_pending_force_state(
                state,
                state_path,
                "强制导出任务 generation 与 claimed generation 不一致",
            )
    elif force_state == "force_export_polling":
        if schema_version == FORCE_EXPORT_SCHEMA_VERSION:
            fail_pending_force_state(
                state,
                state_path,
                "新版强制导出轮询状态缺少 claimed generation",
            )
        if (
            result is None
            or result.get("status") == "not_created"
            or export_generation(result) < baseline_generation
        ):
            fail_pending_force_state(
                state,
                state_path,
                "旧版强制导出轮询状态无法安全认领 generation",
            )
        state["force_export_claimed_generation"] = export_generation(result)
        state["force_export_schema_version"] = FORCE_EXPORT_SCHEMA_VERSION
        save_state(state, state_path)

    return True


def validate_force_export_download(
    downloaded: Dict[str, Any],
) -> Dict[str, Any]:
    local_path = downloaded.get("local_path")
    file_size = downloaded.get("file_size")
    if not isinstance(local_path, str) or not local_path.strip():
        raise APIError("强制导出的 PPTX 未成功落地")
    if (
        isinstance(file_size, bool)
        or not isinstance(file_size, int)
        or file_size <= 0
    ):
        raise APIError("强制导出的 PPTX 为空文件")
    path = Path(local_path)
    try:
        actual_size = path.stat().st_size
    except OSError as exc:
        raise APIError("强制导出的 PPTX 未成功落地") from exc
    if not path.is_file() or actual_size <= 0:
        raise APIError("强制导出的 PPTX 为空文件")
    result = dict(downloaded)
    result["local_path"] = str(path.resolve())
    result["file_size"] = actual_size
    return result


def poll_and_download_force_export(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    result = state.get("force_export")
    if not isinstance(result, dict):
        message = "强制导出状态缺少可恢复的任务响应"
        save_force_export_unknown(state, state_path, message)
        raise force_export_unknown_error(message)
    result = sanitize_force_export_result(validate_export_result(result))
    try:
        claimed_generation = force_export_claimed_generation(state)
    except APIError as exc:
        save_force_export_unknown(state, state_path, exc.message)
        raise force_export_unknown_error(exc.message) from exc
    if claimed_generation is None:
        message = "强制导出轮询状态尚未安全认领 generation"
        save_force_export_unknown(state, state_path, message)
        raise force_export_unknown_error(message)
    if export_generation(result) != claimed_generation:
        message = "强制导出任务与已认领 generation 不一致"
        save_force_export_unknown(state, state_path, message)
        raise force_export_unknown_error(message)

    for _index in range(max_polls):
        state["force_export_state"] = "force_export_polling"
        state["force_export"] = result
        save_state(state, state_path)
        if result.get("status") in {"succeeded", "failed"}:
            break
        if poll_interval:
            time.sleep(poll_interval)
        try:
            next_result = sanitize_force_export_result(
                validate_export_result(
                    client.get_export_task(state["session_id"])
                )
            )
        except APIError as exc:
            message = (
                "已认领强制导出代次，但轮询查询失败: "
                f"{safe_force_api_error(exc)}"
            )
            save_force_export_unknown(state, state_path, message)
            raise force_export_unknown_error(message) from exc
        if export_generation(next_result) != claimed_generation:
            message = "强制导出轮询返回了其他 generation"
            save_force_export_unknown(
                state,
                state_path,
                message,
            )
            raise force_export_unknown_error(message)
        result = next_result

    state["force_export"] = result
    state["force_export_state"] = "force_export_polling"
    save_state(state, state_path)
    if result.get("status") == "failed":
        state["force_export_state"] = "force_export_failed"
        state["force_export_error"] = (
            result.get("error_message") or "导出任务失败"
        )
        save_state(state, state_path)
        raise APIError(result.get("error_message") or "导出任务失败")
    if result.get("status") != "succeeded":
        return state

    try:
        download_result = {
            **result,
            "file_name": force_export_file_name(
                result,
                state["session_id"],
            ),
        }
        downloaded = validate_force_export_download(
            download_export(
                download_result,
                state["session_id"],
                state_path,
            )
        )
    except APIError as exc:
        state["force_export_error"] = safe_force_api_error(exc)
        save_state(state, state_path)
        raise safe_force_api_exception(exc) from exc
    state["export"] = {**result, **downloaded}
    state["force_export_state"] = "none"
    state.pop("force_export", None)
    state.pop("force_export_baseline_generation", None)
    state.pop("force_export_claimed_generation", None)
    state.pop("force_export_error", None)
    state.pop("force_export_schema_version", None)
    save_state(state, state_path)
    return state


def claim_force_export_result(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    result: Dict[str, Any],
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    result = sanitize_force_export_result(validate_export_result(result))
    baseline_generation = state.get("force_export_baseline_generation")
    if (
        isinstance(baseline_generation, bool)
        or not isinstance(baseline_generation, int)
        or baseline_generation < 0
    ):
        message = "强制导出状态缺少有效 baseline generation"
        save_force_export_unknown(state, state_path, message, result)
        raise force_export_unknown_error(message)
    if not force_export_result_is_claimable(result, baseline_generation):
        message = (
            "无法确认当前服务端导出代次属于本次强制导出"
        )
        save_force_export_unknown(state, state_path, message, result)
        raise force_export_unknown_error(message)

    state["force_export_state"] = "force_export_polling"
    state["force_export"] = result
    state["force_export_claimed_generation"] = export_generation(result)
    state["force_export_schema_version"] = FORCE_EXPORT_SCHEMA_VERSION
    state.pop("force_export_error", None)
    save_state(state, state_path)
    return poll_and_download_force_export(
        client,
        state,
        state_path,
        poll_interval,
        max_polls,
    )


def reconcile_force_export_unknown(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    baseline_generation = state.get("force_export_baseline_generation")
    if (
        isinstance(baseline_generation, bool)
        or not isinstance(baseline_generation, int)
        or baseline_generation < 0
    ):
        message = "强制导出状态缺少有效 baseline generation"
        save_force_export_unknown(state, state_path, message)
        raise force_export_unknown_error(message)

    try:
        result = sanitize_force_export_result(
            validate_export_result(
                client.get_export_task(state["session_id"])
            )
        )
    except APIError as exc:
        message = (
            "强制导出结果未知，且状态对账失败: "
            f"{safe_force_api_error(exc)}"
        )
        save_force_export_unknown(state, state_path, message)
        raise force_export_unknown_error(message) from exc

    try:
        claimed_generation = force_export_claimed_generation(state)
    except APIError as exc:
        save_force_export_unknown(state, state_path, exc.message)
        raise force_export_unknown_error(exc.message) from exc
    if claimed_generation is not None:
        if export_generation(result) != claimed_generation:
            message = "强制导出对账结果与已认领 generation 不一致"
            save_force_export_unknown(state, state_path, message)
            raise force_export_unknown_error(message)
        state["force_export_state"] = "force_export_polling"
        state["force_export"] = result
        state.pop("force_export_error", None)
        save_state(state, state_path)
        return poll_and_download_force_export(
            client,
            state,
            state_path,
            poll_interval,
            max_polls,
        )

    return claim_force_export_result(
        client,
        state,
        state_path,
        result,
        poll_interval,
        max_polls,
    )


def start_force_export(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    state["force_export_schema_version"] = FORCE_EXPORT_SCHEMA_VERSION
    try:
        baseline = validate_export_result(
            client.get_export_task(state["session_id"])
        )
    except APIError as exc:
        state["force_export_state"] = "force_export_failed"
        state["force_export_error"] = (
            f"读取强制导出 baseline 失败: {safe_force_api_error(exc)}"
        )
        save_state(state, state_path)
        raise safe_force_api_exception(exc) from exc

    state["force_export_state"] = "force_export_submitting"
    state["force_export_baseline_generation"] = export_generation(baseline)
    state.pop("force_export", None)
    state.pop("force_export_claimed_generation", None)
    state.pop("force_export_error", None)
    save_state(state, state_path)
    try:
        result = validate_export_result(
            client.create_export_task(
                state["session_id"], force_regenerate=True
            )
        )
    except APIError as exc:
        state["force_export_error"] = safe_force_api_error(exc)
        if not exc.outcome_unknown:
            state["force_export_state"] = "force_export_failed"
            save_state(state, state_path)
            raise safe_force_api_exception(exc) from exc
        state["force_export_state"] = "force_export_unknown"
        save_state(state, state_path)
        return reconcile_force_export_unknown(
            client,
            state,
            state_path,
            poll_interval,
            max_polls,
        )

    return claim_force_export_result(
        client,
        state,
        state_path,
        result,
        poll_interval,
        max_polls,
    )


def resume_force_export(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    if not validate_pending_force_state(state, state_path):
        raise APIError("当前没有可恢复的强制导出任务")
    force_state = state.get("force_export_state")
    if force_state == "force_export_polling":
        return poll_and_download_force_export(
            client,
            state,
            state_path,
            poll_interval,
            max_polls,
        )
    if force_state == "force_export_submitting":
        state["force_export_state"] = "force_export_unknown"
        state["force_export_error"] = (
            "上次强制导出在提交阶段中断，提交结果未知"
        )
        save_state(state, state_path)
    return reconcile_force_export_unknown(
        client,
        state,
        state_path,
        poll_interval,
        max_polls,
    )


def merge_status(state: Dict[str, Any], latest: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(state)
    merged.update(latest)
    if (
        latest.get("status") != "waiting_user_input"
        or "ask_user_info" not in latest
    ):
        merged.pop("ask_user_info", None)
    if latest.get("status") != "idle" or "ppt_status" not in latest:
        merged.pop("ppt_status", None)
    if (
        latest.get("status") != "idle"
        or latest.get("ppt_status") != "failed"
        or "ppt_last_message" not in latest
    ):
        merged.pop("ppt_last_message", None)
    return merged


def print_json(data: Dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def add_long_running_notice(state: Dict[str, Any]) -> Dict[str, Any]:
    state.pop("notice", None)
    if (
        state.get("status") not in STOPPED_STATUSES
        and not state.get("is_finished")
        and state.get("intervention_state") != "awaiting_answer"
    ):
        session_id = require_session_id(state)
        state["notice"] = (
            f"PPT 为长程任务，任务 ID：{session_id}。"
            "请稍后主动查询进度。"
        )
    return state


def format_api_error(exc: APIError) -> str:
    message = exc.message or "请求失败，请稍后再试。"
    if exc.code is None:
        return message
    formatted = f"[code={exc.code}]{message}"
    if exc.detail is None or exc.detail == "":
        return formatted
    if isinstance(exc.detail, str):
        detail = exc.detail
    else:
        detail = json.dumps(exc.detail, ensure_ascii=False)
    return f"{formatted}: {detail}"


def clear_pending_answer(
    state: Dict[str, Any], preserve_latest_question: bool = False
) -> None:
    if not preserve_latest_question:
        state.pop("ask_user_info", None)
    state.pop("pending_ask_user_info", None)
    state.pop("pending_question_key", None)


def progress_snapshot(status: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": status.get("status"),
        "is_finished": bool(status.get("is_finished")),
        "ppt_status": status.get("ppt_status"),
        "ppt_last_message": status.get("ppt_last_message"),
    }


def clear_resume_submission(state: Dict[str, Any]) -> None:
    state.pop("resume_origin", None)
    state.pop("pending_answers", None)


def requires_ppt_followup(status: Dict[str, Any]) -> bool:
    return bool(
        status.get("status") == "idle"
        and status.get("ppt_status") == "failed"
        and isinstance(status.get("ppt_last_message"), str)
        and status["ppt_last_message"].strip()
    )


def ppt_can_be_exported(status: Dict[str, Any]) -> bool:
    return bool(
        status.get("status") == "idle"
        and status.get("ppt_status") == "success"
    )


def generate_submission_is_visible(status: Dict[str, Any]) -> bool:
    current = status.get("status")
    if current in {
        "running",
        "waiting_user_input",
        "terminating",
        "terminated",
        "paused",
        "error",
    }:
        return True
    return current == "idle" and "ppt_status" in status


def reconcile_query_state(
    state: Dict[str, Any], latest: Dict[str, Any]
) -> Dict[str, Any]:
    current = latest.get("status")
    origin = state.get("query_origin")
    latest_snapshot = {
        "status": current,
        "ppt_status": latest.get("ppt_status"),
        "ppt_last_message": latest.get("ppt_last_message"),
    }
    submission_visible = (
        current
        in {
            "running",
            "waiting_user_input",
            "terminating",
            "terminated",
            "paused",
            "error",
        }
        or current == "idle"
        and (
            latest.get("ppt_status") == "success"
            or isinstance(origin, dict)
            and latest_snapshot != origin
        )
    )
    if (
        state.get("query_state")
        in {"querying", "query_failed", "query_unknown", "submitted"}
        and submission_visible
    ):
        state["query_state"] = "submitted"
        state.pop("pending_query", None)
        state.pop("query_error", None)
        state.pop("query_origin", None)
    return state


def reconcile_resume_state(
    state: Dict[str, Any], latest: Dict[str, Any]
) -> Dict[str, Any]:
    state = merge_status(state, latest)
    origin = state.get("resume_origin")
    latest_question_key = None
    if should_intercept_waiting(latest):
        latest_question_key = question_key(
            state["session_id"], latest["ask_user_info"]
        )
    if (
        state.get("intervention_state")
        in {"resuming", "resume_unknown", "resume_submitted"}
        and isinstance(origin, dict)
        and progress_snapshot(latest) != origin.get("status_snapshot")
        and (
            latest_question_key is None
            or latest_question_key != origin.get("question_key")
        )
    ):
        clear_pending_answer(state, preserve_latest_question=True)
        clear_resume_submission(state)
        state.pop("resume_error", None)
        state["intervention_state"] = "none"
    return state


def process_latest_session_state(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    stop_max_polls: int,
) -> Dict[str, Any]:
    if state.get("intervention_state") in {
        "resuming",
        "resume_unknown",
        "resume_submitted",
    }:
        return state
    if should_intercept_waiting(state):
        return handle_waiting_intervention(
            client,
            state,
            state_path,
            poll_interval,
            stop_max_polls,
        )
    return state


def submission_progress_is_pending(state: Dict[str, Any]) -> bool:
    query_origin = state.get("query_origin")
    if (
        state.get("query_state") == "submitted"
        and isinstance(query_origin, dict)
        and {
            "status": state.get("status"),
            "ppt_status": state.get("ppt_status"),
            "ppt_last_message": state.get("ppt_last_message"),
        }
        == query_origin
    ):
        return True

    resume_origin = state.get("resume_origin")
    if (
        state.get("intervention_state") == "resume_submitted"
        and isinstance(resume_origin, dict)
    ):
        if progress_snapshot(state) == resume_origin.get("status_snapshot"):
            return True
        if should_intercept_waiting(state):
            return (
                question_key(state["session_id"], state["ask_user_info"])
                == resume_origin.get("question_key")
            )
    return False


def save_stop_recovery_state(
    state: Dict[str, Any],
    latest: Dict[str, Any],
    state_path: str,
) -> Dict[str, Any]:
    state = merge_status(state, latest)
    status = state.get("status")
    if status in STOP_CONFIRMED_STATUSES:
        state["intervention_state"] = "awaiting_answer"
    elif should_intercept_waiting(state):
        state["intervention_state"] = "stop_retryable"
    elif status == "terminating":
        state["intervention_state"] = "stop_unknown"
    else:
        clear_pending_answer(state)
        state["intervention_state"] = "none"
    save_state(state, state_path)
    return state


def handle_waiting_intervention(
    client: PPTClient,
    state: Dict[str, Any],
    state_path: str,
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    ask_info = state["ask_user_info"]
    state["pending_ask_user_info"] = ask_info
    state["pending_question_key"] = question_key(state["session_id"], ask_info)
    state["intervention_state"] = "stopping"
    save_state(state, state_path)

    try:
        client.stop_session(state["session_id"])
    except APIError as exc:
        try:
            latest = client.get_session_status(state["session_id"])
        except APIError as status_exc:
            state["intervention_state"] = "stop_unknown"
            save_state(state, state_path)
            raise APIError(
                "停止结果未知，请先查询会话状态，"
                "暂时不要向用户提问"
            ) from status_exc
        state = save_stop_recovery_state(state, latest, state_path)
        if state.get("intervention_state") in {"awaiting_answer", "none"}:
            if state.get("status") != "error":
                return state
        raise exc

    try:
        state = wait_until_stopped(
            client, state, poll_interval, max_polls
        )
    except APIError as exc:
        try:
            latest = client.get_session_status(state["session_id"])
        except APIError as status_exc:
            state["intervention_state"] = "stop_unknown"
            save_state(state, state_path)
            raise APIError(
                "停止结果未知，请先查询会话状态，"
                "暂时不要向用户提问"
            ) from status_exc
        state = save_stop_recovery_state(state, latest, state_path)
        if state.get("intervention_state") == "awaiting_answer":
            return state
        raise exc

    state["intervention_state"] = "awaiting_answer"
    save_state(state, state_path)
    return state


def poll_session(
    client: PPTClient,
    state: Dict[str, Any],
    poll_interval: int,
    max_polls: int,
) -> Dict[str, Any]:
    session_id = state.get("session_id")
    if not session_id:
        raise APIError("缺少 session_id")
    for _index in range(max_polls):
        if poll_interval:
            time.sleep(poll_interval)
        latest = client.get_session_status(session_id)
        state = merge_status(state, latest)
        status = state.get("status")
        progress_pending = submission_progress_is_pending(state)
        if should_intercept_waiting(state) and not progress_pending:
            return state
        # 非 select_mode（含未知、缺失或结构无效）
        # 默认放过并继续轮询。
        if (
            status in STOPPED_STATUSES or state.get("is_finished")
        ) and not progress_pending:
            return state
    return state


def wait_until_stopped(
    client: PPTClient, state: Dict[str, Any], poll_interval: int, max_polls: int
) -> Dict[str, Any]:
    for index in range(max_polls):
        latest = client.get_session_status(state["session_id"])
        state = merge_status(state, latest)
        if state.get("status") in STOP_CONFIRMED_STATUSES:
            return state
        if state.get("status") == "error":
            raise APIError("任务执行失败，无法进入用户回答状态")
        if index < max_polls - 1 and poll_interval:
            time.sleep(poll_interval)
    raise APIError("停止任务超时，未向用户发起提问")


def validate_answers(
    answers: Any, ask_info: Dict[str, Any]
) -> list[Dict[str, Any]]:
    questions = ask_info.get("questions")
    if not valid_select_questions(questions):
        raise APIError("服务端返回的选择问题结构无效")
    if not isinstance(answers, list) or not answers:
        raise APIError("answers 必须是非空数组")

    question_map = {question["id"]: question for question in questions}
    normalized: list[Dict[str, Any]] = []
    seen_ids = set()
    for item in answers:
        if not isinstance(item, dict):
            raise APIError("answers 中的每一项必须是对象")
        question_id = item.get("question_id")
        if not isinstance(question_id, str) or question_id not in question_map:
            raise APIError("answers 包含未知 question_id")
        if question_id in seen_ids:
            raise APIError("同一 question_id 不能重复回答")
        answer = item.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise APIError("答案不能为空")

        question = question_map[question_id]
        labels = [
            option["label"].strip()
            for option in question.get("options", [])
        ]
        option = item.get("option")
        if option is not None and (
            not isinstance(option, str) or option.strip() not in labels
        ):
            raise APIError("答案包含无效 option")
        selected = option.strip() if isinstance(option, str) else None
        if not question.get("allow_free_text"):
            selected = selected or (
                answer.strip() if answer.strip() in labels else None
            )
            if selected is None:
                raise APIError("答案必须匹配服务端提供的选项")

        result: Dict[str, Any] = {
            "question_id": question_id,
            "answer": answer.strip(),
        }
        if selected:
            result["option"] = selected
        normalized.append(result)
        seen_ids.add(question_id)

    if seen_ids != set(question_map):
        raise APIError("answers 必须回答当前全部问题")
    return normalized


def parse_answers_json(
    raw: Any, ask_info: Dict[str, Any]
) -> list[Dict[str, Any]]:
    if not isinstance(raw, str) or not raw.strip():
        raise APIError("--answers-json 不能为空")
    try:
        answers = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise APIError("--answers-json 不是合法 JSON") from exc
    return validate_answers(answers, ask_info)


def build_answers(ask_info: Dict[str, Any], answer: Any) -> list[Dict[str, Any]]:
    questions = ask_info.get("questions")
    if not isinstance(questions, list) or not questions:
        raise APIError("服务端返回的选择问题结构无效")
    if len(questions) != 1:
        raise APIError(
            "当前有多个选择问题，"
            "请使用 --answers-json 提交结构化答案"
        )
    return validate_answers(
        [{"question_id": questions[0].get("id"), "answer": answer}],
        ask_info,
    )


def build_ppt_query_payload(
    prompt: str,
    role: str,
    scene: str,
    audience: str,
    page_count_desc: str,
) -> Dict[str, Any]:
    return {
        "input": prompt,
        "ppt_params": {
            "ppt_mode": "html",
            "role": role,
            "scene": scene,
            "audience": audience,
            "page_count_desc": page_count_desc,
        },
    }


def cmd_generate(args: argparse.Namespace) -> int:
    prompt = str(args.prompt or "").strip()
    if not prompt:
        raise APIError("prompt 不能为空")
    guard_generate_start(args.state_path)
    client = PPTClient(args.host, args.token)
    role = normalize_category("role", args.role)["value"]
    scene = normalize_category("scene", args.scene)["value"]
    audience = normalize_category("audience", args.audience)["value"]
    title = args.title or prompt[:40]
    state = {
        "prompt": prompt,
        "title": title,
        "state_path": args.state_path,
        "client_request_id": str(uuid.uuid4()),
        "generation_state": "session_creating",
    }
    save_state(state, args.state_path)
    try:
        created = client.create_session(title)
    except APIError as exc:
        state["generation_state"] = (
            "session_create_unknown"
            if exc.outcome_unknown
            else "session_create_failed"
        )
        state["generation_error"] = format_api_error(exc)
        save_state(state, args.state_path)
        raise
    state.update(created)
    state["generation_state"] = "session_created"
    state.pop("generation_error", None)
    save_state(state, args.state_path)
    payload = build_ppt_query_payload(
        prompt,
        role,
        scene,
        audience,
        args.page_count_desc,
    )
    state["generation_state"] = "submitting"
    save_state(state, args.state_path)
    try:
        response = client.async_chat(
            state["session_id"], "ppt_query", payload
        )
    except APIError as exc:
        state["generation_state"] = (
            "generate_unknown"
            if exc.outcome_unknown
            else "generate_failed"
        )
        state["generation_error"] = format_api_error(exc)
        save_state(state, args.state_path)
        raise
    state = merge_status(state, response)
    state["generation_state"] = "submitted"
    state.pop("generation_error", None)
    save_state(state, args.state_path)
    state = poll_session(client, state, args.poll_interval, args.max_polls)

    state = process_latest_session_state(
        client,
        state,
        args.state_path,
        args.poll_interval,
        args.stop_max_polls,
    )
    state = add_long_running_notice(state)

    save_state(state, args.state_path)
    print_json(state)
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    client = PPTClient(args.host, args.token)
    state = load_state(args.state_path)
    require_session_id(state)
    ask_info = state.get("pending_ask_user_info")
    if state.get("intervention_state") != "awaiting_answer" or not isinstance(
        ask_info, dict
    ):
        raise APIError("当前没有可回答的 select_mode 问题")
    if args.answers_json is not None:
        answers = parse_answers_json(args.answers_json, ask_info)
    else:
        answers = build_answers(ask_info, args.answer)
    state["resume_origin"] = {
        "status_snapshot": progress_snapshot(state),
        "question_key": state.get("pending_question_key"),
    }
    state["pending_answers"] = answers
    state["intervention_state"] = "resuming"
    state.pop("resume_error", None)
    save_state(state, args.state_path)
    try:
        response = client.async_chat(
            state["session_id"], "ask_user_answer", {"answers": answers}
        )
    except APIError as exc:
        state["resume_error"] = format_api_error(exc)
        if not exc.outcome_unknown:
            try:
                latest = client.get_session_status(state["session_id"])
                state = merge_status(state, latest)
            except APIError:
                pass
            state["intervention_state"] = "awaiting_answer"
            clear_resume_submission(state)
            save_state(state, args.state_path)
            raise

        state["intervention_state"] = "resume_unknown"
        save_state(state, args.state_path)
        try:
            latest = client.get_session_status(state["session_id"])
        except APIError as status_exc:
            raise APIError(
                "答案提交结果未知，请先查询会话状态，"
                "暂时不要重复提交"
            ) from status_exc

        state = reconcile_resume_state(state, latest)
        save_state(state, args.state_path)
        if state.get("intervention_state") == "resume_unknown":
            raise APIError(
                "答案提交结果未知，请先查询会话状态，"
                "暂时不要重复提交"
            ) from exc
    else:
        state = merge_status(state, response)
        state["intervention_state"] = "resume_submitted"
        state.pop("resume_error", None)
        save_state(state, args.state_path)
        try:
            state = poll_session(
                client,
                state,
                args.poll_interval,
                args.max_polls,
            )
        except APIError as status_exc:
            raise APIError(
                "答案已提交，等待状态确认；暂时不要重复提交"
            ) from status_exc

        state = reconcile_resume_state(state, state)
        save_state(state, args.state_path)

    state = process_latest_session_state(
        client,
        state,
        args.state_path,
        args.poll_interval,
        getattr(args, "stop_max_polls", DEFAULT_STOP_MAX_POLLS),
    )
    state = add_long_running_notice(state)

    save_state(state, args.state_path)
    print_json(state)
    return 0


def cmd_status_unlocked(args: argparse.Namespace) -> int:
    client = PPTClient(args.host, args.token)
    state = load_state(args.state_path)
    require_session_id(state)
    if validate_pending_force_state(state, args.state_path):
        state = resume_force_export(
            client,
            state,
            args.state_path,
            getattr(args, "poll_interval", DEFAULT_POLL_INTERVAL),
            getattr(args, "export_max_polls", DEFAULT_EXPORT_MAX_POLLS),
        )
        save_state(state, args.state_path)
        print_json(state)
        return 0

    latest = client.get_session_status(state["session_id"])
    if (
        state.get("generation_state") in {"submitting", "generate_unknown"}
        and generate_submission_is_visible(latest)
    ):
        state["generation_state"] = "submitted"
    state = reconcile_query_state(state, latest)
    intervention_state = state.get("intervention_state")
    if intervention_state in {
        "resuming",
        "resume_unknown",
        "resume_submitted",
    }:
        state = reconcile_resume_state(state, latest)
    elif intervention_state in {"stop_retryable", "stop_unknown", "stopping"}:
        state = merge_status(state, latest)
        if state.get("status") in STOP_CONFIRMED_STATUSES:
            state["intervention_state"] = "awaiting_answer"
        elif should_intercept_waiting(state):
            state = handle_waiting_intervention(
                client,
                state,
                args.state_path,
                getattr(args, "poll_interval", DEFAULT_POLL_INTERVAL),
                getattr(args, "stop_max_polls", DEFAULT_STOP_MAX_POLLS),
            )
        elif state.get("status") == "terminating":
            try:
                state = wait_until_stopped(
                    client,
                    state,
                    getattr(args, "poll_interval", DEFAULT_POLL_INTERVAL),
                    getattr(args, "stop_max_polls", DEFAULT_STOP_MAX_POLLS),
                )
            except APIError:
                state["intervention_state"] = "stop_unknown"
                save_state(state, args.state_path)
                raise
            state["intervention_state"] = "awaiting_answer"
        else:
            clear_pending_answer(state)
            state["intervention_state"] = "none"
    else:
        state = merge_status(state, latest)
    state = process_latest_session_state(
        client,
        state,
        args.state_path,
        getattr(args, "poll_interval", DEFAULT_POLL_INTERVAL),
        getattr(args, "stop_max_polls", DEFAULT_STOP_MAX_POLLS),
    )
    if ppt_can_be_exported(state):
        state = deliver_export(
            client,
            state,
            args.state_path,
            getattr(args, "poll_interval", DEFAULT_POLL_INTERVAL),
            getattr(args, "export_max_polls", DEFAULT_EXPORT_MAX_POLLS),
        )
    state = add_long_running_notice(state)
    save_state(state, args.state_path)
    print_json(state)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    with state_command_lock(args.state_path):
        return cmd_status_unlocked(args)


def cmd_query(args: argparse.Namespace) -> int:
    client = PPTClient(args.host, args.token)
    state = load_state(args.state_path)
    require_session_id(state)
    latest = client.get_session_status(state["session_id"])
    state = merge_status(state, latest)
    state = reconcile_query_state(state, latest)
    state = process_latest_session_state(
        client,
        state,
        args.state_path,
        args.poll_interval,
        getattr(args, "stop_max_polls", DEFAULT_STOP_MAX_POLLS),
    )
    save_state(state, args.state_path)
    if state.get("intervention_state") == "awaiting_answer":
        print_json(state)
        return 0
    if (
        state.get("query_state") in {"querying", "query_unknown"}
        or state.get("query_state") == "submitted"
        and isinstance(state.get("query_origin"), dict)
    ):
        raise APIError(
            "上一次追问提交结果未知，请先查询状态，"
            "暂时不要重复提交"
        )
    if not requires_ppt_followup(latest):
        raise APIError("当前没有可继续追问的 PPT 生成失败消息")

    query = args.input.strip()
    if not query:
        raise APIError("追问内容不能为空")
    state["query_state"] = "querying"
    state["pending_query"] = query
    state["query_origin"] = {
        "status": latest.get("status"),
        "ppt_status": latest.get("ppt_status"),
        "ppt_last_message": latest.get("ppt_last_message"),
    }
    state.pop("query_error", None)
    save_state(state, args.state_path)
    try:
        response = client.async_chat(
            state["session_id"], "query", {"input": query}
        )
    except APIError as exc:
        state["query_state"] = (
            "query_unknown" if exc.outcome_unknown else "query_failed"
        )
        state["query_error"] = format_api_error(exc)
        save_state(state, args.state_path)
        raise
    state = merge_status(state, response)
    state["query_state"] = "submitted"
    state.pop("query_error", None)
    save_state(state, args.state_path)
    state = poll_session(
        client,
        state,
        args.poll_interval,
        args.max_polls,
    )
    state = reconcile_query_state(state, state)
    state = process_latest_session_state(
        client,
        state,
        args.state_path,
        args.poll_interval,
        getattr(args, "stop_max_polls", DEFAULT_STOP_MAX_POLLS),
    )
    state = add_long_running_notice(state)

    save_state(state, args.state_path)
    print_json(state)
    return 0


def cmd_export_unlocked(args: argparse.Namespace) -> int:
    client = PPTClient(args.host, args.token)
    state = load_state(args.state_path)
    require_session_id(state)
    if validate_pending_force_state(state, args.state_path):
        state = resume_force_export(
            client,
            state,
            args.state_path,
            args.poll_interval,
            args.max_polls,
        )
        print_json(state)
        return 0

    latest = client.get_session_status(state["session_id"])
    state = merge_status(state, latest)
    save_state(state, args.state_path)
    if not ppt_can_be_exported(latest):
        raise APIError("仅当 PPT 生成状态为 success 时才能创建导出任务")

    if getattr(args, "force", False):
        state = start_force_export(
            client,
            state,
            args.state_path,
            args.poll_interval,
            args.max_polls,
        )
        print_json(state.get("force_export") or state["export"])
    else:
        state = deliver_export(
            client,
            state,
            args.state_path,
            args.poll_interval,
            args.max_polls,
        )
        print_json(state["export"])
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    with state_command_lock(args.state_path):
        return cmd_export_unlocked(args)


def cmd_normalize_category(args: argparse.Namespace) -> int:
    print_json(normalize_category(args.kind, args.value))
    return 0


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host")
    parser.add_argument("--token")


def main() -> int:
    parser = argparse.ArgumentParser(description="Raccoon PPT Agent OpenAPI CLI")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {SKILL_VERSION}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="创建会话并异步生成 PPT")
    add_common_args(generate)
    generate.add_argument("--prompt", required=True)
    generate.add_argument("--title", default="")
    generate.add_argument("--role", default=DEFAULT_ROLE)
    generate.add_argument("--scene", default=DEFAULT_SCENE)
    generate.add_argument("--audience", default=DEFAULT_AUDIENCE)
    generate.add_argument("--page-count-desc", default=DEFAULT_PAGE_COUNT_DESC)
    generate.add_argument("--state-path", default=DEFAULT_STATE_PATH)
    generate.add_argument(
        "--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL
    )
    generate.add_argument("--max-polls", type=int, default=DEFAULT_MAX_POLLS)
    generate.add_argument(
        "--stop-max-polls", type=int, default=DEFAULT_STOP_MAX_POLLS
    )
    generate.set_defaults(func=cmd_generate)

    resume = subparsers.add_parser("resume", help="提交 select_mode 用户答案")
    add_common_args(resume)
    resume.add_argument("--state-path", default=DEFAULT_STATE_PATH)
    answer_group = resume.add_mutually_exclusive_group(required=True)
    answer_group.add_argument("--answer")
    answer_group.add_argument("--answers-json")
    resume.add_argument(
        "--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL
    )
    resume.add_argument("--max-polls", type=int, default=DEFAULT_MAX_POLLS)
    resume.set_defaults(func=cmd_resume)

    status = subparsers.add_parser("status", help="查询会话状态")
    add_common_args(status)
    status.add_argument("--state-path", default=DEFAULT_STATE_PATH)
    status.add_argument(
        "--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL
    )
    status.add_argument(
        "--stop-max-polls", type=int, default=DEFAULT_STOP_MAX_POLLS
    )
    status.add_argument(
        "--export-max-polls", type=int, default=DEFAULT_EXPORT_MAX_POLLS
    )
    status.set_defaults(func=cmd_status)

    query = subparsers.add_parser("query", help="PPT 生成失败后继续追问")
    add_common_args(query)
    query.add_argument("--state-path", default=DEFAULT_STATE_PATH)
    query.add_argument("--input", required=True)
    query.add_argument(
        "--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL
    )
    query.add_argument("--max-polls", type=int, default=DEFAULT_MAX_POLLS)
    query.set_defaults(func=cmd_query)

    normalize = subparsers.add_parser(
        "normalize-category", help="将常见别名归一为标准中文"
    )
    normalize.add_argument("kind", choices=["role", "scene", "audience"])
    normalize.add_argument("value")
    normalize.set_defaults(func=cmd_normalize_category)

    export = subparsers.add_parser("export", help="创建并轮询 PPTX 导出任务")
    add_common_args(export)
    export.add_argument("--state-path", default=DEFAULT_STATE_PATH)
    export.add_argument(
        "--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL
    )
    export.add_argument("--max-polls", type=int, default=DEFAULT_EXPORT_MAX_POLLS)
    export.add_argument(
        "--force",
        action="store_true",
        help=(
            "请求强制重新导出；最新任务为终态时新建代次，"
            "排队或运行中时复用活动代次"
        ),
    )
    export.set_defaults(func=cmd_export)

    args = parser.parse_args()
    try:
        return args.func(args)
    except APIError as exc:
        stderr(f"错误: {format_api_error(exc)}")
        return 1
    except FileNotFoundError as exc:
        stderr(f"错误: 找不到文件: {exc}")
        return 1
    except json.JSONDecodeError as exc:
        stderr(f"错误: JSON 格式不正确: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
