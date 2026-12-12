"""本機機翻後端：假的 OpenAI 相容服務與假下載伺服器，全部自製假資料，不連網、不下載模型。"""
import hashlib
import json
import threading
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from galtl import collab
from galtl.project import Entry, Project
from galtl.tools import mt


class Fake:
    """假服務：/v1/chat/completions 依 reply(prompt_lines) 回應；/file 支援 Range。"""

    def __init__(self, reply=None, blob=b""):
        self.reply, self.blob, self.calls = reply, blob, []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, b"{}")
                start = int(self.headers.get("Range", "bytes=0-")[6:].rstrip("-") or 0)
                if start >= len(fake.blob) and start:
                    return self._send(416, b"")
                self._send(206 if start else 200, fake.blob[start:])

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append(body)
                user = body["messages"][-1]["content"]
                lines = user.split("：", 1)[1].split("\n") if "术语表" not in user else user.rsplit("：", 1)[1].split("\n")
                out = fake.reply(lines)
                self._send(200, json.dumps({"choices": [{"message": {"content": out}}]}).encode())

            def _send(self, code, data):
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


DICT = {"おはよう": "早上好", "さようなら": "再见", "ユキ": "由纪", "ユキが来た": "由纪来了", "一\\n二": "壹\\n贰",
        "软件": "软件"}


def good(lines):
    return "\n".join(DICT.get(s, "译" + s) for s in lines)


@pytest.fixture
def proj(tmp_path):
    p = Project(tmp_path, "x", entries=[Entry("1", "おはよう", scene="s"), Entry("2", "さようなら", scene="s"),
                                        Entry("3", "ユキが来た", scene="s", status="translated", target="人工"),
                                        Entry("4", "一\n二", scene="s")])
    return p


def run(p, fake, **kw):
    cfg = mt.Config(base_url=fake.url, batch=8, convert="none")
    out = list(mt.translate(p, p.entries, cfg, **kw))
    for e, t, issues in out:
        mt.apply(e, t, issues, cfg.model)
    return out


def test_translate_batches_skips_human_and_marks_machine(proj):
    fake = Fake(good)
    try:
        out = run(proj, fake)
    finally:
        fake.close()
    assert [e.id for e, *_ in out] == ["1", "2", "4"]  # 已有人工譯文的不送
    assert len(fake.calls) == 1                        # 同場景一批
    got = {e.id: e for e in proj.entries}
    assert (got["1"].target, got["1"].status, got["1"].translator) == \
        ("早上好", "machine", "機翻：sakura-7b-qwen2.5-v1.0")
    assert got["4"].target == "壹\n贰"                # 句內換行還原
    assert got["3"].target == "人工"
    assert not run(proj, Fake(good))                   # 續翻：都翻過了就沒事做


def test_bad_lines_split_and_left_empty(proj):
    def flaky(lines):  # 含「さようなら」的批次故意少一行；單句時回假名
        if "さようなら" in lines:
            return "ようこそ" if len(lines) == 1 else "早上好"
        return good(lines)
    fake = Fake(flaky)
    try:
        out = {e.id: (t, i) for e, t, i in run(proj, fake)}
    finally:
        fake.close()
    assert out["1"] == ("早上好", [])
    assert out["2"] == ("ようこそ", ["殘留假名"])        # 軟性問題：保留譯文讓人照著改
    e2 = proj.entries[1]
    assert (e2.status, e2.meta["mt_issues"]) == ("machine", ["殘留假名"])


def test_hard_failures_left_empty(proj):
    fake = Fake(lambda lines: "" if len(lines) == 1 else "只有一行")  # 行數不符 → 拆到單句 → 空白
    try:
        out = run(proj, fake)
    finally:
        fake.close()
    assert all(t == "" for _, t, _ in out) and proj.entries[0].status == "untranslated"
    assert out[0][2] == ["譯文空白"]


def test_glossary_only_sent_when_present_and_checked(proj):
    proj.glossary = {"names": [{"src": "ユキ", "dst": "由紀", "note": ""}],
                     "terms": [{"src": "魔法", "dst": "魔法", "note": ""}]}
    proj.entries[2].status, proj.entries[2].target = "untranslated", ""
    fake = Fake(good)
    try:
        run(proj, fake)
    finally:
        fake.close()
    user = fake.calls[0]["messages"][-1]["content"]
    assert "ユキ->由紀" in user and "魔法" not in user
    assert proj.entries[2].target == "由纪来了"   # 沒套用人名：保留譯文、記下原因
    assert "未套用：ユキ→由紀" in proj.entries[2].meta["mt_issues"]


def test_check_reasons():
    e = Entry("a", "\\c[1]ユキ、おはよう\n二行目", scene="s")
    g = {"names": [{"src": "ユキ", "dst": "由紀", "note": ""}]}
    assert mt.check(e, "", g) == ["譯文空白"]
    r = mt.check(e, "由纪，早安ね", g, encoding="cp932")
    assert {"殘留假名", "控制碼不符", "換行數不符", "未套用：ユキ→由紀"} <= set(r)
    assert any(x.startswith("引擎顯示不了") for x in r)
    assert mt.check(e, "\\c[1]由紀，早安\n第二行", g) == []


def test_context_and_convert(tmp_path):
    p = Project(tmp_path, "x", options={"target_lang": "zh-Hant"},
                entries=[Entry("1", "前", "軟體", scene="s", status="translated"), Entry("2", "软件", scene="s")],
                glossary={"terms": [{"src": "软件", "dst": "軟體", "note": ""}]})
    fake = Fake(good)
    try:
        list(mt.translate(p, p.entries, mt.Config(base_url=fake.url)))
        out = list(mt.translate(p, p.entries, mt.Config(base_url=fake.url)))
    finally:
        fake.close()
    msgs = fake.calls[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]  # 前文脈絡
    assert msgs[2]["content"] == "软件"                    # 繁體脈絡轉回簡體再送模型
    assert "软件->软件" in msgs[3]["content"]               # 術語譯文也轉簡體
    assert out[0][1:] == ("軟體", [])   # 依目標語言轉繁體；「未套用」比對轉換後的結果


def test_apply_never_overwrites_human():
    e = Entry("a", "x", "人工", status="reviewed")
    assert not mt.apply(e, "機翻", [], "m") and e.target == "人工"


def test_collab_human_beats_machine(tmp_path):
    main = Project(tmp_path / "m", "x", entries=[Entry("1", "原", "機翻", status="machine"), Entry("2", "原2")])
    other = Project(tmp_path / "o", "x", entries=[Entry("1", "原", "人工", status="translated"),
                                                   Entry("2", "原2", "機翻2", status="machine")])
    other.save()
    s = collab.merge_many(main, [collab.from_project(other.root)])
    assert s.conflicts == []
    assert (main.entries[0].target, main.entries[0].status) == ("人工", "translated")
    assert (main.entries[1].target, main.entries[1].status) == ("機翻2", "machine")


def test_glossary_saved_and_travels_in_pack(tmp_path):
    p = Project(tmp_path / "a", "x", entries=[Entry("1", "原", "譯")],
                glossary={"terms": [{"src": "魔法", "dst": "魔法", "note": "n"}, {"bad": 1}]})
    p.save()
    assert Project.load(p.root).glossary["terms"] == [{"src": "魔法", "dst": "魔法", "note": "n"}]
    p.export_translations(tmp_path / "a.galtr")
    main = Project(tmp_path / "m", "x", entries=[Entry("1", "原")])
    collab.merge_many(main, [collab.from_translations(tmp_path / "a.galtr")])
    assert main.glossary["terms"][0]["src"] == "魔法"


def test_download_resume_and_hash(tmp_path):
    blob = b"model-bytes" * 1000
    fake = Fake(blob=blob)
    item = {"name": "m.gguf", "url": fake.url + "/file", "sha256": hashlib.sha256(blob).hexdigest(), "kind": "model"}
    try:
        (tmp_path / "m.gguf.part").write_bytes(blob[:500])   # 上次下載到一半
        seen = []
        path = mt.download(item, tmp_path, lambda d, t: seen.append((d, t)))
        assert path.read_bytes() == blob and seen[-1] == (len(blob), len(blob))
        assert mt.download(item, tmp_path) == path           # 已存在且雜湊正確：跳過
        with pytest.raises(ValueError, match="雜湊不符"):
            mt.download({**item, "name": "x.gguf", "sha256": "0" * 64}, tmp_path)
        assert not (tmp_path / "x.gguf.part").exists()
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(mt.Cancelled):
            mt.download({**item, "name": "y.gguf"}, tmp_path, cancel=cancel)
    finally:
        fake.close()


def test_status_and_is_local(tmp_path, monkeypatch):
    monkeypatch.setenv("GALTL_CONFIG_DIR", str(tmp_path))
    assert mt.Server(mt.Config()).status()["state"] == "not_installed"
    assert mt.is_local(mt.Config()) and not mt.is_local(mt.Config(base_url="https://api.example.com"))
    cfg = mt.Config(batch=3, convert="s2t")
    cfg.save()
    assert mt.Config.load() == cfg


def test_build_warns_about_machine_lines(tmp_path):
    app = pytest.importorskip("galtl.gui.app", exc_type=ImportError)
    from galtl import engine

    class Noop(engine.Engine):
        name = "test-mt-build"
        @classmethod
        def detect(cls, game_dir): return 0.0
        def unpack(self, game_dir, work_dir): ...
        def extract(self, work_dir): return []
        def inject(self, work_dir, entries): ...
        def repack(self, work_dir, out_dir): ...
        def verify(self, work_dir): return []

    engine.register(Noop)
    try:
        (tmp_path / "work").mkdir()
        p = Project(tmp_path, "test-mt-build", entries=[Entry("1", "x", "y", status="machine"), Entry("2", "x")])
        _, problems = app.build(p)
        assert problems == ["還有 1 句是「機翻待校」，尚未人工校對"]
    finally:
        engine._REGISTRY.pop("test-mt-build", None)


def test_home_and_own_model_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GALTL_CONFIG_DIR", str(tmp_path / "cfg"))
    assert mt.home() == tmp_path / "cfg" / "mt"  # 從原始碼執行：退回 config_dir
    monkeypatch.setattr(mt.sys, "frozen", True, raising=False)
    monkeypatch.setattr(mt.sys, "executable", str(tmp_path / "app" / "YumeTrans.exe"))
    assert mt.home() == tmp_path / "app" / "mt"  # 打包版：exe 旁邊
    cfg = mt.Config(home=str(tmp_path / "D"), model_path=str(tmp_path / "my.gguf"))
    cfg.save()
    assert mt.home() == tmp_path / "D" and mt.Server(cfg).model() == tmp_path / "my.gguf"
    got = []
    monkeypatch.setattr(mt, "download", lambda item, dest, *a: got.append((item["kind"], dest)) or dest / "x")
    monkeypatch.setattr(mt.zipfile, "ZipFile", mock.MagicMock())
    mt.setup("vulkan")
    assert [k for k, _ in got] == ["llama"] and got[0][1] == tmp_path / "D" / "downloads"  # 自選模型不下載
