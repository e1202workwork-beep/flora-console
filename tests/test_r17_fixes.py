import unittest
class R17(unittest.TestCase):
 def test_query_caption_no_confidential_folders(self):
  s=open('app_full.py',encoding='utf-8').read()
  self.assertNotIn('st.caption(T("scope")',s)
  self.assertNotIn('目前可搜尋範圍',open('i18n.py',encoding='utf-8').read())
  self.assertIn('2027.01.02-r24',s)
  # 搜尋權限邏輯保留,只係唔喺查詢頁列資料夾名
  self.assertIn('tuple(allowed_levels())',s)
if __name__=='__main__':unittest.main()
