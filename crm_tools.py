"""客戶資料 (CRM) -> 開單自動填入。欄位跟 LAHK Excel customer 頁, 不含任何真客戶資料。"""

CRM_COLS = ["簡稱", "Sub", "客戶名稱", "地址", "地址2", "國家/地區", "電話", "電郵",
            "聯絡人", "中文公司名稱", "聯絡電話", "送貨地址", "送貨時間",
            "公司簡稱", "英文公司名稱", "英文地址", "簡體公司名稱", "簡體地址", "付款條款", "備註"]

# 開單欄位 -> CRM 欄位 (按優先次序, 第一個有值就用)
FIELD_MAP = {
    "Sales": {
        "Customer": ["客戶名稱"],
        "Sub": ["Sub"],
        "Address": ["地址"],
        "Address 2": ["地址2"],
        "Country": ["國家/地區"],
        "Tel": ["電話", "聯絡電話"],
        "Email": ["電郵"],
        "Attn": ["聯絡人"],
        "Delivery Address": ["送貨地址", "地址"],
        "Delivery Attn": ["聯絡人"],
    },
    "Sales棺材": {
        "客戶": ["中文公司名稱", "客戶名稱"],
        "Sub": ["Sub"],
        "聯絡人": ["聯絡人"],
        "電話": ["聯絡電話", "電話"],
        "送貨地址": ["送貨地址"],
    },
}


def _clean(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() in ("nan","none","nat") else s


def customer_options(crm_rows):
    """[(顯示名, row_dict)], 跳過冇客戶名稱嘅空行。顯示名用簡稱方便搵。"""
    out = []
    for r in crm_rows:
        name = _clean(r.get("客戶名稱")) or _clean(r.get("中文公司名稱")) or _clean(r.get("簡稱")) or _clean(r.get("公司簡稱")) or _clean(r.get("Customer"))
        if not name:
            continue
        short = _clean(r.get("簡稱")) or _clean(r.get("公司簡稱"))
        sub = _clean(r.get("Sub"))
        out.append((f"{sub} — {name}" if sub else (f"{short} — {name}" if short and short != name else name), r))
    return out


def apply_customer(df, row_pos, customer, dept):
    """將 CRM 客戶資料填入 df 第 row_pos 行 (0-based) 對應欄位。
    只覆寫 CRM 有值嘅欄, 其他欄 (項目/價錢/日期...) 不動。回傳填咗嘅欄名。"""
    filled = []
    for target, sources in FIELD_MAP.get(dept, {}).items():
        if target not in df.columns:
            continue
        value = next((_clean(customer.get(s)) for s in sources if _clean(customer.get(s))), "")
        if value:
            df.iloc[row_pos, df.columns.get_loc(target)] = value
            filled.append(target)
    return filled
