# 放上網 - 部署步驟 (Streamlit Cloud, 免費, 最快)

呢個 folder 已經係 deployment-ready, 入面有 app_full.py、requirements.txt、.streamlit/config.toml、Dockerfile。

## 方法 A: Streamlit Cloud (建議, 3 步)
1. 將呢個 folder 推上 GitHub (開一個 private repo, 例如 flora-console)
2. 去 https://share.streamlit.io, 用 GitHub 登入, 揀 New app
3. Repository 揀你嗰個, Branch: main, Main file path: `app_full.py`, 撳 Deploy

完成後你會得到一個 `https://xxxx.streamlit.app` 連結, 任何人開連結都用得 (Shared 區), Confidential 區仍然要 Email + OTP 先入到。

注意: 而家呢部機未登入 GitHub (`gh auth status` 顯示未登入), 所以我唔可以直接幫你推上你嘅 GitHub。要你喺 GitHub 登入一次, 或者話我知你嘅 repo 名, 我再幫你推。

## 方法 B: Render / Railway (Docker)
用 Dockerfile 直接部署, 同樣要接 GitHub。Render 免費 plan 會喺無人用嗰陣休眠, 第一次開會慢少少。

## 方法 C: Muse Space (即刻有, 唔使 GitHub)
我已經另外幫你起緊一個網上版 Space, 喺 Muse 入面直接開到, 手機 / 電腦都得。佢係完整 4 個分頁嘅網上版, 唔使等 GitHub。

## 正式上線前要改嘅嘢
- `auth.py` 入面 `demo_mode=True` 要改為真係經 Gmail 寄 OTP, 唔好喺畫面顯示驗證碼
- 白名單唔好 hardcode, 改由 Secrets / Google Sheet 讀
- OTP store / session 由記憶體改為 Redis / SQLite, 否則重啟會唔見
- `knowledge.db`、`audit.log.jsonl` 唔好入 Git, 已經喺 .gitignore 入面
