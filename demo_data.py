"""示範沙盒假數據: 全部合成, 只存 session, 唔讀/寫 Drive 真表。"""
DEMO_WORKSHEETS = {
    'Sales': 'No.,Transaction ID,Tel,Invoice Date,Customer,Address,Address 2,Country,Email,Attn,Sub,Delivery Address,Delivery Attn,Invoice No.,Delivery Note No.,PO No.,General description,Item,Description,Unit Price,Qty,Amt,Currency,Payment due,Paid date,Paid Amount,Status,項目名稱,Attachment\n1,6869e00fa6b7,9000 0000,2026-11-03,示範公司 A,示範工業大廈 1 樓,,香港,demo1@example.com,陳小明,示範公司A_1,示範倉庫 1 號,陳小明,DEMO-1001,DN-1001,PO-DEMO-1001,示範訂單,環保包裝盒,環保包裝盒（示範數據）,3800,1,3800,HKD,30日,2026-12-10,3800,已付,示範項目,\n2,ef94cfce91ae,9000 0000,2026-11-05,示範公司 A,示範工業大廈 1 樓,,香港,demo1@example.com,陳小明,示範公司A_1,示範倉庫 1 號,陳小明,DEMO-1002,DN-1002,PO-DEMO-1002,示範訂單,品牌貼紙印刷,品牌貼紙印刷（示範數據）,4500,1,4500,HKD,30日,2026-12-10,4500,已付,示範項目,\n3,a4260c334108,9000 0000,2026-11-08,海港零售集團有限公司,示範工業大廈 2 樓,,香港,demo2@example.com,李美玲,海港零售_1,示範倉庫 2 號,李美玲,DEMO-1003,DN-1003,PO-DEMO-1003,示範訂單,門市陳列架,門市陳列架（示範數據）,12800,1,12800,HKD,30日,2026-11-28,12800,已付,示範項目,示範合約.pdf\n4,8d233a1da058,9000 0000,2026-11-12,青山餐飲有限公司,示範工業大廈 3 樓,,香港,demo3@example.com,黃志強,青山餐飲_1,示範倉庫 3 號,黃志強,DEMO-1004,DN-1004,PO-DEMO-1004,示範訂單,餐牌設計及印刷,餐牌設計及印刷（示範數據）,6800,1,6800,HKD,30日,2026-12-02,6800,已付,示範項目,\n5,7f20dc4a7fb6,9000 0000,2026-11-15,藍天科技有限公司,示範工業大廈 4 樓,,香港,demo4@example.com,張慧敏,藍天科技_1,示範倉庫 4 號,張慧敏,DEMO-1005,DN-1005,PO-DEMO-1005,示範訂單,辦公室網絡設備,辦公室網絡設備（示範數據）,24500,1,24500,HKD,30日,2026-12-20,15000,部分付款,示範項目,\n6,e22a9c0fd6a3,9000 0000,2026-11-18,金禾食品有限公司,示範工業大廈 5 樓,,香港,demo5@example.com,劉家豪,金禾食品_1,示範倉庫 5 號,劉家豪,DEMO-1006,DN-1006,PO-DEMO-1006,示範訂單,食品包裝物料,食品包裝物料（示範數據）,9600,1,9600,HKD,30日,2026-12-05,9600,已付,示範項目,\n7,3ce1962bc096,9000 0000,2026-11-20,晨光文具有限公司,示範工業大廈 6 樓,,香港,demo6@example.com,周雅婷,晨光文具_1,示範倉庫 6 號,周雅婷,DEMO-1007,DN-1007,PO-DEMO-1007,示範訂單,開學文具禮包,開學文具禮包（示範數據）,7200,1,7200,HKD,30日,,,未付,示範項目,\n8,2081c1f2ad68,9000 0000,2026-11-24,海港零售集團有限公司,示範工業大廈 2 樓,,香港,demo2@example.com,李美玲,海港零售_1,示範倉庫 2 號,李美玲,DEMO-1008,DN-1008,PO-DEMO-1008,示範訂單,節日推廣物料,節日推廣物料（示範數據）,15800,1,15800,HKD,30日,,,未付,示範項目,\n9,c9f9a1c99cbd,9000 0000,2026-11-27,青山餐飲有限公司,示範工業大廈 3 樓,,香港,demo3@example.com,黃志強,青山餐飲_1,示範倉庫 3 號,黃志強,DEMO-1009,DN-1009,PO-DEMO-1009,示範訂單,外賣包裝套裝,外賣包裝套裝（示範數據）,5400,1,5400,HKD,30日,2026-12-12,5400,已付,示範項目,\n10,6fe140dfa6ee,9000 0000,2026-12-01,藍天科技有限公司,示範工業大廈 4 樓,,香港,demo4@example.com,張慧敏,藍天科技_1,示範倉庫 4 號,張慧敏,DEMO-1010,DN-1010,PO-DEMO-1010,示範訂單,雲端備份服務年費,雲端備份服務年費（示範數據）,18000,1,18000,HKD,30日,,,未付,示範項目,\n11,62d57125e0f4,9000 0000,2026-12-03,金禾食品有限公司,示範工業大廈 5 樓,,香港,demo5@example.com,劉家豪,金禾食品_1,示範倉庫 5 號,劉家豪,DEMO-1011,DN-1011,PO-DEMO-1011,示範訂單,冷藏運輸服務,冷藏運輸服務（示範數據）,8900,1,8900,HKD,30日,,,未付,示範項目,\n12,91edbf069407,9000 0000,2026-12-05,晨光文具有限公司,示範工業大廈 6 樓,,香港,demo6@example.com,周雅婷,晨光文具_1,示範倉庫 6 號,周雅婷,DEMO-1012,DN-1012,PO-DEMO-1012,示範訂單,公司年曆印刷,公司年曆印刷（示範數據）,4600,1,4600,HKD,30日,2026-12-15,4600,已付,示範項目,\n13,d8feb7f297b6,9000 0000,2026-12-08,示範公司 A,示範工業大廈 1 樓,,香港,demo1@example.com,陳小明,示範公司A_1,示範倉庫 1 號,陳小明,DEMO-1013,DN-1013,PO-DEMO-1013,示範訂單,新年禮盒包裝,新年禮盒包裝（示範數據）,11200,1,11200,HKD,30日,,,未付,示範項目,\n',
    'Sales棺材': 'No.,Transaction ID,訂購日期,客戶,款式,數量,箱形,尺寸,把手,瞻仰鏡架,名牌,襯布,棺材保護套,先人名字,送貨日期,時間,送貨地址,提貨日期,INV NO.,單價(自動),總額(自動),生產單編號,Remarks,Paid,Sub,中轉站,聯絡人,電話,轉運站/送貨,Date of INV,項目名稱,Attachment\n1,2586273bcb67,2026-12-02,示範殯儀服務有限公司,示範款式 A,1,標準,標準,,,,,,,,,,,DEMO-C001,6800,6800,DEMO-P001,示範數據,已付,示範殯儀_1,,何先生,9000 0000,,2026-12-02,示範項目,\n2,6179a2c3f352,2026-12-06,示範殯儀服務有限公司,示範款式 B,1,標準,標準,,,,,,,,,,,DEMO-C002,7200,7200,DEMO-P002,示範數據,未付,示範殯儀_1,,何先生,9000 0000,,2026-12-06,示範項目,\n',
    'Finance': 'No.,Transaction ID,yy,mm,dd,p/r,balance,company name,description,invoice no.,supplier invoice no.,cheque no.,Director RMB,Director HKD,Director USD,Staff account,Cash HKD,Cash RMB,Bank Saving/Current JPY,Bank Saving/Current USD,Bank Saving/Current RMB,Bank Saving HKD,Bank Saving/Current AUD,Bank Saving/Current GBP,Bank Saving/Current CAD,Bank Saving/Current EUR,Bank Current HKD,Bank Time USD,currency adjustment,Accomodation,Meal,Transportation,Entertainment (incl. gifts),IT / Tel / Comm,Office Equipment,Rent,Medical,Bank charge / interest,salary,MPF,Mis,Project Name,Project Income,Expenses - participation fee,Expenses - temp staff,Expenses - Accomodation,Expenses - Meal,Expenses - Transport,Expenses - Telecom,Expenses - Gifts,Expenses - Others,Production,Attachment\n1,10fa1012e16f,2026,11,28,R,0.0,海港零售集團有限公司,收款 DEMO-1003,DEMO-1003,,,,,,,,,,,,12800,,,,,,,,,,,,,,,,,,,,示範項目,-12800,,,,,,,,,,\n2,8bbb88efc5ae,2026,12,2,R,0.0,青山餐飲有限公司,收款 DEMO-1004,DEMO-1004,,,,,,,,,,,,6800,,,,,,,,,,,,,,,,,,,,示範項目,-6800,,,,,,,,,,\n3,dcf3f7c6d30e,2026,12,5,R,0.0,金禾食品有限公司,收款 DEMO-1006,DEMO-1006,,,,,,,,,,,,9600,,,,,,,,,,,,,,,,,,,,示範項目,-9600,,,,,,,,,,\n4,5573421ab2ce,2026,12,10,R,0.0,示範公司 A,一筆收款分兩張 invoice,"DEMO-1001, DEMO-1002",,,,,,,,,,,,8300,,,,,,,,,,,,,,,,,,,,示範項目,-8300,,,,,,,,,,\n5,0aa7d5494301,2026,12,12,R,0.0,青山餐飲有限公司,收款 DEMO-1009,DEMO-1009,,,,,,,,,,,,5400,,,,,,,,,,,,,,,,,,,,示範項目,-5400,,,,,,,,,,\n6,2f2706efc899,2026,12,15,R,0.0,晨光文具有限公司,收款 DEMO-1012,DEMO-1012,,,,,,,,,,,,4600,,,,,,,,,,,,,,,,,,,,示範項目,-4600,,,,,,,,,,\n7,8c652b2719e4,2026,12,1,P,0.0,示範物業管理,辦公室租金（示範）,,,,,,,,,,,,,-12000,,,,,,,,,,,,,,12000,,,,,,,,,,,,,,,,,\n8,d241efc23e6b,2026,12,5,P,0.0,示範員工,薪金（示範）,,,,,,,,,,,,,-18000,,,,,,,,,,,,,,,,,18000,,,,,,,,,,,,,,\n9,e678e397b7cf,2026,12,5,P,0.0,示範強積金,強積金供款（示範）,,,,,,,,,,,,,-900,,,,,,,,,,,,,,,,,,900,,,,,,,,,,,,,\n10,58796c8da112,2026,12,8,P,0.0,示範運輸,交通運輸（示範）,,,,,,,,,,,,,-1600,,,,,,,,,,1600,,,,,,,,,,,,,,,,,,,,,\n11,6d58ae6ccc08,2026,12,9,P,0.0,示範電訊,資訊科技及電話（示範）,,,,,,,,,,,,,-850,,,,,,,,,,,,850,,,,,,,,,,,,,,,,,,,\n12,5f9d6a5f8654,2026,12,11,P,0.0,示範供應商,製作成本（示範）,,,,,,,,,,,,,-9500,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,9500,\n13,demo-bank-24500,2026,12,20,R,9500.0,藍天科技有限公司,銀行收款（待配對 DEMO-1005）,,,,,,,,,,,,,9500,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,\n',
    'CRM': 'No.,Transaction ID,簡稱,Sub,客戶名稱,客戶名稱 (內部),地址,地址2,國家/地區,電話,電郵,聯絡人,中文公司名稱,送貨聯絡電話,送貨公司名稱,送貨地址,送貨時間,付款條款,備註,英文公司名稱,英文地址,簡體公司名稱,簡體地址,聯絡電話,公司簡稱,Attachment\n1,e07dbad3b189,示範公司 A,示範公司A_1,示範公司 A,,示範工業大廈 1 樓,,香港,9000 0000,demo1@example.com,陳小明,示範公司 A,,,示範倉庫 1 號,10:00-16:00,30日,示範數據,Demo Company A Limited,,,,9000 0000,示範公司 A,\n2,27d7e7bbf99d,海港零售,海港零售_1,海港零售集團有限公司,,示範工業大廈 2 樓,,香港,9000 0000,demo2@example.com,李美玲,海港零售集團有限公司,,,示範倉庫 2 號,10:00-16:00,30日,示範數據,Demo Company 2 Limited,,,,9000 0000,海港零售,\n3,9c0cbc6e0ca6,青山餐飲,青山餐飲_1,青山餐飲有限公司,,示範工業大廈 3 樓,,香港,9000 0000,demo3@example.com,黃志強,青山餐飲有限公司,,,示範倉庫 3 號,10:00-16:00,30日,示範數據,Demo Company 3 Limited,,,,9000 0000,青山餐飲,\n4,33747f5c66fc,藍天科技,藍天科技_1,藍天科技有限公司,,示範工業大廈 4 樓,,香港,9000 0000,demo4@example.com,張慧敏,藍天科技有限公司,,,示範倉庫 4 號,10:00-16:00,30日,示範數據,Demo Company 4 Limited,,,,9000 0000,藍天科技,\n5,302fa47b049a,金禾食品,金禾食品_1,金禾食品有限公司,,示範工業大廈 5 樓,,香港,9000 0000,demo5@example.com,劉家豪,金禾食品有限公司,,,示範倉庫 5 號,10:00-16:00,30日,示範數據,Demo Company 5 Limited,,,,9000 0000,金禾食品,\n6,72f16a48b923,晨光文具,晨光文具_1,晨光文具有限公司,,示範工業大廈 6 樓,,香港,9000 0000,demo6@example.com,周雅婷,晨光文具有限公司,,,示範倉庫 6 號,10:00-16:00,30日,示範數據,Demo Company 6 Limited,,,,9000 0000,晨光文具,\n7,e90c92c12012,示範公司 A,示範公司A_2,示範公司 A,,示範工業大廈 1 樓,,香港,9000 0000,demo1@example.com,陳大文,示範公司 A,,,示範倉庫 1B 號,10:00-16:00,30日,示範數據 第二聯絡人,Demo Company A Limited,,,,9000 0000,示範公司 A,\n8,76fa978c6ae3,海港零售,海港零售_2,海港零售集團有限公司,,示範工業大廈 2 樓,,香港,9000 0000,demo2@example.com,李小玲,海港零售集團有限公司,,,示範分店 2 號,10:00-16:00,30日,示範數據 第二聯絡人,Demo Company 2 Limited,,,,9000 0000,海港零售,\n',
    '待確認收款': 'No.,Transaction ID,客戶,單號,金額,貨幣,日期,方法,狀態,配對銀行紀錄,備註,Attachment\n1,06a83a217b11,藍天科技有限公司,DEMO-1005,9500,HKD,2026-12-20,銀行轉賬,待確認,,示範數據 部分付款後剩餘,\n',
    '訂單明細': 'No.,Transaction ID,訂單Transaction ID,Invoice No.,Customer,Invoice Date,Currency,行號,Description,Qty,Unit Price,Amt,來源,備註,Attachment\n1,demo-line-1,7f20dc4a7fb6,DEMO-1005,藍天科技有限公司,2026-11-15,HKD,1,辦公室網絡設備,1,"18,000.00","18,000.00",示範,,\n2,demo-line-2,7f20dc4a7fb6,DEMO-1005,藍天科技有限公司,2026-11-15,HKD,2,安裝及設定服務,1,"6,500.00","6,500.00",示範,,\n',
    '收款紀錄': 'No.,Transaction ID,Invoice No.,Customer,收款日期,收款金額,貨幣,付款方法,來源,備註,Attachment\n1,demo-rec-1,DEMO-1005,藍天科技有限公司,2026-11-30,10000,HKD,銀行轉賬,示範,第一筆部分收款,\n2,demo-rec-2,DEMO-1005,藍天科技有限公司,2026-12-20,5000,HKD,FPS,示範,第二筆部分收款,\n',
    'Procurement入貨': 'No.,Transaction ID,申請編號,申請日期,申請人,申請部門,供應商,項目,規格/備註,數量,單位,單價,貨幣,申請金額,老闆批核,批核人/日期,批核理由,PO編號,PO日期,Supplier Invoice No.,Invoice金額,收貨部門,收貨日期,收貨數量,收貨狀態,應付金額,差額待下批,改單方式,Revised/Credit Note No.,部門Head批核,部門Head批核人/日期,老闆付款批核,老闆付款批核人/日期,付款方式,付款到期/里程碑,付款日期,流程狀態,備註,Attachment\r\n1,demo-in-1,PR-DEMO-001,2026-12-20,示範員工,Sales,示範供應商,包裝物料,,100,箱,50,HKD,"5,000.00",已批核,,,PO-DEMO-001,,SINV-DEMO-001,5000,Admin,,100,全部收到,"5,000.00",,,,已批核,,已批核,,即時,,,待付款（Finance）,,\r\n2,demo-in-2,PR-DEMO-002,2026-12-22,示範員工,Admin,示範供應商,辦公室用品,,10,套,200,HKD,"2,000.00",已批核,,,PO-DEMO-002,,SINV-DEMO-002,2000,Admin,,6,部分收到,"1,200.00",800.00,,,,,,,,,,待部門Head批核,,\r\n',
    'Procurement出貨': 'No.,Transaction ID,出貨編號,Sales訂單/Invoice No.,客戶,項目,數量,要求出貨日期,備貨狀態,出貨日期,物流/送貨方式,流程狀態,備註,Attachment\r\n1,demo-out-1,OUT-DEMO-001,DEMO-1005,藍天科技有限公司,辦公室網絡設備,1,,備貨中,,,備貨中,,\r\n',
    'HR入職': 'No.,Transaction ID,員工姓名,部門,職位,到位日期,部門Head,Head通知狀態,所需Access Right,Head確認日期,HR開權限狀態,開權限日期,Admin通知狀態,Cleaning安排,Stationery安排,Training安排,流程狀態,備註,Attachment\r\n1,demo-onb-1,示範新員工,Sales,銷售助理,2027-01-05,示範主管,已通知,,,,,,,,,待部門Head確認Access Right,,\r\n',
    'Admin合約': 'No.,Transaction ID,合約編號,事項/合約名稱,供應商,類別,開始日,到期日,負責人,續約決定,需要Quotation,Quotation供應商,Quotation金額,Quotation日期,Admin Review,老闆Approval,付款方式,付款到期/里程碑,應付金額,貨幣,付款日期,流程狀態,備註,Attachment\r\n1,demo-con-1,CON-DEMO-001,辦公室清潔服務合約,示範清潔公司,服務合約,,2027-01-20,Admin,未決定,否,,,,,,Monthly,,3000,HKD,,30日內到期（提醒Admin）,,\r\n',
    '中轉站': 'No.,Transaction ID,名稱,地址,電話,開放時間,Attachment\n1,demo-station-1,示範中轉站,示範路 1 號,9000 0000,10:00-16:00,\n',
}

def demo_worksheet(action, name, store=None, csv_text=None):
    """示範沙盒 Drive 替身: get/save 只用 session store, 永不掂真 Drive。
    store 係 dict; 冇傳就用內置假數據唯讀回。退出/重入由 app 清走 store 即還原。"""
    if store is None:
        store = {}
    if action == "get_worksheet":
        return {"ok": True, "csv": store.get(name, DEMO_WORKSHEETS.get(name, "")), "demo": True}
    if action == "save_worksheet":
        store[name] = csv_text or ""
        return {"ok": True, "demo": True, "session_only": True}
    return {"ok": False, "demo": True, "error": "示範沙盒唔支援呢個操作"}

DEMO_PAGES = {"查詢": "可編輯", "查詢訂單": "可編輯", "做賬": "可編輯", "Dashboard": "可編輯"}
DEMO_DEPTS = {"Sales": "可編輯", "Finance": "可編輯"}

def demo_answer(q):
    q = (q or "").lower()
    if any(k in q for k in ("未付", "unpaid", "outstanding")):
        return ("示範數據：未付訂單包括 DEMO-1005（藍天科技有限公司，HK$24,500，待確認收款）"
                "同 DEMO-C002（示範殯儀服務有限公司，未付）。正式版會即時由訂單表列出全部未付。"
                "（來源：示範訂單表）")
    if any(k in q for k in ("報價", "quote", "示範公司")):
        return ("示範數據：示範公司 A上次訂單 DEMO-1001 金額 HK$3,800，已付；"
                "DEMO-1002 金額 HK$4,500，已付。兩張單由一筆 HK$8,300 收款一次對清。"
                "（來源：示範訂單表）")
    if any(k in q for k in ("收款", "對數", "payment")):
        return ("示範數據：一筆 HK$8,300 銀行收款分配去 DEMO-1001（HK$3,800）同 "
                "DEMO-1002（HK$4,500），分配明細合計等於銀行總額，唔使對第二次。"
                "（來源：示範 Finance 報表）")
    return ("示範模式只用假數據答問題，唔會查真知識庫。你可以試問："
            "「邊啲 invoice 未付？」「示範公司 A上次報價幾多？」「收款點對數？」")

def _demo_contract_pdf():
    """合成示範合約 PDF (英文內容避字型問題, 檔名中文)。"""
    lines = ["AllDesk Demo Contract", "", "Order: DEMO-1003",
             "Customer: Demo Retail Group (synthetic data)",
             "Item: Store display rack (demonstration data)",
             "Amount: HK$12,800", "", "This is synthetic demonstration data only."]
    text = "\\n".join(lines)
    stream = "BT /F1 14 Tf 56 760 Td 20 TL " + " ".join(
        f"({ln}) Tj T*" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    return out

# DEMO-1003 (Sales Transaction ID a4260c334108) 嘅示範附件
DEMO_ATTACHMENTS = {"a4260c334108": [("示範合約.pdf", _demo_contract_pdf())]}

def demo_attachments(tx_id):
    return list(DEMO_ATTACHMENTS.get(str(tx_id or ""), []))
