# Confidential + Mail Merge 原型 (已升級做完整 4 合 1 控制台)

呢個係可以直接跑嘅完整版, 唔係齋講流程。

## 完整版: `app_full.py` (4 個分頁)
跑法: `streamlit run app_full.py`
1. 知識搜尋與問答 - SQLite FTS5 索引, 先按權限過濾再檢索 Top 5, 附出處同摘要
2. 快速入庫 - Notes / 檔案上傳 / 語音錄音, 寫入 inbox + 切片入索引
3. Excel 搵單 + Mail Merge - 篩選、核對、預覽、批量 .docx/.zip
4. Confidential 驗證 - Email + OTP, Audit Log

舊版 `app.py` (2 個分頁: Confidential + Mail Merge) 仍然保留。

已測試 2026-12-11:
- 搜尋「退貨」搵到退貨指引, 搜尋「折扣」喺 Shared 模式下搵唔到機密合約, 解鎖後先搵到
- 快速入庫: 會議 Note 成功入庫並可以搜尋到
- OTP: eric.see1202@gmail.com 成功解鎖 confidential/orders
- Mail Merge: ORD-1004 成功產生 .docx

## 舊版原型

## 兩個核心要求, 點樣做到

### 1. Confidential: Email + 6 位數驗證碼
流程在 `auth.py`:
1. 輸入 Email + 揀 folder
2. 核對白名單, 唔在名單直接拒絕, 唔透露 folder 詳情
3. 限速: 15 分鐘內最多 3 次索取, 否則鎖 15 分鐘
4. 產生 6 位數 OTP, 只存 SHA256 hash, 10 分鐘有效, 最多試 5 次
5. 成功發 60 分鐘 session token, 解鎖對應 folder
6. 每次請求 / 成功 / 失敗都寫入 `audit.log.jsonl`, append-only

正式部署前一定要做:
- 將 `request_otp(demo_mode=True)` 改為經 Gmail SMTP / Gmail API 真係寄 email, 唔好喺畫面顯示驗證碼
- 白名單由 Google Sheet / DB 讀, 唔好 hardcode
- OTP store 同 session 由記憶體 dict 換成 Redis / SQLite, 否則重啟就唔見

### 2. Mail Merge: Excel 搵單 + 核對 + Word 出件
流程在 `mail_merge.py` + `app.py`:
1. 上載 Excel, 用 pandas 按單號 / 客戶名 / Email / 狀態即時篩選
2. 先對數: 漏 Email、漏必填、重複單號、金額 <=0 或 >100,000 會標示, 未修正唔建議出件
3. 揀 Word 範本, 內含 `{{客戶名稱}}` `{{訂單編號}}` `{{金額}}` 等, 逐張預覽第一行
4. 勾選要出嘅列, 批量產生獨立 .docx, 打包 .zip 下載
5. Confidential 訂單一定要先喺第 1 頁解鎖, 先可以用第 2 頁

## 點樣跑
```bash
pip install -r requirements.txt
python3 create_sample_data.py
python3 -m py_compile auth.py mail_merge.py app.py
streamlit run app.py
```

示範檔故意有問題:
- ORD-1002 漏 Email
- ORD-1003 重複單號 + 金額 250,000 異常

## 檔案
- `auth.py` - OTP + session + audit log
- `mail_merge.py` - 篩選 / 驗證 / 渲染 / 打包
- `app.py` - Streamlit 控制台, 2 個分頁
- `data/sample_orders.xlsx` - 示範訂單
- `templates/order_template.docx` - 示範 Word 範本
