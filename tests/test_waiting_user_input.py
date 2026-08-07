import argparse
import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock


SPEC = importlib.util.spec_from_file_location(
    "raccoon_ppt_main",
    pathlib.Path(__file__).parents[1] / "scripts" / "main.py",
)
main = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(main)


def select_mode_status():
    return {
        "session_id": "s1",
        "status": "waiting_user_input",
        "ask_user_info": {
            "ask_type": "select_mode",
            "questions": [
                {
                    "id": "mode",
                    "question": "请选择模式",
                    "options": [{"label": "简洁"}],
                }
            ],
        },
    }


def awaiting_answer_state():
    state = select_mode_status()
    state["intervention_state"] = "awaiting_answer"
    state["pending_ask_user_info"] = state["ask_user_info"]
    state["pending_question_key"] = "s1:select_mode:mode"
    return state


@contextlib.contextmanager
def temporary_state(state):
    with tempfile.TemporaryDirectory() as directory:
        state_path = str(pathlib.Path(directory) / "state.json")
        main.save_state(state, state_path)
        yield state_path


def resume_args(state_path):
    return argparse.Namespace(
        host=None,
        token=None,
        state_path=state_path,
        answers_json=None,
        answer="简洁",
        poll_interval=0,
        max_polls=2,
    )


def query_args(state_path):
    return argparse.Namespace(
        host=None,
        token=None,
        state_path=state_path,
        input="请继续生成，并补充实施案例",
        poll_interval=0,
        max_polls=2,
    )


def generate_args(state_path):
    return argparse.Namespace(
        host=None,
        token=None,
        prompt="生成一份制造业 Agent 汇报 PPT",
        title="制造业 Agent",
        role=main.DEFAULT_ROLE,
        scene=main.DEFAULT_SCENE,
        audience=main.DEFAULT_AUDIENCE,
        page_count_desc=main.DEFAULT_PAGE_COUNT_DESC,
        state_path=state_path,
        poll_interval=0,
        max_polls=1,
        stop_max_polls=1,
    )


def export_args(state_path, force=False):
    return argparse.Namespace(
        host=None,
        token=None,
        state_path=state_path,
        poll_interval=0,
        max_polls=1,
        force=force,
    )


def status_args(state_path):
    return argparse.Namespace(
        host=None,
        token=None,
        state_path=state_path,
        poll_interval=0,
        stop_max_polls=1,
        export_max_polls=1,
    )


class ScriptedForceClient:
    def __init__(self, export_gets, force_result=None, force_error=None):
        self.export_gets = list(export_gets)
        self.force_result = force_result
        self.force_error = force_error
        self.force_calls = 0
        self.ordinary_create_calls = 0
        self.export_get_calls = 0

    def get_session_status(self, _session_id):
        return {
            "status": "idle",
            "is_finished": True,
            "ppt_status": "success",
        }

    def get_export_task(self, _session_id):
        self.export_get_calls += 1
        result = self.export_gets.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def create_export_task(self, _session_id, force_regenerate=False):
        if not force_regenerate:
            self.ordinary_create_calls += 1
            raise AssertionError("force workflow 不应创建普通导出任务")
        self.force_calls += 1
        if self.force_error is not None:
            raise self.force_error
        return self.force_result


def save_old_export_state(directory, force_fields=None, generation=1):
    old_path = pathlib.Path(directory, "old.pptx")
    old_path.write_bytes(b"old-pptx")
    state = {
        "session_id": "s1",
        "status": "idle",
        "ppt_status": "success",
        "export": {
            "status": "succeeded",
            "generation": generation,
            "download_url": "https://example.com/old",
            "local_path": str(old_path.resolve()),
            "file_size": old_path.stat().st_size,
        },
    }
    if force_fields:
        state.update(force_fields)
    state_path = str(pathlib.Path(directory, "state.json"))
    main.save_state(state, state_path)
    return state_path, old_path


def successful_force_download(
    directory, content=b"new-pptx", claimed_generation=None
):
    def download(result, _session_id, _state_path):
        if claimed_generation is not None:
            saved = main.load_state(_state_path)
            assert (
                saved["force_export_claimed_generation"]
                == claimed_generation
            )
        target = pathlib.Path(directory, "new.pptx")
        target.write_bytes(content)
        return {
            "local_path": str(target.resolve()),
            "file_size": target.stat().st_size,
        }

    return download


class WaitingUserInputTests(unittest.TestCase):
    def test_skill_version_comes_from_version_file(self):
        expected = (
            pathlib.Path(__file__).parents[1] / "version.txt"
        ).read_text(encoding="utf-8").strip()

        self.assertEqual(expected, main.SKILL_VERSION)
        self.assertRegex(
            main.SKILL_VERSION,
            r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)",
        )

    def test_api_requests_include_skill_version_headers(self):
        client = main.PPTClient.__new__(main.PPTClient)
        client.host = "https://example.com"
        client.token = "token"
        response = mock.MagicMock()
        response.read.return_value = json.dumps(
            {"code": 0, "data": {}}
        ).encode()
        response.__enter__.return_value = response

        with mock.patch.object(
            main.request, "urlopen", return_value=response
        ) as urlopen:
            client._request("GET", "/agent/pptx/sessions/s1/status")
            client._request("POST", "/agent/pptx/sessions", {})

        self.assertEqual(2, urlopen.call_count)
        for call in urlopen.call_args_list:
            sent_request = call.args[0]
            self.assertEqual(
                f"raccoon-ppt-skill/{main.SKILL_VERSION}",
                sent_request.get_header("User-agent"),
            )
            self.assertEqual(
                main.SKILL_VERSION,
                sent_request.get_header("X-raccoon-ppt-skill-version"),
            )

    def test_client_uses_pptx_api_routes(self):
        client = main.PPTClient.__new__(main.PPTClient)
        captured = []

        def fake_request(method, path, payload=None):
            captured.append((method, path))
            if path.endswith("/status"):
                return {"status": "idle"}
            if path.endswith("/export_task"):
                return {"status": "queued", "generation": 1}
            if method == "POST" and path.endswith("/sessions"):
                return {"session_id": "s1"}
            return {}

        client._request = fake_request
        client.create_session("标题")
        client.get_session_status("s1")
        client.async_chat("s1", "ppt_query", {"input": "生成 PPT"})
        client.stop_session("s1")
        client.create_export_task("s1")
        client.get_export_task("s1")

        self.assertEqual(
            [
                ("POST", "/agent/pptx/sessions"),
                ("GET", "/agent/pptx/sessions/s1/status"),
                ("POST", "/agent/pptx/sessions/s1/async_chat"),
                ("POST", "/agent/pptx/sessions/s1/stop"),
                (
                    "POST",
                    "/agent/pptx/sessions/s1/artifacts/export_task",
                ),
                (
                    "GET",
                    "/agent/pptx/sessions/s1/artifacts/export_task",
                ),
            ],
            captured,
        )

    def test_http_error_formats_code_message_and_detail(self):
        client = main.PPTClient.__new__(main.PPTClient)
        client.host = "https://example.com"
        client.token = "token"
        response_body = json.dumps(
            {
                "code": "internal_server_error",
                "message": "生成失败",
                "detail": "PPT Agent unavailable",
            }
        ).encode()
        http_error = main.error.HTTPError(
            "https://example.com/api",
            500,
            "Internal Server Error",
            {},
            io.BytesIO(response_body),
        )

        with mock.patch.object(
            main.request, "urlopen", side_effect=http_error
        ):
            with self.assertRaises(main.APIError) as raised:
                client._request("POST", "/agent/pptx/sessions", {})

        self.assertEqual(
            "[code=internal_server_error]生成失败: PPT Agent unavailable",
            main.format_api_error(raised.exception),
        )

    def test_envelope_error_formats_code_message_and_detail(self):
        client = main.PPTClient.__new__(main.PPTClient)
        client.host = "https://example.com"
        client.token = "token"
        response = mock.MagicMock()
        response.read.return_value = json.dumps(
            {
                "code": 40001,
                "message": "参数错误",
                "detail": "scene 不支持",
            }
        ).encode()
        response.__enter__.return_value = response

        with mock.patch.object(main.request, "urlopen", return_value=response):
            with self.assertRaises(main.APIError) as raised:
                client._request("POST", "/agent/pptx/sessions", {})

        self.assertEqual(
            "[code=40001]参数错误: scene 不支持",
            main.format_api_error(raised.exception),
        )

    def test_async_chat_enables_web_search_and_deep_research_by_default(self):
        client = main.PPTClient.__new__(main.PPTClient)
        captured = {}

        def fake_request(method, path, payload=None):
            captured.update({"method": method, "path": path, "payload": payload})
            return {}

        client._request = fake_request
        client.async_chat("session-1", "ppt_query", {"input": "生成 PPT"})

        self.assertEqual("POST", captured["method"])
        self.assertTrue(captured["payload"]["enable_web_search"])
        self.assertTrue(captured["payload"]["enable_deep_research"])

    def test_client_rejects_missing_or_invalid_session_id(self):
        invalid_results = [{}, {"session_id": ""}, {"session_id": 123}]
        for result in invalid_results:
            with self.subTest(result=result):
                client = main.PPTClient.__new__(main.PPTClient)
                client._request = mock.Mock(return_value=result)
                with self.assertRaises(main.APIError) as raised:
                    client.create_session("标题")
                self.assertTrue(raised.exception.outcome_unknown)

    def test_client_rejects_missing_or_invalid_session_status(self):
        invalid_results = [{}, {"status": ""}, {"status": "unknown"}]
        for result in invalid_results:
            with self.subTest(result=result):
                client = main.PPTClient.__new__(main.PPTClient)
                client._request = mock.Mock(return_value=result)
                with self.assertRaises(main.APIError):
                    client.get_session_status("s1")

    def test_create_export_task_without_force_keeps_empty_request_body(self):
        client = main.PPTClient.__new__(main.PPTClient)
        client._request = mock.Mock(
            return_value={"status": "queued", "generation": 1}
        )

        result = client.create_export_task("s1")

        client._request.assert_called_once_with(
            "POST", "/agent/pptx/sessions/s1/artifacts/export_task"
        )
        self.assertEqual(1, result["generation"])

    def test_create_export_task_with_force_sends_force_regenerate_body(self):
        client = main.PPTClient.__new__(main.PPTClient)
        client._request = mock.Mock(
            return_value={"status": "queued", "generation": 2}
        )

        result = client.create_export_task("s1", force_regenerate=True)

        client._request.assert_called_once_with(
            "POST",
            "/agent/pptx/sessions/s1/artifacts/export_task",
            {"force_regenerate": True},
        )
        self.assertEqual(2, result["generation"])

    def test_force_export_malformed_success_response_is_outcome_unknown(self):
        invalid_results = [
            (
                {"status": "queued"},
                "导出任务响应缺少有效 generation（必须为整数）",
            ),
            (
                {"status": "queued", "generation": "2"},
                "导出任务响应缺少有效 generation（必须为整数）",
            ),
            (
                {"status": "unknown", "generation": 2},
                "导出任务响应缺少有效 status",
            ),
            (
                {"status": "succeeded", "generation": 2},
                "导出成功响应缺少有效 download_url",
            ),
        ]
        for result, expected_message in invalid_results:
            with self.subTest(result=result):
                client = main.PPTClient.__new__(main.PPTClient)
                client._request = mock.Mock(return_value=result)

                with self.assertRaises(main.APIError) as raised:
                    client.create_export_task("s1", force_regenerate=True)

                self.assertTrue(raised.exception.outcome_unknown)
                self.assertEqual(expected_message, raised.exception.message)

    def test_get_export_malformed_response_is_not_outcome_unknown(self):
        invalid_results = [
            {"status": "queued"},
            {"status": "succeeded", "generation": 2},
        ]
        for result in invalid_results:
            with self.subTest(result=result):
                client = main.PPTClient.__new__(main.PPTClient)
                client._request = mock.Mock(return_value=result)

                with self.assertRaises(main.APIError) as raised:
                    client.get_export_task("s1")

                self.assertFalse(raised.exception.outcome_unknown)

    def test_force_export_keeps_request_error_outcome_and_details(self):
        rejected = main.APIError(
            "请求被明确拒绝",
            code=400,
            detail="force_regenerate 参数错误",
            outcome_unknown=False,
        )
        client = main.PPTClient.__new__(main.PPTClient)
        client._request = mock.Mock(side_effect=rejected)

        with self.assertRaises(main.APIError) as raised:
            client.create_export_task("s1", force_regenerate=True)

        self.assertIs(rejected, raised.exception)
        self.assertFalse(raised.exception.outcome_unknown)
        self.assertEqual(400, raised.exception.code)
        self.assertEqual("force_regenerate 参数错误", raised.exception.detail)

    def test_client_rejects_invalid_export_status(self):
        invalid_results = [{}, {"status": 1}, {"status": "unknown"}]
        for result in invalid_results:
            with self.subTest(result=result):
                client = main.PPTClient.__new__(main.PPTClient)
                client._request = mock.Mock(return_value=result)
                with self.assertRaises(main.APIError):
                    client.create_export_task("s1")

    def test_export_success_requires_download_url(self):
        invalid_results = [
            {"status": "succeeded", "generation": 1},
            {"status": "succeeded", "generation": 1, "download_url": ""},
            {"status": "succeeded", "generation": 1, "download_url": 123},
        ]
        for result in invalid_results:
            with self.subTest(result=result):
                client = main.PPTClient.__new__(main.PPTClient)
                client._request = mock.Mock(return_value=result)
                with self.assertRaises(main.APIError):
                    client.create_export_task("s1")

    def test_export_failure_gets_default_error_message(self):
        client = main.PPTClient.__new__(main.PPTClient)
        client._request = mock.Mock(
            return_value={"status": "failed", "generation": 1}
        )
        result = client.get_export_task("s1")
        self.assertEqual("导出任务失败", result["error_message"])

    def test_export_generation_rejects_invalid_values(self):
        invalid_results = [
            {"status": "queued"},
            {"status": "queued", "generation": "1"},
            {"status": "queued", "generation": True},
            {"status": "queued", "generation": 1.0},
            {"status": "queued", "generation": None},
            {"status": "queued", "generation": -1},
            {"status": "queued", "generation": 0},
            {"status": "not_created", "generation": 1},
        ]
        for result in invalid_results:
            with self.subTest(result=result):
                with self.assertRaises(main.APIError):
                    main.validate_export_result(result)

    def test_export_generation_accepts_valid_values(self):
        self.assertEqual(
            0,
            main.validate_export_result(
                {"status": "not_created", "generation": 0}
            )["generation"],
        )
        self.assertEqual(
            1,
            main.validate_export_result(
                {"status": "queued", "generation": 1}
            )["generation"],
        )

    def test_download_export_uses_safe_local_filename(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            response = io.BytesIO(b"pptx-content")
            with mock.patch.object(
                main.request, "urlopen", return_value=response
            ):
                downloaded = main.download_export(
                    {
                        "status": "succeeded",
                        "download_url": "https://example.com/result",
                        "file_name": "../../evil",
                    },
                    "s1",
                    state_path,
                )

            expected = pathlib.Path(directory, "evil.pptx").resolve()
            self.assertEqual(str(expected), downloaded["local_path"])
            self.assertEqual(12, downloaded["file_size"])
            self.assertEqual(b"pptx-content", expected.read_bytes())

    def test_download_export_rejects_empty_file(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            response = io.BytesIO(b"")
            with mock.patch.object(
                main.request, "urlopen", return_value=response
            ):
                with self.assertRaisesRegex(main.APIError, "空文件"):
                    main.download_export(
                        {
                            "status": "succeeded",
                            "download_url": "https://example.com/result",
                            "file_name": "",
                        },
                        "s1",
                        state_path,
                    )

            self.assertFalse(pathlib.Path(directory, "s1.pptx").exists())
            self.assertEqual([], list(pathlib.Path(directory).glob("*.tmp")))

    def test_download_export_rejects_non_http_url(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            with mock.patch.object(main.request, "urlopen") as urlopen:
                with self.assertRaisesRegex(main.APIError, "下载地址"):
                    main.download_export(
                        {
                            "status": "succeeded",
                            "download_url": "file:///etc/passwd",
                            "file_name": "result.pptx",
                        },
                        "s1",
                        state_path,
                    )

            urlopen.assert_not_called()

    def test_status_rejects_state_without_valid_session_id(self):
        invalid_states = [{}, {"session_id": ""}, {"session_id": 123}]
        for state in invalid_states:
            with self.subTest(state=state):
                with temporary_state(state) as state_path:
                    args = argparse.Namespace(
                        host=None,
                        token=None,
                        state_path=state_path,
                    )
                    with mock.patch.object(main, "PPTClient"):
                        with self.assertRaises(main.APIError):
                            main.cmd_status(args)

    def test_normalize_category_keeps_chinese_values(self):
        self.assertEqual(
            {"value": "企业管理者 (CEO/总监/经理)", "source": "alias"},
            main.normalize_category("role", "老板"),
        )
        self.assertEqual(
            {"value": "培训教学", "source": "exact"},
            main.normalize_category("scene", "培训教学"),
        )
        self.assertEqual(
            {"value": "自定义受众", "source": "passthrough"},
            main.normalize_category("audience", "自定义受众"),
        )

    def test_custom_category_keeps_ten_character_limit(self):
        self.assertEqual(
            {"value": main.DEFAULT_ROLE, "source": "exact"},
            main.normalize_category("role", main.DEFAULT_ROLE),
        )
        with self.assertRaises(main.APIError):
            main.normalize_category("role", "这是一个超过十个字符的自定义角色")

    def test_ppt_params_use_chinese_defaults_without_key_mapping(self):
        payload = main.build_ppt_query_payload(
            "生成一份汇报 PPT",
            main.DEFAULT_ROLE,
            main.DEFAULT_SCENE,
            main.DEFAULT_AUDIENCE,
            main.DEFAULT_PAGE_COUNT_DESC,
        )
        self.assertEqual(
            {
                "ppt_mode": "html",
                "role": "企业管理者 (CEO/总监/经理)",
                "scene": "工作汇报",
                "audience": "投资人",
                "page_count_desc": "5分钟 (约5-10页)",
            },
            payload["ppt_params"],
        )

    def test_http_request_timeout_remains_three_minutes(self):
        self.assertEqual(180, main.PPTClient.REQUEST_TIMEOUT)

    def test_default_generation_uses_three_ten_second_checks(self):
        self.assertEqual(10, main.DEFAULT_POLL_INTERVAL)
        self.assertEqual(3, main.DEFAULT_MAX_POLLS)

        class Client:
            def __init__(self):
                self.calls = 0

            def get_session_status(self, _session_id):
                self.calls += 1
                return {"status": "running", "is_finished": False}

        client = Client()
        with mock.patch.object(main.time, "sleep") as sleep:
            state = main.poll_session(
                client,
                {"session_id": "s1"},
                main.DEFAULT_POLL_INTERVAL,
                main.DEFAULT_MAX_POLLS,
            )

        self.assertEqual(3, client.calls)
        self.assertEqual(
            [mock.call(10), mock.call(10), mock.call(10)],
            sleep.call_args_list,
        )
        self.assertEqual("running", state["status"])

    def test_unfinished_session_gets_long_running_notice(self):
        state = main.add_long_running_notice(
            {"session_id": "s1", "status": "running"}
        )
        self.assertEqual(
            "PPT 为长程任务，任务 ID：s1。请稍后主动查询进度。",
            state["notice"],
        )

        finished = main.add_long_running_notice(
            {
                "session_id": "s1",
                "status": "idle",
                "ppt_status": "success",
            }
        )
        self.assertNotIn("notice", finished)

    def test_ppt_query_payload_does_not_contain_outline(self):
        payload = main.build_ppt_query_payload(
            "生成一份培训 PPT",
            "培训师",
            "培训教学",
            "公司内部",
            "5分钟 (约5-10页)",
        )
        self.assertNotIn("outline", payload)
        self.assertEqual("生成一份培训 PPT", payload["input"])

    def test_generate_persists_session_when_submission_result_is_unknown(self):
        class Client:
            def create_session(self, _title):
                return {"session_id": "s-created"}

            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("请求超时", outcome_unknown=True)

        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaises(main.APIError):
                    main.cmd_generate(generate_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("s-created", saved["session_id"])
            self.assertEqual("generate_unknown", saved["generation_state"])
            self.assertEqual(
                "生成一份制造业 Agent 汇报 PPT", saved["prompt"]
            )

    def test_generate_explicit_rejection_is_retryable_not_unknown(self):
        class Client:
            def create_session(self, _title):
                return {"session_id": "s-created"}

            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError(
                    "prompt 参数错误",
                    code=400,
                    outcome_unknown=False,
                )

        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaisesRegex(main.APIError, "prompt 参数错误"):
                    main.cmd_generate(generate_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("generate_failed", saved["generation_state"])
            self.assertEqual(
                "[code=400]prompt 参数错误", saved["generation_error"]
            )

    def test_generate_persists_unknown_session_creation_before_request(self):
        class Client:
            def create_session(self, _title):
                raise main.APIError("请求超时", outcome_unknown=True)

        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaises(main.APIError):
                    main.cmd_generate(generate_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual(
                "session_create_unknown", saved["generation_state"]
            )
            self.assertTrue(saved["client_request_id"])
            self.assertNotIn("session_id", saved)

    def test_generate_blocks_retry_for_unknown_session_creation(self):
        class Client:
            def __init__(self):
                self.calls = 0

            def create_session(self, _title):
                self.calls += 1
                return {"session_id": "duplicate"}

        state = {
            "generation_state": "session_create_unknown",
            "client_request_id": "request-1",
            "prompt": "生成 PPT",
        }
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaisesRegex(main.APIError, "创建结果未知"):
                    main.cmd_generate(generate_args(state_path))
            self.assertEqual(0, client.calls)

    def test_generate_rejects_blank_prompt_before_creating_session(self):
        class Client:
            def __init__(self):
                self.created = False

            def create_session(self, _title):
                self.created = True
                return {"session_id": "s-created"}

        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            args = generate_args(state_path)
            args.prompt = "   "
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaisesRegex(main.APIError, "prompt 不能为空"):
                    main.cmd_generate(args)

            self.assertFalse(client.created)
            self.assertFalse(pathlib.Path(state_path).exists())

    def test_generate_persists_submission_before_first_status_poll(self):
        class Client:
            def create_session(self, _title):
                return {"session_id": "s-created"}

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "m1"}

            def get_session_status(self, _session_id):
                raise main.APIError("状态查询超时")

        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory) / "state.json")
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaises(main.APIError):
                    main.cmd_generate(generate_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("s-created", saved["session_id"])
            self.assertEqual("submitted", saved["generation_state"])
            self.assertEqual("m1", saved["message_id"])

    def test_status_reconciles_generate_unknown_when_submission_is_visible(self):
        class Client:
            def get_session_status(self, _session_id):
                return {"status": "running", "is_finished": False}

        state = {
            "session_id": "s-created",
            "generation_state": "generate_unknown",
        }
        with temporary_state(state) as state_path:
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                stop_max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_status(args))

            saved = main.load_state(state_path)
            self.assertEqual("submitted", saved["generation_state"])

    def test_only_valid_select_mode_is_intercepted(self):
        status = {
            "status": "waiting_user_input",
            "ask_user_info": {
                "ask_type": "select_mode",
                "questions": [
                    {
                        "id": "mode",
                        "question": "请选择模式",
                        "options": [{"label": "简洁", "description": ""}],
                    }
                ],
            },
        }
        self.assertTrue(main.should_intercept_waiting(status))

    def test_other_ask_type_is_passed_through(self):
        status = {
            "status": "waiting_user_input",
            "ask_user_info": {
                "ask_type": "confirm_outline",
                "questions": [{"id": "outline", "question": "确认大纲"}],
            },
        }
        self.assertFalse(main.should_intercept_waiting(status))

    def test_missing_or_invalid_questions_are_passed_through(self):
        self.assertFalse(
            main.should_intercept_waiting(
                {
                    "status": "waiting_user_input",
                    "ask_user_info": {"ask_type": "select_mode", "questions": []},
                }
            )
        )

    def test_malformed_select_options_are_passed_through(self):
        invalid_options = [
            ["bad", {"label": "ok"}],
            [{"label": ""}],
            "not-a-list",
        ]
        for options in invalid_options:
            with self.subTest(options=options):
                status = {
                    "status": "waiting_user_input",
                    "ask_user_info": {
                        "ask_type": "select_mode",
                        "questions": [
                            {
                                "id": "mode",
                                "question": "请选择模式",
                                "options": options,
                            }
                        ],
                    },
                }
                self.assertFalse(main.should_intercept_waiting(status))

    def test_select_question_rejects_wrong_field_types_and_duplicate_ids(self):
        invalid_questions = [
            [
                {
                    "id": 1,
                    "question": "请选择模式",
                    "options": [{"label": "简洁"}],
                }
            ],
            [
                {
                    "id": "mode",
                    "question": 1,
                    "options": [{"label": "简洁"}],
                }
            ],
            [
                {
                    "id": "mode",
                    "question": "请选择模式",
                    "options": [{"label": 1}],
                }
            ],
            [
                {
                    "id": "mode",
                    "question": "请选择模式",
                    "allow_free_text": "false",
                    "options": [{"label": "简洁"}],
                }
            ],
            [
                {
                    "id": "mode",
                    "question": "请选择模式",
                    "options": [{"label": "简洁"}],
                },
                {
                    "id": "mode",
                    "question": "请选择风格",
                    "options": [{"label": "专业"}],
                },
            ],
        ]
        for questions in invalid_questions:
            with self.subTest(questions=questions):
                status = {
                    "status": "waiting_user_input",
                    "ask_user_info": {
                        "ask_type": "select_mode",
                        "questions": questions,
                    },
                }
                self.assertFalse(main.should_intercept_waiting(status))

    def test_free_text_select_question_can_omit_options(self):
        status = {
            "status": "waiting_user_input",
            "ask_user_info": {
                "ask_type": "select_mode",
                "questions": [
                    {
                        "id": "mode",
                        "question": "请输入模式",
                        "allow_free_text": True,
                        "options": [],
                    }
                ],
            },
        }
        self.assertTrue(main.should_intercept_waiting(status))

    def test_build_answers_reports_malformed_options_as_api_error(self):
        ask_info = {
            "ask_type": "select_mode",
            "questions": [
                {
                    "id": "mode",
                    "question": "请选择模式",
                    "options": ["bad", {"label": "ok"}],
                }
            ],
        }
        with self.assertRaises(main.APIError):
            main.build_answers(ask_info, "ok")

    def test_build_answers_rejects_blank_and_non_option_answer(self):
        ask_info = select_mode_status()["ask_user_info"]
        for answer in [None, "", "   ", "任意值"]:
            with self.subTest(answer=answer):
                with self.assertRaises(main.APIError):
                    main.build_answers(ask_info, answer)

    def test_build_answers_rejects_blank_free_text(self):
        ask_info = {
            "ask_type": "select_mode",
            "questions": [
                {
                    "id": "mode",
                    "question": "请输入模式",
                    "allow_free_text": True,
                    "options": [],
                }
            ],
        }
        with self.assertRaises(main.APIError):
            main.build_answers(ask_info, "   ")

    def test_answers_json_requires_valid_complete_question_answers(self):
        ask_info = select_mode_status()["ask_user_info"]
        invalid_values = [
            "",
            "{}",
            "[]",
            '[{"question_id":"unknown","answer":"简洁"}]',
            '[{"question_id":"mode","answer":""}]',
            '[{"question_id":"mode","answer":"任意值"}]',
        ]
        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(main.APIError):
                    main.parse_answers_json(value, ask_info)

    def test_poll_stops_only_for_select_mode(self):
        class Client:
            def __init__(self):
                self.items = iter(
                    [
                        {
                            "status": "waiting_user_input",
                            "ask_user_info": {"ask_type": "other", "questions": []},
                        },
                        {"status": "idle", "is_finished": True},
                    ]
                )

            def get_session_status(self, _session_id):
                return next(self.items)

        state = main.poll_session(
            Client(), {"session_id": "s1"}, poll_interval=0, max_polls=2
        )
        self.assertEqual("idle", state["status"])

    def test_stale_ask_user_info_is_cleared_by_latest_status_snapshot(self):
        stale = {
            "session_id": "s1",
            "status": "waiting_user_input",
            "ask_user_info": {
                "ask_type": "select_mode",
                "questions": [
                    {
                        "id": "mode",
                        "question": "请选择模式",
                        "options": [{"label": "简洁"}],
                    }
                ],
            },
        }

        running = main.merge_status(stale, {"status": "running"})
        waiting_without_info = main.merge_status(
            running, {"status": "waiting_user_input"}
        )

        self.assertNotIn("ask_user_info", running)
        self.assertNotIn("ask_user_info", waiting_without_info)
        self.assertFalse(main.should_intercept_waiting(waiting_without_info))

    def test_stale_ppt_result_is_cleared_by_latest_status_snapshot(self):
        stale = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }

        running = main.merge_status(stale, {"status": "running"})
        idle_without_result = main.merge_status(running, {"status": "idle"})

        self.assertNotIn("ppt_status", running)
        self.assertNotIn("ppt_last_message", running)
        self.assertNotIn("ppt_status", idle_without_result)
        self.assertNotIn("ppt_last_message", idle_without_result)

    def test_stop_failure_becomes_retryable_when_waiting_state_is_confirmed(self):
        class Client:
            def stop_session(self, _session_id):
                raise main.APIError("停止失败")

            def get_session_status(self, _session_id):
                return select_mode_status()

        with temporary_state(select_mode_status()) as state_path:
            with self.assertRaises(main.APIError):
                main.handle_waiting_intervention(
                    Client(),
                    main.load_state(state_path),
                    state_path,
                    poll_interval=0,
                    max_polls=1,
                )

            saved = main.load_state(state_path)
            self.assertEqual("stop_retryable", saved["intervention_state"])
            self.assertIn("pending_ask_user_info", saved)

    def test_stop_failure_becomes_unknown_when_status_query_fails(self):
        class Client:
            def stop_session(self, _session_id):
                raise main.APIError("停止失败")

            def get_session_status(self, _session_id):
                raise main.APIError("状态查询失败")

        with temporary_state(select_mode_status()) as state_path:
            with self.assertRaises(main.APIError):
                main.handle_waiting_intervention(
                    Client(),
                    main.load_state(state_path),
                    state_path,
                    poll_interval=0,
                    max_polls=1,
                )

            saved = main.load_state(state_path)
            self.assertEqual("stop_unknown", saved["intervention_state"])

    def test_stop_confirmation_timeout_becomes_unknown(self):
        class Client:
            def stop_session(self, _session_id):
                return {}

            def get_session_status(self, _session_id):
                return {"status": "terminating", "is_finished": False}

        with temporary_state(select_mode_status()) as state_path:
            with self.assertRaises(main.APIError):
                main.handle_waiting_intervention(
                    Client(),
                    main.load_state(state_path),
                    state_path,
                    poll_interval=0,
                    max_polls=1,
                )

            saved = main.load_state(state_path)
            self.assertEqual("stop_unknown", saved["intervention_state"])

    def test_status_reconciles_stop_unknown_to_awaiting_answer(self):
        class Client:
            def get_session_status(self, _session_id):
                return {"status": "terminated", "is_finished": False}

        state = awaiting_answer_state()
        state["intervention_state"] = "stop_unknown"
        with temporary_state(state) as state_path:
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                stop_max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_status(args))

            saved = main.load_state(state_path)
            self.assertEqual("awaiting_answer", saved["intervention_state"])
            self.assertIn("pending_ask_user_info", saved)

    def test_resume_failure_restores_awaiting_answer(self):
        class Client:
            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("服务暂时不可用")

            def get_session_status(self, _session_id):
                return {"status": "terminated", "is_finished": False}

        with tempfile.TemporaryDirectory() as directory:
            state_path = pathlib.Path(directory) / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "session_id": "s1",
                        "intervention_state": "awaiting_answer",
                        "pending_ask_user_info": {
                            "ask_type": "select_mode",
                            "questions": [
                                {
                                    "id": "mode",
                                    "question": "请选择模式",
                                    "options": [{"label": "简洁"}],
                                }
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=str(state_path),
                answers_json=None,
                answer="简洁",
                poll_interval=0,
                max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaises(main.APIError):
                    main.cmd_resume(args)

            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual("awaiting_answer", saved["intervention_state"])
            self.assertIn("pending_ask_user_info", saved)

    def test_resume_failure_with_error_status_remains_failed_and_retryable(self):
        class Client:
            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("答案提交失败")

            def get_session_status(self, _session_id):
                return {
                    "status": "error",
                    "is_finished": False,
                    "error_message": "执行失败",
                }

        with temporary_state(awaiting_answer_state()) as state_path:
            args = resume_args(state_path)
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaises(main.APIError):
                    main.cmd_resume(args)

            saved = main.load_state(state_path)
            self.assertEqual("awaiting_answer", saved["intervention_state"])
            self.assertEqual("error", saved["status"])
            self.assertIn("pending_ask_user_info", saved)

    def test_resume_timeout_with_old_idle_keeps_pending_answer_unknown(self):
        class Client:
            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("请求超时", outcome_unknown=True)

            def get_session_status(self, _session_id):
                return {"status": "idle", "is_finished": False}

        state = awaiting_answer_state()
        state["status"] = "idle"
        state["is_finished"] = False
        with temporary_state(state) as state_path:
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaises(main.APIError):
                    main.cmd_resume(resume_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("resume_unknown", saved["intervention_state"])
            self.assertIn("pending_ask_user_info", saved)

    def test_resume_timeout_with_old_terminated_cannot_be_retried(self):
        class Client:
            def __init__(self):
                self.calls = 0

            def async_chat(self, _session_id, _input_type, _payload):
                self.calls += 1
                raise main.APIError("请求超时", outcome_unknown=True)

            def get_session_status(self, _session_id):
                return {"status": "terminated", "is_finished": False}

        state = awaiting_answer_state()
        state["status"] = "terminated"
        state["is_finished"] = False
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaises(main.APIError):
                    main.cmd_resume(resume_args(state_path))
                with self.assertRaises(main.APIError):
                    main.cmd_resume(resume_args(state_path))

            self.assertEqual(1, client.calls)
            saved = main.load_state(state_path)
            self.assertEqual("resume_unknown", saved["intervention_state"])

    def test_resume_http_success_with_old_stop_state_stays_submitted(self):
        class Client:
            def __init__(self):
                self.status_calls = 0

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "answer-message"}

            def get_session_status(self, _session_id):
                self.status_calls += 1
                return {"status": "terminated", "is_finished": False}

        state = awaiting_answer_state()
        state["status"] = "terminated"
        state["is_finished"] = False
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    args = resume_args(state_path)
                    args.max_polls = 3
                    self.assertEqual(0, main.cmd_resume(args))

            saved = main.load_state(state_path)
            self.assertEqual(3, client.status_calls)
            self.assertEqual("resume_submitted", saved["intervention_state"])
            self.assertIn("pending_ask_user_info", saved)

    def test_resume_handles_new_select_mode_without_deleting_it(self):
        new_status = {
            "status": "waiting_user_input",
            "is_finished": False,
            "ask_user_info": {
                "ask_type": "select_mode",
                "questions": [
                    {
                        "id": "style",
                        "question": "请选择风格",
                        "options": [{"label": "专业"}],
                    }
                ],
            },
        }

        class Client:
            def __init__(self):
                self.status_calls = 0
                self.stop_calls = 0

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "answer-message"}

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return new_status
                return {"status": "terminated", "is_finished": False}

            def stop_session(self, _session_id):
                self.stop_calls += 1
                return {}

        state = awaiting_answer_state()
        state["status"] = "terminated"
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_resume(resume_args(state_path)))

            saved = main.load_state(state_path)
            self.assertEqual(1, client.stop_calls)
            self.assertEqual("awaiting_answer", saved["intervention_state"])
            self.assertEqual(
                "style",
                saved["pending_ask_user_info"]["questions"][0]["id"],
            )

    def test_successful_resume_queries_status_and_resumes_polling(self):
        responses = [
            {},
            {"message_id": "message-1"},
            {"status": "running"},
        ]

        for response in responses:
            with self.subTest(response=response):
                class Client:
                    def __init__(self):
                        self.status_calls = 0

                    def async_chat(self, _session_id, _input_type, _payload):
                        return response

                    def get_session_status(self, _session_id):
                        self.status_calls += 1
                        if self.status_calls == 1:
                            return {"status": "running", "is_finished": False}
                        return {"status": "idle", "is_finished": True}

                with temporary_state(awaiting_answer_state()) as state_path:
                    client = Client()
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with contextlib.redirect_stdout(io.StringIO()):
                            self.assertEqual(
                                0, main.cmd_resume(resume_args(state_path))
                            )

                    saved = main.load_state(state_path)
                    self.assertGreaterEqual(client.status_calls, 2)
                    self.assertEqual("idle", saved["status"])
                    self.assertEqual("none", saved["intervention_state"])
                    self.assertNotIn("pending_ask_user_info", saved)

    def test_resume_success_uses_only_configured_three_checks(self):
        class Client:
            def __init__(self):
                self.status_calls = 0

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "answer-message"}

            def get_session_status(self, _session_id):
                self.status_calls += 1
                return {"status": "running", "is_finished": False}

        with temporary_state(awaiting_answer_state()) as state_path:
            args = resume_args(state_path)
            args.max_polls = 3
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_resume(args))

            self.assertEqual(3, client.status_calls)

    def test_resume_unknown_result_requires_status_reconciliation(self):
        class UnknownClient:
            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("请求超时", outcome_unknown=True)

            def get_session_status(self, _session_id):
                raise main.APIError("状态查询失败")

        class ReconcileClient:
            def get_session_status(self, _session_id):
                return {"status": "running", "is_finished": False}

        with tempfile.TemporaryDirectory() as directory:
            state_path = pathlib.Path(directory) / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "session_id": "s1",
                        "status": "terminated",
                        "is_finished": False,
                        "intervention_state": "awaiting_answer",
                        "pending_ask_user_info": {
                            "ask_type": "select_mode",
                            "questions": [
                                {
                                    "id": "mode",
                                    "question": "请选择模式",
                                    "options": [{"label": "简洁"}],
                                }
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            resume_args = argparse.Namespace(
                host=None,
                token=None,
                state_path=str(state_path),
                answers_json=None,
                answer="简洁",
                poll_interval=0,
                max_polls=0,
            )
            with mock.patch.object(
                main, "PPTClient", return_value=UnknownClient()
            ):
                with self.assertRaises(main.APIError):
                    main.cmd_resume(resume_args)

            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual("resume_unknown", saved["intervention_state"])

            status_args = argparse.Namespace(
                host=None,
                token=None,
                state_path=str(state_path),
            )
            with mock.patch.object(
                main, "PPTClient", return_value=ReconcileClient()
            ):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_status(status_args))

            reconciled = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual("none", reconciled["intervention_state"])
            self.assertNotIn("pending_ask_user_info", reconciled)

    def test_query_submits_failed_ppt_followup_and_resumes_polling(self):
        class Client:
            def __init__(self):
                self.status_calls = 0
                self.chat_calls = []

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return {
                        "status": "idle",
                        "is_finished": True,
                        "ppt_status": "failed",
                        "ppt_last_message": "请补充目标行业",
                    }
                if self.status_calls == 2:
                    return {"status": "running", "is_finished": False}
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

            def async_chat(self, session_id, input_type, payload):
                self.chat_calls.append((session_id, input_type, payload))
                return {}

        state = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_query(query_args(state_path)))

            self.assertEqual(
                [
                    (
                        "s1",
                        "query",
                        {"input": "请继续生成，并补充实施案例"},
                    )
                ],
                client.chat_calls,
            )
            saved = main.load_state(state_path)
            self.assertEqual("idle", saved["status"])
            self.assertEqual("success", saved["ppt_status"])
            self.assertNotIn("ppt_last_message", saved)

    def test_query_http_failure_is_recorded_for_user_decided_retry(self):
        class Client:
            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "ppt_status": "failed",
                    "ppt_last_message": "请补充目标行业",
                }

            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("服务端拒绝追问")

        state = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }
        with temporary_state(state) as state_path:
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaisesRegex(main.APIError, "服务端拒绝追问"):
                    main.cmd_query(query_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("query_failed", saved["query_state"])
            self.assertEqual(
                "请继续生成，并补充实施案例", saved["pending_query"]
            )

    def test_query_transport_failure_enters_unknown_state(self):
        class Client:
            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "ppt_status": "failed",
                    "ppt_last_message": "请补充目标行业",
                }

            def async_chat(self, _session_id, _input_type, _payload):
                raise main.APIError("请求超时", outcome_unknown=True)

        state = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }
        with temporary_state(state) as state_path:
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaisesRegex(main.APIError, "请求超时"):
                    main.cmd_query(query_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("query_unknown", saved["query_state"])
            self.assertEqual(
                {
                    "status": "idle",
                    "ppt_status": "failed",
                    "ppt_last_message": "请补充目标行业",
                },
                saved["query_origin"],
            )

    def test_query_unknown_same_failed_snapshot_cannot_resubmit(self):
        class Client:
            def __init__(self):
                self.called = False

            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "ppt_status": "failed",
                    "ppt_last_message": "请补充目标行业",
                }

            def async_chat(self, _session_id, _input_type, _payload):
                self.called = True
                return {}

        state = {
            "session_id": "s1",
            "query_state": "query_unknown",
            "pending_query": "请继续生成，并补充实施案例",
            "query_origin": {
                "status": "idle",
                "ppt_status": "failed",
                "ppt_last_message": "请补充目标行业",
            },
        }
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaisesRegex(main.APIError, "结果未知"):
                    main.cmd_query(query_args(state_path))

            self.assertFalse(client.called)
            saved = main.load_state(state_path)
            self.assertEqual("query_unknown", saved["query_state"])
            self.assertIn("pending_query", saved)

    def test_query_malformed_2xx_enters_unknown_and_cannot_resubmit(self):
        latest = {
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }

        class MalformedClient(main.PPTClient):
            def __init__(self):
                self.host = "https://example.com"
                self.token = "token"

            def get_session_status(self, _session_id):
                return latest

        class RetryClient:
            def __init__(self):
                self.called = False

            def get_session_status(self, _session_id):
                return latest

            def async_chat(self, _session_id, _input_type, _payload):
                self.called = True
                return {}

        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"{invalid-json"
        state = {"session_id": "s1", **latest}
        with temporary_state(state) as state_path:
            with mock.patch.object(
                main, "PPTClient", return_value=MalformedClient()
            ):
                with mock.patch.object(
                    main.request, "urlopen", return_value=response
                ):
                    with self.assertRaisesRegex(main.APIError, "合法 JSON"):
                        main.cmd_query(query_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("query_unknown", saved["query_state"])

            retry_client = RetryClient()
            with mock.patch.object(
                main, "PPTClient", return_value=retry_client
            ):
                with self.assertRaisesRegex(main.APIError, "结果未知"):
                    main.cmd_query(query_args(state_path))
            self.assertFalse(retry_client.called)

    def test_query_http_success_is_saved_before_status_query(self):
        class Client:
            def __init__(self):
                self.status_calls = 0

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return {
                        "status": "idle",
                        "ppt_status": "failed",
                        "ppt_last_message": "请补充目标行业",
                    }
                raise main.APIError("状态查询超时")

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "query-message"}

        state = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }
        with temporary_state(state) as state_path:
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with self.assertRaisesRegex(main.APIError, "状态查询超时"):
                    main.cmd_query(query_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual("submitted", saved["query_state"])
            self.assertEqual("query-message", saved["message_id"])
            self.assertIn("pending_query", saved)

    def test_query_success_uses_only_configured_three_post_checks(self):
        class Client:
            def __init__(self):
                self.status_calls = 0

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return {
                        "status": "idle",
                        "ppt_status": "failed",
                        "ppt_last_message": "请补充目标行业",
                    }
                return {"status": "running", "is_finished": False}

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "query-message"}

        with temporary_state({"session_id": "s1"}) as state_path:
            args = query_args(state_path)
            args.max_polls = 3
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_query(args))

            self.assertEqual(4, client.status_calls)

    def test_query_http_success_old_snapshot_blocks_second_submission(self):
        class Client:
            def __init__(self):
                self.calls = 0
                self.status_calls = 0

            def get_session_status(self, _session_id):
                self.status_calls += 1
                return {
                    "status": "idle",
                    "ppt_status": "failed",
                    "ppt_last_message": "请补充目标行业",
                }

            def async_chat(self, _session_id, _input_type, _payload):
                self.calls += 1
                return {"message_id": f"m{self.calls}"}

        state = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    args = query_args(state_path)
                    args.max_polls = 3
                    self.assertEqual(0, main.cmd_query(args))
                self.assertEqual(4, client.status_calls)
                with self.assertRaises(main.APIError):
                    main.cmd_query(query_args(state_path))

            self.assertEqual(1, client.calls)
            saved = main.load_state(state_path)
            self.assertEqual("submitted", saved["query_state"])
            self.assertIn("query_origin", saved)

    def test_query_handles_new_select_mode(self):
        class Client:
            def __init__(self):
                self.status_calls = 0
                self.stop_calls = 0

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return {
                        "status": "idle",
                        "ppt_status": "failed",
                        "ppt_last_message": "请补充目标行业",
                    }
                if self.status_calls == 2:
                    return select_mode_status()
                return {"status": "terminated", "is_finished": False}

            def async_chat(self, _session_id, _input_type, _payload):
                return {"message_id": "query-message"}

            def stop_session(self, _session_id):
                self.stop_calls += 1
                return {}

        state = {
            "session_id": "s1",
            "status": "idle",
            "ppt_status": "failed",
            "ppt_last_message": "请补充目标行业",
        }
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_query(query_args(state_path)))

            saved = main.load_state(state_path)
            self.assertEqual(1, client.stop_calls)
            self.assertEqual("awaiting_answer", saved["intervention_state"])
            self.assertIn("pending_ask_user_info", saved)

    def test_status_handles_new_select_mode(self):
        class Client:
            def __init__(self):
                self.status_calls = 0
                self.stop_calls = 0

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return select_mode_status()
                return {"status": "terminated", "is_finished": False}

            def stop_session(self, _session_id):
                self.stop_calls += 1
                return {}

        with temporary_state({"session_id": "s1"}) as state_path:
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                stop_max_polls=1,
            )
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_status(args))

            saved = main.load_state(state_path)
            self.assertEqual(1, client.stop_calls)
            self.assertEqual("awaiting_answer", saved["intervention_state"])

    def test_query_retry_checks_running_status_before_resubmitting(self):
        class Client:
            def __init__(self):
                self.called = False

            def get_session_status(self, _session_id):
                return {"status": "running", "is_finished": False}

            def async_chat(self, _session_id, _input_type, _payload):
                self.called = True
                return {}

        state = {
            "session_id": "s1",
            "query_state": "query_failed",
            "pending_query": "请继续生成，并补充实施案例",
            "query_error": "请求超时",
        }
        with temporary_state(state) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaises(main.APIError):
                    main.cmd_query(query_args(state_path))

            self.assertFalse(client.called)
            saved = main.load_state(state_path)
            self.assertEqual("submitted", saved["query_state"])
            self.assertNotIn("pending_query", saved)
            self.assertNotIn("query_error", saved)

    def test_query_handles_select_mode_seen_before_submission(self):
        class Client:
            def __init__(self):
                self.status_calls = 0
                self.stop_calls = 0
                self.chat_calls = 0

            def get_session_status(self, _session_id):
                self.status_calls += 1
                if self.status_calls == 1:
                    return select_mode_status()
                return {"status": "terminated", "is_finished": False}

            def stop_session(self, _session_id):
                self.stop_calls += 1
                return {}

            def async_chat(self, _session_id, _input_type, _payload):
                self.chat_calls += 1
                return {}

        with temporary_state({"session_id": "s1"}) as state_path:
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_query(query_args(state_path)))

            saved = main.load_state(state_path)
            self.assertEqual(1, client.stop_calls)
            self.assertEqual(0, client.chat_calls)
            self.assertEqual("awaiting_answer", saved["intervention_state"])

    def test_query_requires_failed_ppt_with_last_message(self):
        class Client:
            def __init__(self, latest):
                self.latest = latest
                self.called = False

            def get_session_status(self, _session_id):
                return self.latest

            def async_chat(self, _session_id, _input_type, _payload):
                self.called = True
                return {}

        invalid_results = [
            {"status": "idle", "ppt_status": "success"},
            {"status": "idle", "ppt_status": "failed"},
            {"status": "running"},
        ]
        for latest in invalid_results:
            with self.subTest(latest=latest):
                with temporary_state({"session_id": "s1"}) as state_path:
                    client = Client(latest)
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with self.assertRaises(main.APIError):
                            main.cmd_query(query_args(state_path))
                    self.assertFalse(client.called)

    def test_export_rejects_unfinished_session_without_creating_task(self):
        class Client:
            def __init__(self, latest):
                self.latest = latest
                self.created = False

            def get_session_status(self, _session_id):
                return self.latest

            def create_export_task(self, _session_id):
                self.created = True
                return {"status": "queued", "generation": 1}

        statuses = [
            {"status": "running", "is_finished": False},
            {"status": "waiting_user_input", "is_finished": False},
            {"status": "terminated", "is_finished": False},
            {
                "status": "idle",
                "is_finished": True,
                "ppt_status": "failed",
                "ppt_last_message": "请补充目标行业",
            },
            {"status": "idle", "is_finished": True},
        ]
        for latest in statuses:
            with self.subTest(latest=latest):
                with tempfile.TemporaryDirectory() as directory:
                    state_path = pathlib.Path(directory) / "state.json"
                    state_path.write_text(
                        json.dumps({"session_id": "s1", "status": "idle"}),
                        encoding="utf-8",
                    )
                    client = Client(latest)
                    args = argparse.Namespace(
                        host=None,
                        token=None,
                        state_path=str(state_path),
                        poll_interval=0,
                        max_polls=1,
                    )
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with self.assertRaises(main.APIError):
                            main.cmd_export(args)
                    self.assertFalse(client.created)

    def test_export_allows_latest_idle_session(self):
        class Client:
            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

            def create_export_task(self, _session_id):
                return {
                    "status": "succeeded",
                    "generation": 1,
                    "download_url": "https://example.com",
                }

        with tempfile.TemporaryDirectory() as directory:
            state_path = pathlib.Path(directory) / "state.json"
            state_path.write_text(
                json.dumps({"session_id": "s1", "status": "running"}),
                encoding="utf-8",
            )
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=str(state_path),
                poll_interval=0,
                max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with mock.patch.object(
                    main,
                    "download_export",
                    return_value={
                        "local_path": str(
                            pathlib.Path(directory, "result.pptx").resolve()
                        ),
                        "file_size": 128,
                    },
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(0, main.cmd_export(args))

            saved = main.load_state(str(state_path))
            self.assertEqual(
                str(pathlib.Path(directory, "result.pptx").resolve()),
                saved["export"]["local_path"],
            )

    def test_export_recreates_task_when_saved_running_is_not_created_remotely(self):
        class Client:
            def __init__(self):
                self.get_calls = 0
                self.create_calls = 0

            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

            def get_export_task(self, _session_id):
                self.get_calls += 1
                return {"status": "not_created", "generation": 0}

            def create_export_task(self, _session_id):
                self.create_calls += 1
                return {
                    "status": "succeeded",
                    "generation": 1,
                    "download_url": "https://example.com/result",
                }

        with temporary_state(
            {
                "session_id": "s1",
                "export": {"status": "running", "generation": 1},
            }
        ) as state_path:
            client = Client()
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    return_value={
                        "local_path": str(
                            pathlib.Path(state_path).with_name("result.pptx").resolve()
                        ),
                        "file_size": 128,
                    },
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(0, main.cmd_export(args))

            self.assertEqual(1, client.get_calls)
            self.assertEqual(1, client.create_calls)

    def test_status_success_automatically_exports_and_downloads(self):
        class Client:
            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

            def create_export_task(self, _session_id):
                return {
                    "status": "succeeded",
                    "generation": 1,
                    "download_url": "https://example.com/result",
                    "file_name": "result.pptx",
                }

        with temporary_state({"session_id": "s1"}) as state_path:
            local_path = str(
                pathlib.Path(state_path).with_name("result.pptx").resolve()
            )
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                stop_max_polls=1,
                export_max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with mock.patch.object(
                    main,
                    "download_export",
                    return_value={
                        "local_path": local_path,
                        "file_size": 128,
                    },
                ):
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        self.assertEqual(0, main.cmd_status(args))

            saved = main.load_state(state_path)
            self.assertEqual(local_path, saved["export"]["local_path"])
            self.assertEqual(
                local_path,
                json.loads(output.getvalue())["export"]["local_path"],
            )

    def test_status_reuses_existing_local_export(self):
        class Client:
            def __init__(self):
                self.export_calls = 0

            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

            def create_export_task(self, _session_id):
                self.export_calls += 1
                raise AssertionError("不应重复创建导出任务")

            def get_export_task(self, _session_id):
                self.export_calls += 1
                raise AssertionError("不应重复查询导出任务")

        with tempfile.TemporaryDirectory() as directory:
            local_path = pathlib.Path(directory, "existing.pptx")
            local_path.write_bytes(b"existing")
            state_path = str(pathlib.Path(directory, "state.json"))
            main.save_state(
                {
                    "session_id": "s1",
                    "export": {
                        "status": "succeeded",
                        "generation": 1,
                        "local_path": str(local_path),
                        "file_size": local_path.stat().st_size,
                    },
                },
                state_path,
            )
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                stop_max_polls=1,
                export_max_polls=1,
            )
            client = Client()
            with mock.patch.object(main, "PPTClient", return_value=client):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(0, main.cmd_status(args))

            self.assertEqual(0, client.export_calls)

    def test_status_retries_saved_success_download_without_new_export(self):
        class Client:
            def get_session_status(self, _session_id):
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

            def create_export_task(self, _session_id):
                raise AssertionError("不应重复创建已成功的导出任务")

            def get_export_task(self, _session_id):
                raise AssertionError("不应重复查询已成功的导出任务")

        with temporary_state(
            {
                "session_id": "s1",
                "export": {
                    "status": "succeeded",
                    "generation": 1,
                    "download_url": "https://example.com/result",
                    "file_name": "result.pptx",
                },
            }
        ) as state_path:
            local_path = str(
                pathlib.Path(state_path).with_name("result.pptx").resolve()
            )
            args = argparse.Namespace(
                host=None,
                token=None,
                state_path=state_path,
                poll_interval=0,
                stop_max_polls=1,
                export_max_polls=1,
            )
            with mock.patch.object(main, "PPTClient", return_value=Client()):
                with mock.patch.object(
                    main,
                    "download_export",
                    return_value={
                        "local_path": local_path,
                        "file_size": 128,
                    },
                ) as download:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(0, main.cmd_status(args))

            download.assert_called_once()
            saved = main.load_state(state_path)
            self.assertEqual(local_path, saved["export"]["local_path"])

    def test_export_parser_recognizes_force_and_documents_semantics(self):
        captured = []
        with mock.patch.object(
            main.sys, "argv", ["main.py", "export", "--force"]
        ):
            with mock.patch.object(
                main,
                "cmd_export",
                side_effect=lambda args: captured.append(args) or 0,
            ):
                self.assertEqual(0, main.main())

        self.assertTrue(captured[0].force)

        output = io.StringIO()
        with mock.patch.object(
            main.sys, "argv", ["main.py", "export", "--help"]
        ):
            with contextlib.redirect_stdout(output):
                with self.assertRaises(SystemExit) as raised:
                    main.main()
        self.assertEqual(0, raised.exception.code)
        self.assertIn("--force", output.getvalue())
        self.assertIn(
            "请求强制重新导出；最新任务为终态时新建代次，"
            "排队或运行中时复用活动代次",
            output.getvalue(),
        )

    def test_force_export_bypasses_local_reuse_and_switches_after_download(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    },
                ],
                force_result={"status": "queued", "generation": 2},
            )

            def download(result, session_id, saved_state_path):
                before_download = main.load_state(saved_state_path)
                self.assertEqual(1, before_download["export"]["generation"])
                self.assertEqual(
                    2,
                    before_download["force_export_claimed_generation"],
                )
                self.assertEqual(b"old-pptx", old_path.read_bytes())
                return successful_force_download(directory)(
                    result, session_id, saved_state_path
                )

            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main, "download_export", side_effect=download
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0, main.cmd_export(export_args(state_path, force=True))
                        )

            saved = main.load_state(state_path)
            self.assertEqual(1, client.force_calls)
            self.assertEqual(0, client.ordinary_create_calls)
            self.assertEqual(2, saved["export"]["generation"])
            self.assertEqual("none", saved["force_export_state"])
            self.assertNotIn("force_export", saved)
            self.assertNotIn("force_export_baseline_generation", saved)
            self.assertNotIn("force_export_claimed_generation", saved)
            self.assertNotIn("force_export_schema_version", saved)
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_force_export_explicit_submission_failure_preserves_old_export(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    }
                ],
                force_error=main.APIError(
                    "force 参数被拒绝 https://example.com/private"
                    "?token=secret-token",
                    outcome_unknown=False,
                ),
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaises(main.APIError) as raised:
                    main.cmd_export(export_args(state_path, force=True))

            self.assertFalse(raised.exception.outcome_unknown)
            self.assertNotIn("https://", raised.exception.message)
            self.assertNotIn("secret-token", raised.exception.message)
            saved = main.load_state(state_path)
            self.assertEqual("force_export_failed", saved["force_export_state"])
            self.assertEqual(1, saved["force_export_schema_version"])
            self.assertIn("force 参数被拒绝", saved["force_export_error"])
            self.assertEqual(1, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())
            self.assertEqual(1, client.force_calls)

    def test_force_export_terminal_failure_preserves_old_export_and_result(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    }
                ],
                force_result={
                    "status": "failed",
                    "generation": 2,
                    "error_message": (
                        "渲染失败 https://example.com/private"
                        "?token=secret-token"
                    ),
                },
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaisesRegex(main.APIError, "渲染失败"):
                    main.cmd_export(export_args(state_path, force=True))

            saved = main.load_state(state_path)
            self.assertEqual("force_export_failed", saved["force_export_state"])
            self.assertEqual(2, saved["force_export"]["generation"])
            self.assertEqual("failed", saved["force_export"]["status"])
            self.assertIn("渲染失败", saved["force_export_error"])
            self.assertNotIn("https://", saved["force_export_error"])
            self.assertNotIn(
                "secret-token",
                saved["force_export"]["error_message"],
            )
            self.assertEqual(1, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_force_export_download_failure_keeps_recoverable_force_result(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    }
                ],
                force_result={
                    "status": "succeeded",
                    "generation": 2,
                    "download_url": "https://example.com/new",
                },
            )
            download_attempts = 0

            def download(result, session_id, saved_state_path):
                nonlocal download_attempts
                download_attempts += 1
                if download_attempts == 1:
                    raise main.APIError(
                        "下载中断 https://example.com/private"
                        "?token=secret-token"
                    )
                return successful_force_download(
                    directory,
                    claimed_generation=2,
                )(result, session_id, saved_state_path)

            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main, "download_export", side_effect=download
                ):
                    with self.assertRaises(main.APIError) as raised:
                        main.cmd_export(export_args(state_path, force=True))
                    self.assertIn("下载中断", raised.exception.message)
                    self.assertNotIn("https://", raised.exception.message)
                    self.assertNotIn("secret-token", raised.exception.message)

                    failed = main.load_state(state_path)
                    self.assertEqual(
                        "force_export_polling",
                        failed["force_export_state"],
                    )
                    self.assertEqual("succeeded", failed["force_export"]["status"])
                    self.assertEqual(2, failed["force_export"]["generation"])
                    self.assertEqual(
                        2,
                        failed["force_export_claimed_generation"],
                    )
                    self.assertIn("下载中断", failed["force_export_error"])
                    self.assertNotIn("https://", failed["force_export_error"])
                    self.assertNotIn(
                        "secret-token",
                        failed["force_export_error"],
                    )
                    self.assertEqual(1, failed["export"]["generation"])
                    self.assertEqual(b"old-pptx", old_path.read_bytes())

                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0,
                            main.cmd_export(export_args(state_path, force=True)),
                        )

            saved = main.load_state(state_path)
            self.assertEqual(2, saved["export"]["generation"])
            self.assertEqual(2, download_attempts)
            self.assertEqual(1, client.force_calls)
            self.assertEqual(1, client.export_get_calls)
            self.assertNotIn("force_export_error", saved)
            self.assertNotIn("force_export_claimed_generation", saved)

    def test_force_export_poll_does_not_accept_a_different_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                ],
                force_result={"status": "queued", "generation": 2},
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(main, "download_export") as download:
                    with self.assertRaises(main.APIError) as raised:
                        main.cmd_export(export_args(state_path, force=True))

            self.assertTrue(raised.exception.outcome_unknown)
            download.assert_not_called()
            saved = main.load_state(state_path)
            self.assertEqual("force_export_unknown", saved["force_export_state"])
            self.assertEqual(1, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_force_export_generation_drift_stays_bound_across_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    {"status": "running", "generation": 3},
                    {
                        "status": "succeeded",
                        "generation": 3,
                        "download_url": "https://example.com/other",
                    },
                ],
                force_result={"status": "queued", "generation": 2},
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(main, "download_export") as download:
                    for _index in range(2):
                        with self.assertRaises(main.APIError) as raised:
                            main.cmd_export(export_args(state_path, force=True))
                        self.assertTrue(raised.exception.outcome_unknown)

            download.assert_not_called()
            saved = main.load_state(state_path)
            self.assertEqual(1, client.force_calls)
            self.assertEqual(3, client.export_get_calls)
            self.assertEqual("force_export_unknown", saved["force_export_state"])
            self.assertEqual(2, saved["force_export_claimed_generation"])
            self.assertEqual(2, saved["force_export"]["generation"])
            self.assertEqual("queued", saved["force_export"]["status"])
            self.assertEqual(1, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_claimed_force_export_read_failure_recovers_only_same_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    main.APIError("轮询查询失败"),
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    },
                ],
                force_result={"status": "queued", "generation": 2},
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(
                        directory,
                        claimed_generation=2,
                    ),
                ):
                    with self.assertRaises(main.APIError) as raised:
                        main.cmd_export(export_args(state_path, force=True))
                    self.assertTrue(raised.exception.outcome_unknown)
                    failed = main.load_state(state_path)
                    self.assertEqual(
                        "force_export_unknown",
                        failed["force_export_state"],
                    )
                    self.assertEqual(
                        2,
                        failed["force_export_claimed_generation"],
                    )
                    self.assertEqual(2, failed["force_export"]["generation"])
                    self.assertIn(
                        "轮询查询失败",
                        failed["force_export_error"],
                    )

                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0,
                            main.cmd_export(export_args(state_path, force=True)),
                        )

            self.assertEqual(1, client.force_calls)
            self.assertEqual(2, main.load_state(state_path)["export"]["generation"])

    def test_force_export_ambiguous_post_reconciles_new_generation_once(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    {"status": "queued", "generation": 2},
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    },
                ],
                force_error=main.APIError(
                    "响应不可解析", outcome_unknown=True
                ),
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(
                        directory,
                        claimed_generation=2,
                    ),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0, main.cmd_export(export_args(state_path, force=True))
                        )

            saved = main.load_state(state_path)
            self.assertEqual(1, client.force_calls)
            self.assertEqual(3, client.export_get_calls)
            self.assertEqual(2, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_force_export_ambiguous_equal_terminal_stays_unknown_without_repost(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            terminal = {
                "status": "succeeded",
                "generation": 1,
                "download_url": "https://example.com/old",
            }
            client = ScriptedForceClient(
                [terminal, terminal, terminal],
                force_error=main.APIError("请求超时", outcome_unknown=True),
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                for _index in range(2):
                    with self.assertRaises(main.APIError) as raised:
                        main.cmd_export(export_args(state_path, force=True))
                    self.assertTrue(raised.exception.outcome_unknown)

            saved = main.load_state(state_path)
            self.assertEqual(1, client.force_calls)
            self.assertEqual(3, client.export_get_calls)
            self.assertEqual("force_export_unknown", saved["force_export_state"])
            self.assertIn("不要重复提交", raised.exception.message)
            self.assertEqual(1, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_repeated_force_export_recovers_pending_before_session_query(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_state": "force_export_unknown",
                    "force_export_baseline_generation": 1,
                    "force_export_error": "请求超时",
                },
            )
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    }
                ]
            )
            client.get_session_status = mock.Mock(
                side_effect=main.APIError("会话查询暂时失败")
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(directory),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0, main.cmd_export(export_args(state_path, force=True))
                        )

            client.get_session_status.assert_not_called()
            self.assertEqual(0, client.force_calls)
            self.assertEqual(2, main.load_state(state_path)["export"]["generation"])

    def test_submitting_force_export_recovers_without_reposting(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_state": "force_export_submitting",
                    "force_export_baseline_generation": 1,
                },
            )
            client = ScriptedForceClient(
                [
                    {"status": "running", "generation": 2},
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    },
                ]
            )
            client.get_session_status = mock.Mock(
                side_effect=AssertionError("不应查询会话状态")
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(
                        directory,
                        claimed_generation=2,
                    ),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0,
                            main.cmd_export(export_args(state_path, force=True)),
                        )

            client.get_session_status.assert_not_called()
            self.assertEqual(0, client.force_calls)
            self.assertEqual(2, main.load_state(state_path)["export"]["generation"])

    def test_force_export_ambiguous_equal_active_is_claimed_and_completed(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    {"status": "running", "generation": 1},
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/refreshed",
                    },
                ],
                force_error=main.APIError("连接中断", outcome_unknown=True),
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(
                        directory,
                        content=b"refreshed",
                        claimed_generation=1,
                    ),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0, main.cmd_export(export_args(state_path, force=True))
                        )

            saved = main.load_state(state_path)
            self.assertEqual(1, client.force_calls)
            self.assertEqual("none", saved["force_export_state"])
            self.assertEqual(b"refreshed", pathlib.Path(
                saved["export"]["local_path"]
            ).read_bytes())

    def test_force_export_ambiguous_lower_generation_is_not_claimed(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(
                directory, generation=2
            )
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/old",
                    },
                    {"status": "running", "generation": 1},
                ],
                force_error=main.APIError("请求超时", outcome_unknown=True),
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(main, "download_export") as download:
                    with self.assertRaises(main.APIError) as raised:
                        main.cmd_export(export_args(state_path, force=True))

            self.assertTrue(raised.exception.outcome_unknown)
            download.assert_not_called()
            saved = main.load_state(state_path)
            self.assertEqual("force_export_unknown", saved["force_export_state"])
            self.assertEqual(2, saved["export"]["generation"])
            self.assertEqual(b"old-pptx", old_path.read_bytes())

    def test_force_export_reconcile_get_failure_preserves_unknown_outcome(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(directory)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                    },
                    main.APIError("查询失败", outcome_unknown=False),
                ],
                force_error=main.APIError("请求超时", outcome_unknown=True),
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaises(main.APIError) as raised:
                    main.cmd_export(export_args(state_path, force=True))

            self.assertTrue(raised.exception.outcome_unknown)
            saved = main.load_state(state_path)
            self.assertEqual("force_export_unknown", saved["force_export_state"])
            self.assertIn("查询失败", saved["force_export_error"])
            self.assertEqual(1, client.force_calls)

    def test_status_recovers_force_polling_before_ordinary_export(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_state": "force_export_polling",
                    "force_export_baseline_generation": 1,
                    "force_export": {"status": "queued", "generation": 2},
                },
            )
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    }
                ]
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(directory),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(0, main.cmd_status(status_args(state_path)))

            saved = main.load_state(state_path)
            self.assertEqual(2, saved["export"]["generation"])
            self.assertEqual(0, client.force_calls)
            self.assertEqual(0, client.ordinary_create_calls)

    def test_status_recovers_pending_force_before_any_session_work(self):
        pending_states = [
            {
                "force_export_state": "force_export_polling",
                "force_export_baseline_generation": 1,
                "force_export_claimed_generation": 2,
                "force_export": {"status": "queued", "generation": 2},
            },
            {
                "force_export_state": "force_export_unknown",
                "force_export_baseline_generation": 1,
                "force_export_error": "请求超时",
            },
        ]
        for force_fields in pending_states:
            with self.subTest(force_state=force_fields["force_export_state"]):
                with tempfile.TemporaryDirectory() as directory:
                    state_path, _old_path = save_old_export_state(
                        directory,
                        force_fields=force_fields,
                    )
                    client = ScriptedForceClient(
                        [
                            {
                                "status": "succeeded",
                                "generation": 2,
                                "download_url": "https://example.com/new",
                            }
                        ]
                    )
                    client.get_session_status = mock.Mock(
                        side_effect=main.APIError("会话查询失败")
                    )
                    client.stop_session = mock.Mock(
                        side_effect=AssertionError("不应停止会话")
                    )
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with mock.patch.object(
                            main,
                            "download_export",
                            side_effect=successful_force_download(
                                directory,
                                claimed_generation=2,
                            ),
                        ):
                            with contextlib.redirect_stdout(io.StringIO()):
                                self.assertEqual(
                                    0,
                                    main.cmd_status(status_args(state_path)),
                                )

                    client.get_session_status.assert_not_called()
                    client.stop_session.assert_not_called()
                    self.assertEqual(0, client.force_calls)
                    self.assertEqual(
                        2,
                        main.load_state(state_path)["export"]["generation"],
                    )

    def test_status_reconciles_force_unknown_before_ordinary_export(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_state": "force_export_unknown",
                    "force_export_baseline_generation": 1,
                    "force_export_error": "请求超时",
                },
            )
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    }
                ]
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(directory),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(0, main.cmd_status(status_args(state_path)))

            saved = main.load_state(state_path)
            self.assertEqual(2, saved["export"]["generation"])
            self.assertEqual(1, client.export_get_calls)
            self.assertEqual(0, client.force_calls)
            self.assertEqual(0, client.ordinary_create_calls)

    def test_ordinary_export_recovers_all_pending_force_states(self):
        cases = [
            (
                {
                    "force_export_state": "force_export_submitting",
                    "force_export_baseline_generation": 1,
                },
                [{"status": "running", "generation": 2}],
            ),
            (
                {
                    "force_export_state": "force_export_unknown",
                    "force_export_baseline_generation": 1,
                    "force_export_error": "请求超时",
                },
                [{"status": "running", "generation": 2}],
            ),
            (
                {
                    "force_export_state": "force_export_polling",
                    "force_export_baseline_generation": 1,
                    "force_export_claimed_generation": 2,
                    "force_export": {
                        "status": "queued",
                        "generation": 2,
                    },
                },
                [],
            ),
        ]
        for force_fields, export_gets in cases:
            with self.subTest(force_state=force_fields["force_export_state"]):
                with tempfile.TemporaryDirectory() as directory:
                    state_path, _old_path = save_old_export_state(
                        directory,
                        force_fields=force_fields,
                    )
                    client = ScriptedForceClient(export_gets)
                    client.get_session_status = mock.Mock(
                        side_effect=AssertionError(
                            "pending force 不应查询会话状态"
                        )
                    )
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with contextlib.redirect_stdout(io.StringIO()):
                            args = export_args(state_path, force=False)
                            args.max_polls = 0
                            self.assertEqual(
                                0,
                                main.cmd_export(args),
                            )

                    saved = main.load_state(state_path)
                    self.assertEqual(
                        "force_export_polling",
                        saved["force_export_state"],
                    )
                    self.assertEqual(
                        2,
                        saved["force_export_claimed_generation"],
                    )
                    self.assertEqual(0, client.ordinary_create_calls)
                    self.assertEqual(0, client.force_calls)
                    client.get_session_status.assert_not_called()

    def test_force_download_uses_generation_unique_path_for_same_file_name(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, old_path = save_old_export_state(directory)
            old_named_path = pathlib.Path(directory, "deck.pptx")
            old_named_path.write_bytes(b"old-deck")
            state = main.load_state(state_path)
            state["export"].update(
                {
                    "file_name": "deck.pptx",
                    "local_path": str(old_named_path.resolve()),
                    "file_size": old_named_path.stat().st_size,
                }
            )
            main.save_state(state, state_path)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                        "file_name": "deck.pptx",
                    }
                ],
                force_result={
                    "status": "succeeded",
                    "generation": 2,
                    "download_url": "https://example.com/new",
                    "file_name": "deck.pptx",
                },
            )
            response = io.BytesIO(b"new-deck")
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main.request, "urlopen", return_value=response
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0,
                            main.cmd_export(export_args(state_path, force=True)),
                        )

            saved = main.load_state(state_path)
            expected = pathlib.Path(directory, "deck.generation-2.pptx")
            self.assertEqual(b"old-deck", old_named_path.read_bytes())
            self.assertEqual(b"new-deck", expected.read_bytes())
            self.assertEqual(str(expected.resolve()), saved["export"]["local_path"])
            self.assertNotEqual(old_path.resolve(), expected.resolve())

    def test_force_unique_download_does_not_corrupt_old_state_on_save_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(directory)
            old_named_path = pathlib.Path(directory, "deck.pptx")
            old_named_path.write_bytes(b"old-deck")
            state = main.load_state(state_path)
            state["export"].update(
                {
                    "file_name": "deck.pptx",
                    "local_path": str(old_named_path.resolve()),
                    "file_size": old_named_path.stat().st_size,
                }
            )
            main.save_state(state, state_path)
            client = ScriptedForceClient(
                [
                    {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/old",
                        "file_name": "deck.pptx",
                    }
                ],
                force_result={
                    "status": "succeeded",
                    "generation": 2,
                    "download_url": "https://example.com/new",
                    "file_name": "deck.pptx",
                },
            )
            real_save_state = main.save_state

            def fail_final_save(candidate, path):
                if (
                    candidate.get("force_export_state") == "none"
                    and candidate.get("export", {}).get("generation") == 2
                ):
                    raise OSError("最终状态保存失败")
                return real_save_state(candidate, path)

            response = io.BytesIO(b"new-deck")
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main.request, "urlopen", return_value=response
                ):
                    with mock.patch.object(
                        main, "save_state", side_effect=fail_final_save
                    ):
                        with self.assertRaisesRegex(
                            OSError, "最终状态保存失败"
                        ):
                            main.cmd_export(
                                export_args(state_path, force=True)
                            )

            persisted = main.load_state(state_path)
            self.assertEqual(1, persisted["export"]["generation"])
            self.assertEqual(
                str(old_named_path.resolve()),
                persisted["export"]["local_path"],
            )
            self.assertEqual(b"old-deck", old_named_path.read_bytes())
            generated = pathlib.Path(
                directory, "deck.generation-2.pptx"
            )
            if generated.exists():
                self.assertEqual(b"new-deck", generated.read_bytes())

    def test_pending_force_schema_rejects_invalid_generation_relationships(self):
        invalid_states = [
            {
                "force_export_state": "force_export_polling",
                "force_export_baseline_generation": 2,
                "force_export_claimed_generation": 1,
                "force_export": {"status": "queued", "generation": 1},
            },
            {
                "force_export_state": "force_export_polling",
                "force_export_baseline_generation": 1,
                "force_export_claimed_generation": 2,
                "force_export": {"status": "queued", "generation": 3},
            },
        ]
        for force_fields in invalid_states:
            with self.subTest(force_fields=force_fields):
                with tempfile.TemporaryDirectory() as directory:
                    state_path, _old_path = save_old_export_state(
                        directory,
                        force_fields=force_fields,
                    )
                    client = ScriptedForceClient([])
                    client.get_session_status = mock.Mock(
                        side_effect=AssertionError("不应查询会话")
                    )
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with mock.patch.object(main, "download_export") as download:
                            with self.assertRaises(main.APIError) as raised:
                                main.cmd_export(
                                    export_args(state_path, force=False)
                                )

                    self.assertTrue(raised.exception.outcome_unknown)
                    download.assert_not_called()
                    self.assertEqual(0, client.force_calls)
                    self.assertEqual(0, client.ordinary_create_calls)
                    client.get_session_status.assert_not_called()
                    saved = main.load_state(state_path)
                    self.assertEqual(
                        "force_export_unknown",
                        saved["force_export_state"],
                    )
                    self.assertEqual(1, saved["export"]["generation"])

    def test_unknown_force_state_fails_closed_without_network_or_download(self):
        for invalid_state in ["future_state", [], 123]:
            with self.subTest(invalid_state=invalid_state):
                with tempfile.TemporaryDirectory() as directory:
                    state_path, _old_path = save_old_export_state(
                        directory,
                        force_fields={"force_export_state": invalid_state},
                    )
                    client = ScriptedForceClient([])
                    client.get_session_status = mock.Mock(
                        side_effect=AssertionError("不应查询会话")
                    )
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with mock.patch.object(
                            main, "download_export"
                        ) as download:
                            with self.assertRaises(main.APIError) as raised:
                                main.cmd_export(
                                    export_args(state_path, force=False)
                                )

                    self.assertTrue(raised.exception.outcome_unknown)
                    download.assert_not_called()
                    client.get_session_status.assert_not_called()
                    saved = main.load_state(state_path)
                    self.assertEqual(
                        "force_export_unknown",
                        saved["force_export_state"],
                    )
                    self.assertEqual(1, saved["export"]["generation"])

    def test_missing_force_state_with_pending_fields_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_baseline_generation": 1,
                    "force_export": {"status": "queued", "generation": 2},
                },
            )
            client = ScriptedForceClient([])
            client.get_session_status = mock.Mock(
                side_effect=AssertionError("不应查询会话")
            )
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaises(main.APIError) as raised:
                    main.cmd_export(export_args(state_path, force=False))

            self.assertTrue(raised.exception.outcome_unknown)
            client.get_session_status.assert_not_called()
            saved = main.load_state(state_path)
            self.assertEqual("force_export_unknown", saved["force_export_state"])
            self.assertEqual(1, saved["export"]["generation"])

    def test_legacy_polling_backfills_only_claimable_generation(self):
        cases = [
            (
                {"status": "queued", "generation": 3},
                True,
            ),
            (
                {"status": "running", "generation": 3},
                True,
            ),
            (
                {"status": "queued", "generation": 1},
                False,
            ),
            (
                {"status": "not_created", "generation": 0},
                False,
            ),
        ]
        for force_export, accepted in cases:
            with self.subTest(force_export=force_export, accepted=accepted):
                with tempfile.TemporaryDirectory() as directory:
                    state_path, _old_path = save_old_export_state(
                        directory,
                        force_fields={
                            "force_export_state": "force_export_polling",
                            "force_export_baseline_generation": 2,
                            "force_export": force_export,
                        },
                        generation=2,
                    )
                    client = ScriptedForceClient([])
                    client.get_session_status = mock.Mock(
                        side_effect=AssertionError("不应查询会话")
                    )
                    with mock.patch.object(
                        main, "PPTClient", return_value=client
                    ):
                        with contextlib.redirect_stdout(io.StringIO()):
                            if accepted:
                                args = export_args(
                                    state_path, force=False
                                )
                                args.max_polls = 0
                                self.assertEqual(
                                    0,
                                    main.cmd_export(args),
                                )
                            else:
                                with self.assertRaises(main.APIError) as raised:
                                    main.cmd_export(
                                        export_args(
                                            state_path, force=False
                                        )
                                    )
                                self.assertTrue(
                                    raised.exception.outcome_unknown
                                )

                    saved = main.load_state(state_path)
                    if accepted:
                        self.assertEqual(
                            3,
                            saved["force_export_claimed_generation"],
                        )
                        self.assertEqual(
                            "force_export_polling",
                            saved["force_export_state"],
                        )
                    else:
                        self.assertEqual(
                            "force_export_unknown",
                            saved["force_export_state"],
                        )
                        self.assertNotIn(
                            "force_export_claimed_generation",
                            saved,
                        )

    def test_legacy_polling_same_generation_succeeded_is_downloaded(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_state": "force_export_polling",
                    "force_export_baseline_generation": 1,
                    "force_export": {
                        "status": "succeeded",
                        "generation": 1,
                        "download_url": "https://example.com/refreshed",
                    },
                },
            )
            client = ScriptedForceClient([])
            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(
                        directory,
                        claimed_generation=1,
                    ),
                ):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(
                            0,
                            main.cmd_export(export_args(state_path)),
                        )

            saved = main.load_state(state_path)
            self.assertEqual("none", saved["force_export_state"])
            self.assertEqual(1, saved["export"]["generation"])
            self.assertNotIn("force_export_schema_version", saved)
            self.assertEqual(0, client.export_get_calls)

    def test_legacy_polling_same_generation_failed_records_error(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_state": "force_export_polling",
                    "force_export_baseline_generation": 1,
                    "force_export": {
                        "status": "failed",
                        "generation": 1,
                        "error_message": "legacy failed",
                    },
                },
            )
            client = ScriptedForceClient([])
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaisesRegex(main.APIError, "legacy failed"):
                    main.cmd_export(export_args(state_path))

            saved = main.load_state(state_path)
            self.assertEqual(
                "force_export_failed",
                saved["force_export_state"],
            )
            self.assertEqual(1, saved["force_export_claimed_generation"])
            self.assertEqual("legacy failed", saved["force_export_error"])
            self.assertEqual(0, client.export_get_calls)

    def test_versioned_polling_without_claimed_generation_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(
                directory,
                force_fields={
                    "force_export_schema_version": 1,
                    "force_export_state": "force_export_polling",
                    "force_export_baseline_generation": 1,
                    "force_export": {
                        "status": "queued",
                        "generation": 2,
                    },
                },
            )
            client = ScriptedForceClient([])
            with mock.patch.object(main, "PPTClient", return_value=client):
                with self.assertRaises(main.APIError) as raised:
                    main.cmd_export(export_args(state_path))

            self.assertTrue(raised.exception.outcome_unknown)
            saved = main.load_state(state_path)
            self.assertEqual(
                "force_export_unknown",
                saved["force_export_state"],
            )
            self.assertNotIn("force_export_claimed_generation", saved)
            self.assertEqual(0, client.export_get_calls)

    def test_module_imports_when_platform_lock_modules_are_unavailable(self):
        original_import = __import__

        def import_without_platform_locks(name, *args, **kwargs):
            if name in {"fcntl", "msvcrt"}:
                raise ImportError(f"{name} unavailable")
            return original_import(name, *args, **kwargs)

        isolated_spec = importlib.util.spec_from_file_location(
            "raccoon_ppt_main_without_platform_locks",
            pathlib.Path(__file__).parents[1] / "scripts" / "main.py",
        )
        isolated_main = importlib.util.module_from_spec(isolated_spec)
        with mock.patch(
            "builtins.__import__",
            side_effect=import_without_platform_locks,
        ):
            isolated_spec.loader.exec_module(isolated_main)

        self.assertIsNone(isolated_main._fcntl)
        self.assertIsNone(isolated_main._msvcrt)
        with self.assertRaisesRegex(
            isolated_main.APIError,
            "不支持安全文件锁",
        ):
            isolated_main.select_file_lock_backend("nt")

    def test_windows_lock_backend_uses_nonblocking_one_byte_lock(self):
        class FakeMsvcrt:
            LK_NBLCK = 1
            LK_UNLCK = 2

            def __init__(self):
                self.calls = []

            def locking(self, descriptor, mode, size):
                self.calls.append((descriptor, mode, size))

        fake_msvcrt = FakeMsvcrt()
        with tempfile.TemporaryFile() as lock_file:
            with mock.patch.object(main, "_fcntl", None):
                with mock.patch.object(main, "_msvcrt", fake_msvcrt):
                    backend = main.select_file_lock_backend("nt")
                    main.acquire_file_lock(lock_file.fileno(), backend)
                    self.assertGreaterEqual(
                        main.os.fstat(lock_file.fileno()).st_size,
                        1,
                    )
                    main.release_file_lock(lock_file.fileno(), backend)

        self.assertEqual(
            [
                (mock.ANY, fake_msvcrt.LK_NBLCK, 1),
                (mock.ANY, fake_msvcrt.LK_UNLCK, 1),
            ],
            fake_msvcrt.calls,
        )

    def test_windows_lock_contention_uses_safe_retry_error(self):
        class BusyMsvcrt:
            LK_NBLCK = 1
            LK_UNLCK = 2

            @staticmethod
            def locking(_descriptor, mode, _size):
                if mode == BusyMsvcrt.LK_NBLCK:
                    raise OSError("locked")

        with tempfile.TemporaryDirectory() as directory:
            state_path = str(pathlib.Path(directory, "state.json"))
            with mock.patch.object(main, "_msvcrt", BusyMsvcrt):
                with mock.patch.object(
                    main,
                    "select_file_lock_backend",
                    return_value="windows",
                ):
                    with self.assertRaisesRegex(
                        main.APIError,
                        "该状态文件正在操作，请稍后重试",
                    ):
                        with main.state_command_lock(state_path):
                            self.fail("锁冲突时不应进入临界区")

    def test_save_state_atomically_persists_json_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = pathlib.Path(directory, "state.json")
            main.save_state({"session_id": "s1", "value": "完整"}, str(state_path))

            self.assertEqual(
                {"session_id": "s1", "value": "完整"},
                main.load_state(str(state_path)),
            )
            self.assertEqual(0o600, state_path.stat().st_mode & 0o777)

    def test_save_state_write_failure_preserves_old_json(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = pathlib.Path(directory, "state.json")
            main.save_state({"generation": 1}, str(state_path))
            with mock.patch.object(
                main.json,
                "dump",
                side_effect=OSError("写入失败"),
            ):
                with self.assertRaisesRegex(OSError, "写入失败"):
                    main.save_state({"generation": 2}, str(state_path))

            self.assertEqual(
                {"generation": 1},
                main.load_state(str(state_path)),
            )
            self.assertEqual([], list(pathlib.Path(directory).glob("*.tmp")))

    def test_save_state_replace_failure_preserves_old_json(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = pathlib.Path(directory, "state.json")
            main.save_state({"generation": 1}, str(state_path))
            with mock.patch.object(
                main.os,
                "replace",
                side_effect=OSError("替换失败"),
            ):
                with self.assertRaisesRegex(OSError, "替换失败"):
                    main.save_state({"generation": 2}, str(state_path))

            self.assertEqual(
                {"generation": 1},
                main.load_state(str(state_path)),
            )
            self.assertEqual([], list(pathlib.Path(directory).glob("*.tmp")))

    def test_same_state_concurrent_force_commands_submit_only_once(self):
        class ConcurrentClient(ScriptedForceClient):
            def __init__(self):
                super().__init__(
                    [
                        {
                            "status": "succeeded",
                            "generation": 1,
                            "download_url": "https://example.com/old",
                        },
                        {
                            "status": "succeeded",
                            "generation": 1,
                            "download_url": "https://example.com/old",
                        },
                    ],
                    force_result={
                        "status": "succeeded",
                        "generation": 2,
                        "download_url": "https://example.com/new",
                    },
                )
                self.first_session_call = threading.Event()
                self.release_first_call = threading.Event()
                self.session_calls = 0
                self.counter_lock = threading.Lock()

            def get_session_status(self, _session_id):
                with self.counter_lock:
                    self.session_calls += 1
                    call_number = self.session_calls
                if call_number == 1:
                    self.first_session_call.set()
                    if not self.release_first_call.wait(timeout=5):
                        raise AssertionError("并发测试等待超时")
                return {
                    "status": "idle",
                    "is_finished": True,
                    "ppt_status": "success",
                }

        with tempfile.TemporaryDirectory() as directory:
            state_path, _old_path = save_old_export_state(directory)
            client = ConcurrentClient()
            errors = []
            second_started = threading.Event()

            def invoke_force(mark_started=False):
                if mark_started:
                    second_started.set()
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        main.cmd_export(
                            argparse.Namespace(
                                host=None,
                                token=None,
                                state_path=state_path,
                                poll_interval=0,
                                max_polls=0,
                                force=True,
                            )
                        )
                except Exception as exc:
                    errors.append(exc)

            with mock.patch.object(main, "PPTClient", return_value=client):
                with mock.patch.object(
                    main,
                    "download_export",
                    side_effect=successful_force_download(
                        directory,
                        claimed_generation=2,
                    ),
                ):
                    first = threading.Thread(target=invoke_force)
                    second = threading.Thread(
                        target=invoke_force,
                        kwargs={"mark_started": True},
                    )
                    first.start()
                    self.assertTrue(
                        client.first_session_call.wait(timeout=5)
                    )
                    second.start()
                    self.assertTrue(second_started.wait(timeout=5))
                    time.sleep(0.05)
                    client.release_first_call.set()
                    first.join(timeout=5)
                    second.join(timeout=5)

            self.assertFalse(first.is_alive())
            self.assertFalse(second.is_alive())
            self.assertEqual(1, len(errors))
            self.assertIsInstance(errors[0], main.APIError)
            self.assertIn("正在操作", errors[0].message)
            self.assertEqual(1, client.force_calls)
            self.assertEqual(1, client.session_calls)
            saved = main.load_state(state_path)
            self.assertEqual("none", saved["force_export_state"])
            self.assertEqual(2, saved["export"]["generation"])


if __name__ == "__main__":
    unittest.main()
