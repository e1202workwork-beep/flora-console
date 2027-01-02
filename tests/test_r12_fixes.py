import unittest
class R12(unittest.TestCase):
 def setUp(self): self.s=open('app_full.py',encoding='utf-8').read()
 def test_nav_callbacks(self):
  for x in ['_keep_workbench_page','key="fin_page", on_change=_keep_workbench_page','key="sales_kind"','key="proc_page", on_change=_keep_workbench_page','vmode_{_d}']:
   self.assertIn(x,self.s)
  self.assertIn('"dept_view", "fin_page", "sales_kind", "proc_page"',self.s)
 def test_supplier_form(self):
  self.assertIn('_form_source = (_show_cols if _d == "Procurement"',self.s)
  self.assertIn('_sort_cols = _show_cols if _d == "Procurement"',self.s)
 def test_diagnostics_admin(self):
  self.assertIn('if _is_admin:\n                        st.caption(f"耗時 {_agg_ms}',self.s)
  self.assertIn('if _is_admin:\n                    st.caption(f"耗時 {_ai_ms}',self.s)
  self.assertIn('if _is_admin and is_retrieval_fallback(answer)',self.s)
 def test_label_and_demo(self):
  self.assertIn('"**來源原文摘錄**" if is_retrieval_fallback(answer)',self.s)
  self.assertIn('示範唔讀真公司部門改名/設定',self.s)
  self.assertIn('st.session_state["company_package"] = _pkg_norm(None)',self.s)
  self.assertIn('2027.01.02-r12',self.s)
if __name__=='__main__':unittest.main()
