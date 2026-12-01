"""离线单元测试：语义值编码、糖语法展开、结构配对、变量检查、剪贴板载荷。
运行: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from shadowbot_adapter import backend
from shadowbot_adapter.blocks import PROVEN_BLOCKS
from shadowbot_adapter.catalog import _extract_js_single_quoted, load_catalog, search_catalog, summarize_catalog
from shadowbot_adapter.client import ShadowbotClient
from shadowbot_adapter.paste import clipboard_payload
from shadowbot_adapter.spec import check_structure, validate_spec
from shadowbot_adapter.translate import SpecError, translate_spec
from shadowbot_adapter.values import decode_value, encode_value, infer_type


class TestValues(unittest.TestCase):
    def test_text(self):
        self.assertEqual(encode_value({"text": "hello"})["value"], "10:hello")

    def test_plain_string_is_text(self):
        self.assertEqual(encode_value("hello")["value"], "10:hello")

    def test_var(self):
        self.assertEqual(encode_value({"var": "x"})["value"], "11:x")

    def test_expr(self):
        self.assertEqual(encode_value({"expr": "1+1"})["value"], "13:1+1")

    def test_bool_becomes_expr(self):
        self.assertEqual(encode_value(True)["value"], "13:True")
        self.assertEqual(encode_value(False)["value"], "13:False")

    def test_number_becomes_expr(self):
        self.assertEqual(encode_value(42)["value"], "13:42")
        self.assertEqual(encode_value(0.5)["value"], "13:0.5")

    def test_raw_passthrough(self):
        self.assertEqual(encode_value({"raw": "10:x"})["value"], "10:x")

    def test_display_autofill(self):
        self.assertEqual(encode_value("==")["display"], "等于")
        self.assertIsNone(encode_value("random text")["display"])

    def test_roundtrip_decode(self):
        for sem in ({"text": "a"}, {"var": "v"}, {"expr": "e"}):
            self.assertEqual(decode_value(encode_value(sem)), sem)

    def test_list_literal_becomes_expr(self):
        enc = encode_value(["a", "b"])
        self.assertEqual(enc["value"], "13:['a', 'b']")

    def test_infer_type(self):
        from shadowbot_adapter.values import infer_type
        self.assertEqual(infer_type("x"), "str")
        self.assertEqual(infer_type({"text": "x"}), "str")
        self.assertEqual(infer_type(True), "bool")
        self.assertEqual(infer_type(3), "int")
        self.assertEqual(infer_type(0.5), "float")
        self.assertEqual(infer_type([1, 2]), "list")
        self.assertEqual(infer_type({"expr": "[1, 2, 3]"}), "list")
        self.assertEqual(infer_type({"expr": "{'a': 1}"}), "dict")
        self.assertEqual(infer_type({"expr": "len(x) + 1"}), "any")
        self.assertEqual(infer_type({"var": "x"}), "any")

    def test_set_type_inferred(self):
        spec = {"name": "t", "steps": [
            {"op": "set", "name": "items", "value": ["a", "b"]},
            {"op": "set", "name": "n", "value": 3},
            {"op": "set", "name": "s", "value": "txt"},
        ]}
        flow = translate_spec(spec)
        types = [b["inputs"]["value_type"]["value"] for b in flow["blocks"]]
        self.assertEqual(types, ["10:list", "10:int", "10:str"])

    def test_set_type_explicit_wins(self):
        spec = {"name": "t", "steps": [
            {"op": "set", "name": "x", "value": ["a"], "type": "any"},
        ]}
        flow = translate_spec(spec)
        self.assertEqual(flow["blocks"][0]["inputs"]["value_type"]["value"], "10:any")

    def test_infer_type_none_and_tuple_fallback(self):
        self.assertEqual(infer_type({"expr": "None"}), "any")
        self.assertEqual(infer_type({"expr": "(1, 2)"}), "any")
        self.assertEqual(infer_type(None), "str")

    def test_ambiguous_semantic_dict_raises(self):
        with self.assertRaises(ValueError):
            encode_value({"text": "a", "var": "b"})


class TestTranslate(unittest.TestCase):
    def test_sugar_expansion(self):
        spec = {
            "name": "t",
            "steps": [
                {"op": "log", "text": "hi"},
                {"op": "set", "name": "x", "value": {"expr": "1+1"}, "type": "int"},
                {"op": "if", "left": {"var": "x"}, "operator": "==", "right": 2},
                {"op": "log", "text": "yes"},
                {"op": "endif"},
            ],
        }
        flow = translate_spec(spec)
        names = [b["name"] for b in flow["blocks"]]
        self.assertEqual(names, ["programing.log", "programing.variable", "workflow.if", "programing.log", "workflow.endif"])
        ifblock = flow["blocks"][2]
        self.assertEqual(ifblock["inputs"]["operand1"]["value"], "11:x")
        self.assertEqual(ifblock["inputs"]["operand2"]["value"], "13:2")
        self.assertEqual(ifblock["inputs"]["operator"]["value"], "10:==")

    def test_raw_block_passthrough(self):
        spec = {
            "name": "t",
            "steps": [
                {"block": "email.send_email", "inputs": {"sender": "a@qq.com"}, "outputs": {}},
            ],
        }
        flow = translate_spec(spec)
        self.assertEqual(flow["blocks"][0]["name"], "email.send_email")
        self.assertEqual(flow["blocks"][0]["inputs"]["sender"]["value"], "10:a@qq.com")

    def test_outputs_string_shorthand(self):
        spec = {"name": "t", "steps": [{"op": "http", "url": "http://x", "out": "resp"}]}
        flow = translate_spec(spec)
        self.assertEqual(flow["blocks"][0]["outputs"]["http_response"]["name"], "resp")

    def test_unknown_op_suggests(self):
        spec = {"name": "t", "steps": [{"op": "iffs"}]}
        with self.assertRaises(SpecError) as cm:
            translate_spec(spec)
        self.assertIn("if", str(cm.exception))

    def test_forin_outputs(self):
        spec = {"name": "t", "steps": [
            {"op": "forin", "list": {"expr": "[1,2]"}, "item": "x", "index": "i"},
            {"op": "endloop"},
        ]}
        flow = translate_spec(spec)
        outs = flow["blocks"][0]["outputs"]
        self.assertEqual(outs["loop_item"]["name"], "x")
        self.assertEqual(outs["loop_index"]["name"], "i")


class TestValidate(unittest.TestCase):
    def test_structure_pairing_ok(self):
        names = ["workflow.if", "programing.log", "workflow.else", "programing.log", "workflow.endif"]
        self.assertEqual(check_structure(names), [])

    def test_unclosed_if(self):
        errors = check_structure(["workflow.if", "programing.log"])
        self.assertTrue(any(i["code"] == "unclosed_block" for i in errors))

    def test_mismatched_closer(self):
        errors = check_structure(["workflow.if", "workflow.endloop"])
        self.assertTrue(any(i["code"] == "unmatched_closer" for i in errors))

    def test_try_catch_pairing(self):
        names = ["programing.try", "programing.log", "programing.catch", "programing.endtry"]
        self.assertEqual(check_structure(names), [])

    def test_file_if_exist_is_if_opener(self):
        names = ["file.if_exist", "programing.log", "workflow.endif"]
        self.assertEqual(check_structure(names), [])

    def test_else_outside_if(self):
        errors = check_structure(["workflow.else"])
        self.assertTrue(any(i["code"] == "middle_outside_if" for i in errors))

    def test_break_outside_loop(self):
        errors = check_structure(["workflow.break"])
        self.assertTrue(any(i["code"] == "loop_control_outside_loop" for i in errors))

    def _valid_spec(self):
        return {
            "name": "test",
            "steps": [
                {"op": "set", "name": "a", "value": "1"},
                {"op": "set", "name": "b", "value": {"var": "a"}},
                {"op": "log", "text": {"expr": "f'{b}'"}},
            ],
        }

    def test_valid_spec_passes(self):
        issues, flow = validate_spec(self._valid_spec())
        errors = [i for i in issues if i["level"] == "error"]
        self.assertEqual(errors, [])
        self.assertIsNotNone(flow)

    def test_undefined_var_detected(self):
        spec = {"name": "t", "steps": [{"op": "set", "name": "b", "value": {"var": "missing"}}]}
        issues, _ = validate_spec(spec)
        self.assertTrue(any(i["code"] == "var_used_before_definition" for i in issues))

    def test_dotted_var_base_resolved(self):
        spec = {"name": "t", "steps": [
            {"op": "http", "url": "http://x", "out": "resp"},
            {"op": "json_parse", "text": {"var": "resp.content"}, "out": "j"},
        ]}
        issues, _ = validate_spec(spec)
        errors = [i for i in issues if i["level"] == "error"]
        self.assertEqual(errors, [])

    def test_unverified_block_warns_not_errors(self):
        spec = {"name": "t", "steps": [{"block": "excel.launch", "inputs": {}, "outputs": {"excel_instance": "e"}}]}
        issues, _ = validate_spec(spec)
        self.assertTrue(any(i["code"] == "unverified_block" and i["level"] == "warning" for i in issues))
        self.assertFalse(any(i["level"] == "error" for i in issues))

    def test_proven_block_no_warning(self):
        spec = {"name": "t", "steps": [{"op": "log", "text": "x"}]}
        issues, _ = validate_spec(spec)
        self.assertFalse(any(i["code"] == "unverified_block" for i in issues))
        self.assertIn("programing.log", PROVEN_BLOCKS)

    def test_region_and_finally_pairing(self):
        self.assertEqual(check_structure(["programing.region", "programing.log", "programing.endregion"]), [])
        unclosed = check_structure(["programing.region", "programing.log"])
        self.assertTrue(any(i["code"] == "unclosed_block" for i in unclosed))
        unmatched = check_structure(["programing.endregion"])
        self.assertTrue(any(i["code"] == "unmatched_closer" for i in unmatched))
        try_ok = ["programing.try", "programing.catch", "programing.finally", "programing.endtry"]
        self.assertEqual(check_structure(try_ok), [])
        fin_bad = check_structure(["programing.finally"])
        self.assertTrue(any(i["code"] == "catch_outside_try" for i in fin_bad))

    def test_extra_mac_toolbox_openers(self):
        self.assertEqual(check_structure(["web.element.foreach_element", "workflow.endloop"]), [])
        self.assertEqual(check_structure(["web.browser.element_display", "workflow.else", "workflow.endif"]), [])

    def test_catalog_validation_warnings(self):
        mock_cat = {
            "excel.launch": {
                "name": "excel.launch",
                "title": "打开/新建Excel",
                "description": "",
                "keywords": "",
                "in_mac_toolbox": True,
                "inputs": [{"name": "launch_way", "label": "启动方式", "type": "str", "required": True}],
                "outputs": [{"id": "excel_instance", "default_name": "excel_instance", "label": "Excel对象", "type": "any"}],
            }
        }
        bad_spec = {"name": "t", "steps": [
            {"block": "nonexistent.block", "inputs": {}},
            {"block": "excel.launch", "inputs": {"bad_arg": "x"}, "outputs": {"bad_out": "e"}},
        ]}
        issues, _ = validate_spec(bad_spec, catalog=mock_cat)
        codes = [i["code"] for i in issues]
        self.assertIn("unknown_block", codes)
        self.assertIn("unverified_block", codes)
        self.assertIn("unknown_input", codes)
        self.assertIn("unknown_output", codes)
        self.assertFalse(any(i["level"] == "error" for i in issues))

        ok_spec = {"name": "t", "steps": [
            {"block": "excel.launch", "inputs": {"launch_way": "create"}, "outputs": {"excel_instance": "e"}},
        ]}
        issues2, _ = validate_spec(ok_spec, catalog=mock_cat)
        codes2 = [i["code"] for i in issues2]
        self.assertEqual(codes2, ["unverified_block"])


class TestCatalog(unittest.TestCase):
    def test_extract_js_single_quoted(self):
        raw = r'\u4e2d\u6587\'\\a\nb\x41' + "'trailing"
        val, end = _extract_js_single_quoted(raw, 0)
        self.assertEqual(val, "中文'\\a\nbA")
        self.assertEqual(raw[end:], "trailing")

    def test_search_and_summarize_catalog(self):
        cat = {
            "excel.launch": {
                "name": "excel.launch", "title": "打开/新建Excel",
                "description": "操作Excel", "keywords": "excel", "in_mac_toolbox": True,
                "inputs": [], "outputs": [],
            },
            "win.only": {
                "name": "win.only", "title": "仅Windows积木",
                "description": "excel helper", "keywords": "", "in_mac_toolbox": False,
                "inputs": [], "outputs": [],
            },
            "programing.log": {
                "name": "programing.log", "title": "打印日志",
                "description": "", "keywords": "", "in_mac_toolbox": True,
                "inputs": [], "outputs": [],
            },
        }
        mac_hits = search_catalog(cat, query="excel", include_all=False)
        self.assertEqual([h["name"] for h in mac_hits], ["excel.launch"])
        all_hits = search_catalog(cat, query="excel", include_all=True)
        self.assertEqual([h["name"] for h in all_hits], ["excel.launch", "win.only"])
        summary = summarize_catalog(cat)
        self.assertEqual(summary["total_studio_blocks"], 3)
        self.assertEqual(summary["mac_toolbox_blocks"], 2)
        self.assertEqual(summary["families"]["excel"]["total"], 1)

    def test_load_catalog_missing_dir(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(load_catalog(Path(td) / "missing", cache_file=None), {})


class TestBackendPureLogic(unittest.TestCase):
    def test_flow_hash_stable_and_id_independent(self):
        spec = {"name": "t", "steps": [{"op": "log", "text": "hi"}, {"op": "set", "name": "x", "value": 1}]}
        blocks1 = translate_spec(spec)
        blocks2 = translate_spec(spec)
        # 两次翻译的随机 id 不同，但哈希必须一致（幂等跳过依赖它）
        self.assertNotEqual(blocks1["blocks"][0]["id"], blocks2["blocks"][0]["id"])
        from shadowbot_adapter.backend import flow_hash
        self.assertEqual(flow_hash(blocks1["blocks"]), flow_hash(blocks2["blocks"]))

    def test_flow_hash_changes_with_content(self):
        from shadowbot_adapter.backend import flow_hash
        spec = {"name": "t", "steps": [{"op": "log", "text": "hi"}]}
        spec2 = {"name": "t", "steps": [{"op": "log", "text": "changed"}]}
        self.assertNotEqual(
            flow_hash(translate_spec(spec)["blocks"]),
            flow_hash(translate_spec(spec2)["blocks"]),
        )

    def test_is_flow_populated(self):
        import tempfile
        from pathlib import Path
        from shadowbot_adapter.backend import is_flow_populated

        with tempfile.TemporaryDirectory() as td:
            robot = Path(td)
            self.assertFalse(is_flow_populated(robot))
            (robot / "main.pybx").write_bytes(b"x" * 600)
            self.assertTrue(is_flow_populated(robot))

        with tempfile.TemporaryDirectory() as td:
            robot = Path(td)
            (robot / ".dev").mkdir()
            (robot / ".dev" / "main.flow.json").write_text(json.dumps({"blocks": []}), encoding="utf-8")
            self.assertFalse(is_flow_populated(robot))
            (robot / ".dev" / "main.flow.json").write_text(json.dumps({"blocks": [{"a": 1}]}), encoding="utf-8")
            self.assertTrue(is_flow_populated(robot))

        with tempfile.TemporaryDirectory() as td:
            robot = Path(td)
            (robot / "main.py").write_text("def main(args):\n    pass\n", encoding="utf-8")
            self.assertFalse(is_flow_populated(robot))
            (robot / "main.py").write_text("def main(args):\n    print('real')\n" + "x = 1\n" * 40, encoding="utf-8")
            self.assertTrue(is_flow_populated(robot))


class TestProvisionAndClient(unittest.TestCase):
    def test_unmanaged_app_rejected_even_with_force_repaste(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            apps_dir = tmp / "apps"
            apps_dir.mkdir()
            client = mock.MagicMock()
            client.get_user_apps_dir.return_value = apps_dir
            client.current_app.return_value = None
            client.list_developed_apps.return_value = [{"appId": "manual-1", "appName": "demo"}]
            blocks = translate_spec({"name": "demo", "steps": [{"op": "log", "text": "hi"}]})["blocks"]

            with mock.patch.object(backend, "STATE_DIR", tmp), mock.patch.object(backend, "STATE_FILE", tmp / "state.json"):
                with self.assertRaises(RuntimeError) as cm:
                    backend.provision_robot(client, "demo", "desc", blocks, force_repaste=True, adopt=False)
            self.assertIn("adopt", str(cm.exception))
            client.open_studio.assert_not_called()
            client.create_app.assert_not_called()

    def test_stale_state_creates_new_app(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            apps_dir = tmp / "apps"
            stale_robot = apps_dir / "old-id" / "xbot_robot"
            stale_robot.mkdir(parents=True)
            (stale_robot / "main.pybx").write_bytes(b"x" * 600)
            new_robot = apps_dir / "new-id" / "xbot_robot"
            new_robot.mkdir(parents=True)

            state_file = tmp / "state.json"
            state_file.write_text(json.dumps({"demo": {"appId": "old-id", "hash": "abc"}}), encoding="utf-8")

            client = mock.MagicMock()
            client.get_user_apps_dir.return_value = apps_dir
            client.current_app.return_value = None
            client.list_developed_apps.return_value = []
            client.wait_for_current_app.return_value = "new-id"

            blocks = translate_spec({"name": "demo", "steps": [{"op": "log", "text": "hi"}]})["blocks"]

            def fake_paste(*_args, **_kwargs):
                (new_robot / "main.pybx").write_bytes(b"x" * 600)

            with (
                mock.patch.object(backend, "STATE_DIR", tmp),
                mock.patch.object(backend, "STATE_FILE", state_file),
                mock.patch.object(backend, "paste_blocks_into_studio", side_effect=fake_paste) as m_paste,
                mock.patch.object(backend.time, "sleep"),
            ):
                res = backend.provision_robot(client, "demo", "desc", blocks)

            self.assertEqual(res["appId"], "new-id")
            self.assertTrue(res["pasted"])
            self.assertFalse(res["skipped"])
            client.create_app.assert_called_once_with("demo", "desc")
            client.open_studio.assert_not_called()
            m_paste.assert_called_once()
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["demo"]["appId"], "new-id")

    def test_matching_hash_skips_repaste(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            apps_dir = tmp / "apps"
            robot = apps_dir / "app-1" / "xbot_robot"
            robot.mkdir(parents=True)
            (robot / "main.pybx").write_bytes(b"x" * 600)

            blocks = translate_spec({"name": "demo", "steps": [{"op": "log", "text": "hi"}]})["blocks"]
            state_file = tmp / "state.json"
            state_file.write_text(
                json.dumps({"demo": {"appId": "app-1", "hash": backend.flow_hash(blocks)}}),
                encoding="utf-8",
            )

            client = mock.MagicMock()
            client.get_user_apps_dir.return_value = apps_dir
            client.current_app.return_value = None
            client.list_developed_apps.return_value = [{"appId": "app-1", "appName": "demo"}]

            with (
                mock.patch.object(backend, "STATE_DIR", tmp),
                mock.patch.object(backend, "STATE_FILE", state_file),
                mock.patch.object(backend, "paste_blocks_into_studio") as m_paste,
            ):
                res = backend.provision_robot(client, "demo", "desc", blocks)

            self.assertTrue(res["skipped"])
            self.assertFalse(res["pasted"])
            client.open_studio.assert_not_called()
            client.create_app.assert_not_called()
            m_paste.assert_not_called()

    def test_client_list_developed_apps_paginates(self):
        client = object.__new__(ShadowbotClient)
        calls = []

        def fake_req(method, path, body=None, timeout=30):
            calls.append((method, path))
            if "page=1" in path:
                return {"data": {"pages": 2, "items": [{"appId": "1", "appName": "a"}]}}
            return {"data": {"pages": 2, "items": [{"appId": "2", "appName": "b"}]}}

        client.req = fake_req  # type: ignore[method-assign]
        apps = client.list_developed_apps()
        self.assertEqual([a["appId"] for a in apps], ["1", "2"])
        self.assertEqual(len(calls), 2)


class TestClipboardPayload(unittest.TestCase):
    def test_payload_format(self):
        spec = {"name": "t", "steps": [{"op": "log", "text": "hi"}]}
        flow = translate_spec(spec)
        html, plain = clipboard_payload(flow["blocks"])
        self.assertTrue(html.startswith('<shadowbot id="blocks"'))
        payload_str = html.split(">", 1)[1].rsplit("</shadowbot>", 1)[0]
        payload = json.loads(payload_str)
        self.assertEqual(payload["version"], "1.0.1")
        self.assertEqual(payload["contentType"], 1)
        blocks = json.loads(base64.b64decode(payload["data"]).decode("utf-8"))
        self.assertEqual(blocks[0]["name"], "programing.log")
        self.assertEqual(blocks[0]["__kind__"], 0)
        self.assertNotIn("id", blocks[0])
        self.assertIn("programing.log", plain)


if __name__ == "__main__":
    unittest.main()
