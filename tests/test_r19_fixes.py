import os
import tempfile
import unittest
from unittest import mock

import knowledge as K
import llm_qa as L


class R19AuthorizedFullText(unittest.TestCase):
    def test_prompt_includes_tail_beyond_16000(self):
        text = "甲" * 17000 + "尾段關鍵承諾XYZ"
        ctx = [{"doc": "對話.txt", "text": text,
                "authorized_full": True, "seq": 0}]
        prompt = L._build_prompt("俾意見", ctx)
        self.assertIn("尾段關鍵承諾XYZ", prompt)
        self.assertGreater(len(prompt), 17000)

    def test_rank_keeps_all_authorized_chunks_in_order(self):
        ctx = [{"doc": "對話.txt", "text": f"第{i}段冇關鍵字",
                "authorized_full": True, "seq": i} for i in range(15)]
        ranked = L.rank_contexts("退貨政策", ctx, limit=8)
        self.assertEqual([c["seq"] for c in ranked], list(range(15)))

    def test_authorized_conversation_content_not_stripped(self):
        ctx = [{"doc": "對話.txt", "authorized_full": True, "seq": 0,
                "text": "WhatsApp對話記錄\n阿明: 我應承下星期交貨。\n"
                        "阿珍: 好, folder 入面有單。"}]
        out = L.filter_contexts_for_ai("俾意見", ctx)
        self.assertEqual(len(out), 1)
        self.assertIn("應承下星期交貨", out[0]["text"])
        self.assertIn("WhatsApp", out[0]["text"])  # 內容照送 AI
        # 渲染答案先移除來源標籤
        ans = L._mask_answer("結論係會交貨。【來源: whatsapp/對話.txt】",
                             "俾意見")
        self.assertNotIn("whatsapp", ans.lower())

    def test_long_authorized_text_segmented_not_truncated(self):
        text = ("頭段承諾AAA。" + "甲" * 15000 + "中段轉折BBB。"
                + "乙" * 15000 + "尾段結論CCC。")
        ctx = [{"doc": "對話.txt", "text": text,
                "authorized_full": True, "seq": 0}]
        prompts = []

        def fake(prompt, key):
            prompts.append(prompt)
            return f"筆記{len(prompts)}", None

        with mock.patch.object(L, "_ask_openrouter", side_effect=fake):
            answer, err = L.ask_llm("成段對話俾意見", ctx,
                                    api_key="test-key")
        self.assertIsNone(err)
        self.assertTrue(answer)
        joined = "\n".join(prompts)
        for marker in ("頭段承諾AAA", "中段轉折BBB", "尾段結論CCC"):
            self.assertIn(marker, joined)
        # 分段呼叫 + 最後綜合, 唔係一次截斷
        self.assertGreaterEqual(len(prompts), 3)

    def test_index_full_tail_and_same_name_levels(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "k.db")
            K.index_text("對話.txt", "開頭。\n" + "甲" * 5000
                         + "\n尾段獨有詞彙QQQ",
                         level="confidential/whatsapp",
                         source="drive:confidential/whatsapp", db_path=db)
            K.index_text("對話.txt", "另一份同名文件獨有詞彙WWW",
                         level="confidential/orders",
                         source="drive:confidential/orders", db_path=db)
            hits = K.search("尾段獨有詞彙QQQ",
                            allowed_levels=("confidential/whatsapp",),
                            db_path=db)
            self.assertTrue(hits)
            hits2 = K.search("獨有詞彙WWW",
                             allowed_levels=("confidential/orders",),
                             db_path=db)
            self.assertTrue(hits2)
            # 未授權 level 搜尋唔到
            self.assertFalse(K.search(
                "尾段獨有詞彙QQQ", allowed_levels=("Shared",),
                db_path=db))

    def test_app_full_text_no_cap_and_render_removed(self):
        s = open("app_full.py", encoding="utf-8").read()
        self.assertIn("2027.01.02-r19", s)
        self.assertNotIn("min(len(text), 120000)", s)
        self.assertIn('"authorized_full": True', s)
        self.assertIn("index_text(name, text, level=folder", s)
        self.assertFalse(os.path.exists("render.yaml"))
        deploy = open("DEPLOY.md", encoding="utf-8").read()
        self.assertNotIn("Render", deploy)


if __name__ == "__main__":
    unittest.main()
