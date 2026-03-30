#!/usr/bin/env python3

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib import error, request


class APIError(Exception):
    pass


FINAL_STATUSES = {"succeeded", "failed", "canceled"}


def stderr(msg: str) -> None:
    print(msg, file=sys.stderr)


class PPTClient:
    REQUEST_TIMEOUT = 30

    def __init__(self, host: Optional[str] = None, token: Optional[str] = None):
        self.host = (host or os.environ.get("RACCOON_API_HOST", "")).rstrip("/")
        self.token = token or os.environ.get("RACCOON_API_TOKEN", "")
        if not self.host:
            raise APIError("未设置 RACCOON_API_HOST")
        if not self.token:
            raise APIError("未设置 RACCOON_API_TOKEN")

    @property
    def base_url(self) -> str:
        return f"{self.host}/api/open/office/v2"

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        body = None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = request.Request(url, data=body, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=self.REQUEST_TIMEOUT) as resp:
                raw = resp.read().decode("utf-8")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise APIError(f"HTTP {exc.code}: {detail}") from exc
        except error.URLError as exc:
            raise APIError(f"请求失败: {exc}") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise APIError(f"响应不是合法 JSON: {raw}") from exc

        if data.get("code") != 0:
            raise APIError(data.get("message") or "unknown error")
        return data.get("data", {})

    def create_job(self, prompt: str, role: str, scene: str, audience: str) -> Dict[str, Any]:
        return self._request(
            "POST",
            "/ppt_jobs",
            {
                "prompt": prompt,
                "role": role,
                "scene": scene,
                "audience": audience,
            },
        )

    def get_job(self, job_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/ppt_jobs/{job_id}")

    def reply_job(self, job_id: str, answer: str) -> Dict[str, Any]:
        return self._request("POST", f"/ppt_jobs/{job_id}/reply", {"answer": answer})


def normalize_state(data: Dict[str, Any], current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    state = dict(current or {})
    for key in [
        "prompt",
        "role",
        "scene",
        "audience",
        "job_id",
        "status",
        "question",
        "download_url",
        "error_message",
    ]:
        if key in data and data[key] is not None:
            state[key] = data[key]
    state.setdefault("question", "")
    state.setdefault("download_url", "")
    state.setdefault("error_message", "")
    return state


def save_state(state: Dict[str, Any], state_path: str) -> None:
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_state(state_path: str) -> Dict[str, Any]:
    return json.loads(Path(state_path).read_text(encoding="utf-8"))


def pretty_output(state: Dict[str, Any], state_path: Optional[str] = None) -> None:
    status = state.get("status", "")
    if status == "succeeded":
        print(f"PPT 已生成完成，可下载：{state.get('download_url', '')}")
        return
    if status == "waiting_user_input":
        print("PPT 生成需要补充信息。")
        print(f"请继续回答：{state.get('question', '').strip()}")
        if state_path:
            print(f"继续任务请使用本地状态文件：{state_path}")
        return
    if status == "failed":
        print(f"PPT 生成失败：{state.get('error_message', '请稍后重试')}")
        return
    if status == "canceled":
        print("PPT 任务已取消，请重新发起。")
        return
    print(json.dumps(state, ensure_ascii=False, indent=2))


def poll_until_terminal(
    client: PPTClient,
    state: Dict[str, Any],
    poll_interval: int,
    initial_wait: int,
    max_polls: int,
) -> Dict[str, Any]:
    job_id = state.get("job_id", "")
    if not job_id:
        raise APIError("缺少 job_id，无法轮询")

    if initial_wait > 0:
        time.sleep(initial_wait)

    for idx in range(max_polls):
        latest = client.get_job(job_id)
        state = normalize_state(latest, state)
        status = state.get("status", "")
        if status in FINAL_STATUSES or status == "waiting_user_input":
            return state
        if idx < max_polls - 1:
            time.sleep(poll_interval)

    raise APIError("轮询超时，任务仍未结束")


def cmd_auth_check(_args: argparse.Namespace) -> int:
    host = os.environ.get("RACCOON_API_HOST", "")
    token = os.environ.get("RACCOON_API_TOKEN", "")
    if not host:
        stderr("错误: 未设置 RACCOON_API_HOST")
        return 1
    if not token:
        stderr("错误: 未设置 RACCOON_API_TOKEN")
        return 1
    print(f"RACCOON_API_HOST={host}")
    print(f"RACCOON_API_TOKEN=已设置({len(token)}字符)")
    return 0


def build_client(args: argparse.Namespace) -> PPTClient:
    return PPTClient(host=args.host, token=args.token)


def cmd_create_job(args: argparse.Namespace) -> int:
    client = build_client(args)
    data = client.create_job(args.prompt, args.role, args.scene, args.audience)
    state = normalize_state(
        {
            "prompt": args.prompt,
            "role": args.role,
            "scene": args.scene,
            "audience": args.audience,
            **data,
        }
    )
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


def cmd_poll_job(args: argparse.Namespace) -> int:
    client = build_client(args)
    state = normalize_state({"job_id": args.job_id})
    state = poll_until_terminal(client, state, args.poll_interval, args.initial_wait, args.max_polls)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


def cmd_reply_job(args: argparse.Namespace) -> int:
    client = build_client(args)
    data = client.reply_job(args.job_id, args.answer)
    state = normalize_state({"job_id": args.job_id, **data})
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    client = build_client(args)
    state_path = args.state_path
    if args.resume_state:
        state = load_state(args.resume_state)
        state_path = args.resume_state
        answer = args.prompt.strip()
        if not answer:
            raise APIError("继续任务时，--prompt 需要填写用户对补充问题的回答")
        if state.get("status") != "waiting_user_input":
            raise APIError("当前状态不是 waiting_user_input，不能继续回复")
        data = client.reply_job(state["job_id"], answer)
        state = normalize_state({"prompt": answer, **data}, state)
    else:
        missing = [name for name in ["prompt", "role", "scene", "audience"] if not getattr(args, name)]
        if missing:
            raise APIError(f"缺少创建任务所需字段: {', '.join(missing)}")
        data = client.create_job(args.prompt, args.role, args.scene, args.audience)
        state = normalize_state(
            {
                "prompt": args.prompt,
                "role": args.role,
                "scene": args.scene,
                "audience": args.audience,
                **data,
            }
        )

    status = state.get("status", "")
    if status not in FINAL_STATUSES and status != "waiting_user_input":
        state = poll_until_terminal(
            client,
            state,
            args.poll_interval,
            args.initial_wait,
            args.max_polls,
        )

    save_state(state, state_path)
    pretty_output(state, state_path)
    return 0


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", help="覆盖 RACCOON_API_HOST")
    parser.add_argument("--token", help="覆盖 RACCOON_API_TOKEN")


def main() -> int:
    parser = argparse.ArgumentParser(description="Raccoon PPT OpenAPI skill CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    auth_check = subparsers.add_parser("auth-check", help="检查环境变量")
    auth_check.set_defaults(func=cmd_auth_check)

    create_job = subparsers.add_parser("create-job", help="创建 PPT 任务")
    add_common_args(create_job)
    create_job.add_argument("--prompt", required=True)
    create_job.add_argument("--role", required=True)
    create_job.add_argument("--scene", required=True)
    create_job.add_argument("--audience", required=True)
    create_job.set_defaults(func=cmd_create_job)

    poll_job = subparsers.add_parser("poll-job", help="轮询任务直到结束")
    add_common_args(poll_job)
    poll_job.add_argument("--job-id", required=True)
    poll_job.add_argument("--initial-wait", type=int, default=2)
    poll_job.add_argument("--poll-interval", type=int, default=5)
    poll_job.add_argument("--max-polls", type=int, default=120)
    poll_job.set_defaults(func=cmd_poll_job)

    reply_job = subparsers.add_parser("reply-job", help="回复补充问题")
    add_common_args(reply_job)
    reply_job.add_argument("--job-id", required=True)
    reply_job.add_argument("--answer", required=True)
    reply_job.set_defaults(func=cmd_reply_job)

    generate = subparsers.add_parser("generate", help="统一创建/继续/轮询入口")
    add_common_args(generate)
    generate.add_argument("--prompt", required=True, help="首次为任务需求，继续时为用户回答")
    generate.add_argument("--role")
    generate.add_argument("--scene")
    generate.add_argument("--audience")
    generate.add_argument("--resume-state", help="继续已有 waiting_user_input 任务")
    generate.add_argument("--state-path", default="./output/ppt_job_state.json")
    generate.add_argument("--initial-wait", type=int, default=2)
    generate.add_argument("--poll-interval", type=int, default=5)
    generate.add_argument("--max-polls", type=int, default=120)
    generate.set_defaults(func=cmd_generate)

    args = parser.parse_args()
    try:
        return args.func(args)
    except APIError as exc:
        stderr(f"错误: {exc}")
        return 1
    except FileNotFoundError as exc:
        stderr(f"错误: 找不到文件: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
