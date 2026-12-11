"""產生示範檔: sample_orders.xlsx + order_template.docx
故意加 3 個問題做驗證示範: 漏 Email、重複單號、金額異常。
"""
import os
import pandas as pd
from docx import Document

BASE = os.path.dirname(os.path.abspath(__file__))

orders = pd.DataFrame([
    {"訂單編號": "ORD-1001", "客戶名稱": "陳小文", "Email": "chan@example.com", "金額": 12800, "日期": "2026-12-01", "狀態": "待處理"},
    {"訂單編號": "ORD-1002", "客戶名稱": "李小明", "Email": "", "金額": 5600, "日期": "2026-12-02", "狀態": "待處理"},
    {"訂單編號": "ORD-1003", "客戶名稱": "王美麗", "Email": "wong@example.com", "金額": 250000, "日期": "2026-12-03", "狀態": "已確認"},
    {"訂單編號": "ORD-1003", "客戶名稱": "王美麗", "Email": "wong@example.com", "金額": 250000, "日期": "2026-12-03", "狀態": "已確認"},
    {"訂單編號": "ORD-1004", "客戶名稱": "何志強", "Email": "ho@example.com", "金額": 9800, "日期": "2026-12-05", "狀態": "已確認"},
    {"訂單編號": "ORD-1005", "客戶名稱": "林淑芬", "Email": "lam@example.com", "金額": 15200, "日期": "2026-12-06", "狀態": "待處理"},
])
os.makedirs(os.path.join(BASE, "data"), exist_ok=True)
orders.to_excel(os.path.join(BASE, "data", "sample_orders.xlsx"), index=False)

doc = Document()
doc.add_heading("訂單確認信", level=1)
doc.add_paragraph("親愛的 {{客戶名稱}}:")
doc.add_paragraph("多謝你嘅訂單, 資料如下:")
doc.add_paragraph("訂單編號: {{訂單編號}}")
doc.add_paragraph("日期: {{日期}}")
doc.add_paragraph("金額: HKD {{金額}}")
doc.add_paragraph("狀態: {{狀態}}")
doc.add_paragraph("如有問題, 請回覆至本電郵, 或聯絡我們。")
doc.add_paragraph("謝謝。")
os.makedirs(os.path.join(BASE, "templates"), exist_ok=True)
doc.save(os.path.join(BASE, "templates", "order_template.docx"))
print("sample files created")
