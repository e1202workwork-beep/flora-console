import os, sqlite3, tempfile, unittest
import knowledge as K
import llm_qa as L

CODE = '"""internal docstring secret"""\n# comment secret\ndef confidential_contexts():\n    return "退貨指引"\n退貨要在7日內提出，退款3個工作天。'

class R23(unittest.TestCase):
    def test_code_doc_detection(self):
        self.assertTrue(K.is_code_doc("app_full.py"))
        self.assertTrue(K.is_code_doc("app_full.txt"))
        self.assertTrue(K.is_code_doc("llm_qa.txt"))
        self.assertFalse(K.is_code_doc("退貨指引.txt"))

    def test_strip_docstring_and_comments(self):
        out = K.strip_code_comments(CODE)
        self.assertNotIn("secret", out)
        self.assertNotIn("def ", out)
        self.assertIn("退貨要在7日內提出", out)

    def test_index_excludes_code_and_purges_old(self):
        fd, db = tempfile.mkstemp(suffix=".db"); os.close(fd)
        try:
            self.assertEqual(K.index_text("app_full.py", CODE, db_path=db), 0)
            self.assertEqual(K.search("退貨", ("Shared",), 5, db), [])
            K.index_text("退貨指引.txt", CODE, db_path=db)
            hits = K.search("退貨", ("Shared",), 5, db)
            self.assertTrue(hits)
            self.assertNotIn("secret", hits[0]["text"])
            # old code chunk manually inserted is filtered at search time
            conn = sqlite3.connect(db)
            conn.execute("INSERT INTO chunks(doc_name,level,chunk_text,summary) VALUES(?,?,?,?)",
                         ("app_full.py", "Shared", CODE, "x")); conn.commit(); conn.close()
            hits = K.search("退貨", ("Shared",), 5, db)
            self.assertTrue(all(h["doc"] != "app_full.py" for h in hits))
        finally:
            os.unlink(db)

    def test_contexts_and_excerpt_exclude_code(self):
        ctx = [{"doc": "app_full.py", "text": CODE},
               {"doc": "退貨指引.txt", "text": CODE}]
        filtered = L.filter_contexts_for_ai("退貨指引", ctx)
        self.assertEqual([c["doc"] for c in filtered], ["退貨指引.txt"])
        self.assertNotIn("secret", filtered[0]["text"])
        out = L.build_retrieval_fallback("退貨指引", ctx)
        self.assertNotIn("secret", out)
        self.assertNotIn("def ", out)
        self.assertIn("7日", out)

    def test_app_docstrings_removed_and_version(self):
        s = open("app_full.py", encoding="utf-8").read()
        self.assertIn("2027.01.02-r27", s)
        self.assertNotIn("已授權 Confidential 文件嘅相關段落來源", s)
        self.assertNotIn("完整 Streamlit 控制台", s)
        self.assertIn("is_code_doc", s)
        self.assertIn("strip_code_comments", s)

if __name__ == "__main__":
    unittest.main()
