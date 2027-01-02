"""登入 cookie refresh 還原 + 登出撤銷邏輯測試 (Task A, 2027-01-02)。
跑法: python3 -m unittest tests.test_browser_session_auth -v
唔需要 streamlit server; audit/revoked 檔指去 temp, 唔掂真數據。
"""
import hashlib
import json
import os
import sys
import tempfile
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import auth  # noqa: E402
import browser_session as bs  # noqa: E402

EMAIL = "user@example.com"


class BrowserSessionTest(unittest.TestCase):
    def test_pick_cookie_prefers_lax_then_partitioned(self):
        self.assertEqual(bs._pick_cookie({"alldesk_session": "a.b"}), "a.b")
        self.assertEqual(
            bs._pick_cookie({"alldesk_session_p": "c.d"}), "c.d")
        self.assertEqual(bs._pick_cookie(
            {"alldesk_session": "a.b", "alldesk_session_p": "c.d"}), "a.b")
        self.assertIsNone(bs._pick_cookie({}))
        self.assertIsNone(bs._pick_cookie({"alldesk_session": ""}))
        self.assertIsNone(bs._pick_cookie(None))

    def test_pick_cookie_unquotes(self):
        self.assertEqual(
            bs._pick_cookie({"alldesk_session": "a%2Eb"}), "a.b")

    def test_set_html_writes_both_cookies_with_remaining_age(self):
        html = bs.build_bridge_html("set", "tok.en", max_age=1234)
        self.assertIn("alldesk_session", html)
        self.assertIn("alldesk_session_p", html)
        self.assertIn("SameSite=Lax", html)
        self.assertIn("SameSite=None; Secure; Partitioned", html)
        self.assertIn("max-age='+age", html)
        self.assertIn("var age=1234", html)
        self.assertIn('"tok.en"', html)
        self.assertIn("path=/", html)

    def test_clear_html_expires_both_cookies(self):
        html = bs.build_bridge_html("clear")
        self.assertIn("var age=0", html)
        self.assertIn("expires=Thu, 01 Jan 1970", html)
        self.assertIn("alldesk_session_p", html)
        self.assertIn("Partitioned", html)

    def test_set_without_token_clears(self):
        self.assertIn("var age=0", bs.build_bridge_html("set", None))

    def test_cookie_from_request_reads_context(self):
        fake = types.ModuleType("streamlit")
        fake.context = types.SimpleNamespace(
            cookies={"alldesk_session_p": "x.y"})
        old = sys.modules.get("streamlit")
        sys.modules["streamlit"] = fake
        try:
            self.assertEqual(bs.cookie_from_request(), "x.y")
            self.assertEqual(bs.render_cookie_bridge("read"), "x.y")
        finally:
            if old is None:
                sys.modules.pop("streamlit", None)
            else:
                sys.modules["streamlit"] = old


class AuthSessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._orig = (auth.AUDIT_LOG, auth._REVOKED_FILE, auth._whitelist)
        auth.AUDIT_LOG = os.path.join(self.tmp, "audit.log.jsonl")
        auth._REVOKED_FILE = os.path.join(self.tmp, "revoked.json")
        auth._whitelist = lambda: {EMAIL: ["confidential/orders"]}
        auth._sessions.clear()
        auth._revoked.clear()
        auth._revoked_file_mtime = None
        auth._otp_store.clear()

    def tearDown(self):
        auth.AUDIT_LOG, auth._REVOKED_FILE, auth._whitelist = self._orig
        auth._sessions.clear()
        auth._revoked.clear()
        auth._revoked_file_mtime = None

    def _login(self):
        auth._otp_store[EMAIL] = {
            "hash": hashlib.sha256(b"123456").hexdigest(),
            "expires_at": time.time() + 600, "attempts": 0,
            "folder": "confidential", "requested_at": time.time()}
        res = auth.verify_otp(EMAIL, "123456")
        self.assertTrue(res["ok"], res)
        return res

    def test_login_60min_and_refresh_restore(self):
        res = self._login()
        self.assertEqual(res["expires_in_seconds"], 3600)
        chk = auth.check_session(res["session_token"])
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["email"], EMAIL)
        self.assertTrue(3500 < chk["seconds_left"] <= 3600)
        # Refresh = 新 Streamlit session, 伺服器記憶體快取冇咗,
        # 靠 cookie token 本身 (簽名+到期) 還原
        auth._sessions.clear()
        cookie_token = bs._pick_cookie(
            {"alldesk_session_p": res["session_token"]})
        chk2 = auth.check_session(cookie_token)
        self.assertTrue(chk2["ok"], chk2)
        self.assertEqual(chk2["email"], EMAIL)

    def test_logout_invalidates_even_with_stale_cookie_and_cache(self):
        token = self._login()["session_token"]
        auth.logout(token)
        self.assertFalse(auth.check_session(token)["ok"])
        # 就算舊 cookie 仲喺瀏覽器、token 又俾人塞返入快取, 都入唔到
        auth._sessions[token] = {"email": EMAIL, "folders": [],
                                 "expires_at": time.time() + 3600}
        self.assertFalse(auth.check_session(token)["ok"])
        # 重新載入撤銷檔 (模擬 refresh/重啟讀檔) 仍然失效
        auth._sessions.clear()
        auth._revoked.clear()
        auth._revoked_file_mtime = None
        self.assertFalse(auth.check_session(token)["ok"])

    def test_revoked_merge_never_drops_memory_only_entries(self):
        # 檔案寫入失敗時記憶體係唯一紀錄; 之後 load 檔案唔准覆走
        auth._revoked["mem-only"] = time.time() + 3600
        with open(auth._REVOKED_FILE, "w", encoding="utf-8") as f:
            json.dump({"from-file": time.time() + 3600}, f)
        auth._revoked_file_mtime = None
        merged = auth._load_revoked()
        self.assertIn("mem-only", merged)
        self.assertIn("from-file", merged)

    def test_expired_and_tampered_tokens_rejected(self):
        expired = auth._make_token(EMAIL, time.time() - 1)
        self.assertFalse(auth.check_session(expired)["ok"])
        token = self._login()["session_token"]
        self.assertFalse(auth.check_session(token + "x")["ok"])
        self.assertFalse(auth.check_session("not-a-token")["ok"])
        self.assertFalse(auth.check_session(None)["ok"])
        self.assertFalse(auth.check_session("")["ok"])


class AppSessionDisplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "app_full.py"), encoding="utf-8") as f:
            cls.src = f.read()
        compile(cls.src, "app_full.py", "exec")  # 語法合格

    def test_cookie_rewritten_every_run_with_remaining(self):
        self.assertIn('render_cookie_bridge("set", st.session_state.session_token',
                      self.src)
        self.assertIn('max_age=max(1, _sess_chk.get("seconds_left", 0))',
                      self.src)
        self.assertIn('render_cookie_bridge("clear")', self.src)
        self.assertIn("blocked_cookie_token", self.src)

    def test_sidebar_and_top_show_email_remaining_logout(self):
        self.assertIn('key="sidebar_logout"', self.src)
        self.assertIn("st.caption(\"🔐 \" + _sess_line)", self.src)
        self.assertIn("_sess_chk['email']", self.src)
        self.assertIn("_remain_min", self.src)
        # sidebar + 登入頁共用同一登出邏輯
        self.assertGreaterEqual(self.src.count("_do_logout()"), 3)


if __name__ == "__main__":
    unittest.main()
