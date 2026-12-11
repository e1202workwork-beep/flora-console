"""
Excel 搵單 + 核對 + Word Mail Merge
- 用 pandas 篩選, 唔係逐格人手搵
- 先對數再出件: 漏 Email / 空白必填 / 重複單號 / 金額異常先標示
- 用 python-docx 做佔位符替換, 正式版可換 docxtpl (Jinja2, 支援迴圈同條件)
"""
import os
import re
import zipfile
from datetime import datetime

import pandas as pd
from docx import Document

REQUIRED_COLUMNS = ["訂單編號", "客戶名稱", "Email", "金額", "日期", "狀態"]
AMOUNT_WARN_THRESHOLD = 100000


def parse_bulk_orders(text):
    """一次過貼上多張單, 每行一張: 單號, 客戶, Email, 金額, 狀態。
    Tab 分隔優先 (Excel 複製貼上, 空 Email 都唔會走位), 其次 |, 再其次逗號。
    Email / 狀態可以留空, 單號齋打數字會自動加 ORD-。回傳 (DataFrame, 跳過咗嘅行)。"""
    rows, skipped = [], []
    today = pd.Timestamp.now().strftime("%Y-%m-%d")
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("訂單編號", "Order", "order")) and "客戶" in line:
            continue
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t")]
        elif "|" in line:
            parts = [p.strip() for p in line.split("|")]
        else:
            parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            skipped.append(line)
            continue
        order_no = parts[0]
        if re.fullmatch(r"\d{4,}", order_no):
            order_no = f"ORD-{order_no}"
        try:
            amount = float(str(parts[3]).replace("$", "").replace(",", "")) if len(parts) > 3 and parts[3] else 0.0
        except (TypeError, ValueError):
            amount = 0.0
        rows.append({
            "訂單編號": order_no,
            "客戶名稱": parts[1],
            "Email": parts[2] if len(parts) > 2 else "",
            "金額": amount,
            "日期": parts[5] if len(parts) > 5 and parts[5] else today,
            "狀態": parts[4] if len(parts) > 4 and parts[4] else "待處理",
        })
    return pd.DataFrame(rows, columns=["訂單編號", "客戶名稱", "Email", "金額", "日期", "狀態"]), skipped


def load_orders(path):
    df = pd.read_excel(path, dtype={"訂單編號": str})
    # 統一欄名空白
    df.columns = [str(c).strip() for c in df.columns]
    return df


def filter_orders(df, order_no=None, customer=None, email=None, status=None,
                  date_from=None, date_to=None):
    out = df.copy()
    if order_no:
        out = out[out["訂單編號"].astype(str).str.contains(str(order_no), na=False)]
    if customer:
        out = out[out["客戶名稱"].astype(str).str.contains(str(customer), na=False)]
    if email:
        out = out[out["Email"].astype(str).str.contains(str(email), na=False, case=False)]
    if status and status != "全部":
        out = out[out["狀態"].astype(str) == str(status)]
    if date_from:
        out = out[pd.to_datetime(out["日期"], errors="coerce") >= pd.to_datetime(date_from)]
    if date_to:
        out = out[pd.to_datetime(out["日期"], errors="coerce") <= pd.to_datetime(date_to)]
    return out


def validate_orders(df):
    """回傳每行的問題清單, 出件前一定要先睇"""
    issues = []
    if df.empty:
        return issues
    # 重複單號
    dup = df[df.duplicated("訂單編號", keep=False)]["訂單編號"].astype(str).unique().tolist()
    for idx, row in df.iterrows():
        problems = []
        if pd.isna(row.get("Email")) or str(row.get("Email")).strip() == "":
            problems.append("漏填 Email")
        elif "@" not in str(row.get("Email")):
            problems.append("Email 格式異常")
        if pd.isna(row.get("客戶名稱")) or str(row.get("客戶名稱")).strip() == "":
            problems.append("漏填客戶名稱")
        if pd.isna(row.get("訂單編號")) or str(row.get("訂單編號")).strip() == "":
            problems.append("漏填訂單編號")
        if str(row.get("訂單編號")) in dup:
            problems.append("重複單號")
        try:
            amt = float(row.get("金額"))
            if amt <= 0:
                problems.append("金額 <= 0")
            elif amt > AMOUNT_WARN_THRESHOLD:
                problems.append(f"金額異常 (> {AMOUNT_WARN_THRESHOLD:,})")
        except (TypeError, ValueError):
            problems.append("金額不是數字")
        if problems:
            issues.append({"row": int(idx) + 2, "訂單編號": str(row.get("訂單編號")),
                           "客戶名稱": str(row.get("客戶名稱")), "問題": "; ".join(problems)})
    return issues


def _replace_in_paragraph(paragraph, context):
    # python-docx 的 run 會將 {{...}} 拆開, 所以先合併全文再替換, 再寫返入第一個 run
    full = "".join(run.text for run in paragraph.runs)
    if "{{" not in full:
        return
    new = full
    for key, val in context.items():
        new = new.replace("{{" + key + "}}", str(val))
    if new != full:
        if paragraph.runs:
            paragraph.runs[0].text = new
            for run in paragraph.runs[1:]:
                run.text = ""


def render_docx(template_path, context, output_path):
    doc = Document(template_path)
    for p in doc.paragraphs:
        _replace_in_paragraph(p, context)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    _replace_in_paragraph(p, context)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    doc.save(output_path)
    return output_path


def row_to_context(row):
    date_val = row.get("日期")
    if hasattr(date_val, "strftime"):
        date_str = date_val.strftime("%Y-%m-%d")
    else:
        date_str = str(date_val)
    try:
        amount_str = f"{float(row.get('金額')):,.2f}"
    except (TypeError, ValueError):
        amount_str = str(row.get("金額"))
    return {
        "客戶名稱": str(row.get("客戶名稱", "")),
        "訂單編號": str(row.get("訂單編號", "")),
        "Email": str(row.get("Email", "")),
        "金額": amount_str,
        "日期": date_str,
        "狀態": str(row.get("狀態", "")),
    }


def batch_merge(df_selected, template_path, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    files = []
    for _, row in df_selected.iterrows():
        ctx = row_to_context(row)
        safe_name = re.sub(r'[\\/:*?"<>|]', "_", ctx["訂單編號"] or "unknown")
        out = os.path.join(output_dir, f"{safe_name}_{ctx['客戶名稱']}.docx")
        render_docx(template_path, ctx, out)
        files.append(out)
    zip_path = os.path.join(output_dir, f"mail_merge_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, arcname=os.path.basename(f))
    return files, zip_path
