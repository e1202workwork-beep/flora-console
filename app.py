"""Streamlit 控制台: Confidential 閘口 + Excel 搵單 + Mail Merge
跑法: pip install -r requirements.txt; streamlit run app.py
注意: Streamlit 係管理員控制台, 公開快速問答唔好用呢個, 要另外用 FastAPI 輕量前台。
"""
import os

import pandas as pd
import streamlit as st

from auth import check_session, logout, request_otp, verify_otp
from mail_merge import batch_merge, filter_orders, load_orders, row_to_context, validate_orders

BASE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_EXCEL = os.path.join(BASE, "data", "sample_orders.xlsx")
SAMPLE_TEMPLATE = os.path.join(BASE, "templates", "order_template.docx")

st.set_page_config(page_title="控制台 - Confidential + Mail Merge", layout="wide")
st.title("控制台")

if "session_token" not in st.session_state:
    st.session_state.session_token = None
    st.session_state.email = None

tab1, tab2 = st.tabs(["1. Confidential 驗證", "2. Excel 搵單 + Mail Merge"])

with tab1:
    st.subheader("Email + 6 位數驗證碼")
    st.caption("只有白名單 email 先可以解鎖。OTP 10 分鐘有效, 最多試 5 次, 成功後 session 60 分鐘。")
    email = st.text_input("Email", value=st.session_state.email or "")
    folder = st.selectbox("目標 Confidential 資料夾",
                          ["confidential/orders", "confidential/contracts"])
    col1, col2 = st.columns(2)
    with col1:
        if st.button("寄驗證碼去 Email"):
            res = request_otp(email, folder, demo_mode=True)
            if res.get("ok"):
                st.session_state.otp_pending = True
                st.session_state.pending_email = email
                st.session_state.pending_folder = folder
                # Demo 先顯示, 正式版一定要刪走呢行, 改為經 Gmail 寄出
                st.warning(f"Demo 模式驗證碼: {res['demo_code']} (正式版唔會顯示, 只會寄 email)")
            else:
                st.error(res.get("error"))
    with col2:
        if st.session_state.session_token:
            if st.button("登出"):
                logout(st.session_state.session_token)
                st.session_state.session_token = None
                st.session_state.email = None
                st.rerun()

    if st.session_state.get("otp_pending"):
        code = st.text_input("輸入 6 位數驗證碼", max_chars=6)
        if st.button("驗證並解鎖"):
            res = verify_otp(st.session_state.pending_email, code, st.session_state.pending_folder)
            if res.get("ok"):
                st.session_state.session_token = res["session_token"]
                st.session_state.email = res["email"]
                st.session_state.otp_pending = False
                st.success(f"已解鎖: {res['folders']}, 60 分鐘有效")
                st.rerun()
            else:
                st.error(res.get("error"))

    if st.session_state.session_token:
        chk = check_session(st.session_state.session_token)
        if chk.get("ok"):
            st.success(f"已登入: {chk['email']} | 剩 {chk['seconds_left'] // 60} 分鐘 | 可存取: {chk['folders']}")
        else:
            st.error(chk.get("error"))
            st.session_state.session_token = None

    st.divider()
    st.subheader("Audit Log (最近 20 行)")
    log_path = os.path.join(BASE, "audit.log.jsonl")
    if os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as f:
            lines = f.readlines()[-20:]
        for line in reversed(lines):
            st.code(line.strip(), language="json")

with tab2:
    st.subheader("Excel 搵單 + Mail Merge")
    is_confidential = st.checkbox("呢份訂單係 Confidential 檔", value=False)
    if is_confidential:
        chk = check_session(st.session_state.session_token, "confidential/orders") if st.session_state.session_token else {"ok": False}
        if not chk.get("ok"):
            st.warning("Confidential 訂單要先喺第 1 個分頁用 Email + 驗證碼解鎖, 先可以用 Mail Merge。")
            st.stop()

    uploaded = st.file_uploader("上載訂單 Excel (.xlsx)", type=["xlsx"])
    if uploaded or os.path.exists(SAMPLE_EXCEL):
        df = load_orders(uploaded) if uploaded else load_orders(SAMPLE_EXCEL)
        if not uploaded:
            st.info("用緊示範檔 data/sample_orders.xlsx, 你可以上載自己嘅檔取代。")
        c1, c2, c3 = st.columns(3)
        with c1:
            q_no = st.text_input("單號")
            q_customer = st.text_input("客戶名")
        with c2:
            q_email = st.text_input("Email")
            q_status = st.selectbox("狀態", ["全部"] + sorted(df["狀態"].astype(str).unique().tolist()))
        with c3:
            st.write("篩選後即時見到結果, 唔使逐格搵。")
        filtered = filter_orders(df, order_no=q_no, customer=q_customer, email=q_email, status=q_status)
        st.dataframe(filtered, use_container_width=True)

        issues = validate_orders(filtered)
        if issues:
            st.warning(f"發現 {len(issues)} 個問題, 出件前請先修正:")
            st.dataframe(pd.DataFrame(issues), use_container_width=True)
        else:
            st.success("檢查通過, 無漏填 / 重複 / 金額異常。")

        st.divider()
        st.subheader("預覽 + 出件")
        if not filtered.empty:
            first = row_to_context(filtered.iloc[0])
            st.json(first)
            selected_idx = st.multiselect("勾選要出件嘅列 (預設全部)",
                                          options=list(filtered.index),
                                          default=list(filtered.index))
            template = st.file_uploader("Word 範本 (.docx, 內含 {{客戶名稱}} 等)", type=["docx"])
            template_path = SAMPLE_TEMPLATE
            if template:
                template_path = os.path.join(BASE, "templates", "uploaded_template.docx")
                with open(template_path, "wb") as f:
                    f.write(template.read())
            if st.button("批量產生 .docx 並打包 .zip"):
                sel = filtered.loc[selected_idx]
                files, zip_path = batch_merge(sel, template_path, os.path.join(BASE, "output"))
                st.success(f"已產生 {len(files)} 份, 打包: {os.path.basename(zip_path)}")
                for f in files:
                    st.write(f"- {os.path.basename(f)}")
                with open(zip_path, "rb") as f:
                    st.download_button("下載 .zip", f, file_name=os.path.basename(zip_path))
