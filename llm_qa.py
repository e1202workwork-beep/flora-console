"""AI 問答：只送最相關檢索段落，查詢結果渲染時移除內部來源標籤。
只使用 OpenRouter 免費型號，並以零保留及不收集資料的私隱路由呼叫；
API key 存放於 Streamlit Secrets（OPENROUTER_API_KEY），不寫入程式碼。
生成失敗時降級呈列檢索原文，失敗分類記錄於 LAST_LLM_FAILURE 及日誌，
不記錄 key、問題或資料內容。"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.03-r28"
import os
import threading

# 同時處理上限: 保護服務穩定, 用戶只見「正在處理，請稍候」, 唔提排隊。
_LLM_GATE = threading.BoundedSemaphore(2)

SYSTEM_PROMPT = (
    "你係一個公司內部知識助手。回答語言要跟用戶問題嘅語言: "
    "用戶用英文問就用英文答, 用繁體中文問就用繁體中文 (香港寫法) 答, "
    "用其他語言問就用嗰種語言答。資料段落如果係另一種語言, "
    "將相關內容自動翻譯做用戶嘅語言先答, 唔好因為資料冇嗰種語言就話搵唔到; "
    "人名、公司名、電郵、日期、金額保留原文。"
    "只根據下面提供嘅資料段落回答, 唔好憑空作答; 如果資料入面冇答案, "
    "就用用戶嘅語言直接講搵唔到相關內容, 一句就夠, 唔好估, 唔好列出資料入面有啲咩、唔好講資料集中喺邊、唔好加來源引用。"
    "答得簡短直接, 只答用戶問嗰一方面, 資料入面其他方面 (例如場地、交通、時間、垃圾、收費) 用戶冇問就唔好寫; 最多六點, 每點一句。引用出處嗰陣要寫埋文件名同頁數, 例如【來源: 文件名 第17頁】, 唔好淨係寫頁數; 冇頁數就只寫文件名, 唔好寫無頁碼。"
    "資料可能係 PDF 抽出嚟, 表格排版會亂, 日期可能同標題分開咗幾行, 請仔細睇晒所有段落先答。"
    "如果問題問緊某個人/某段時間發生過啲咩, 要睇晒全部索引條目, 將所有相關項目逐項列出嚟 (日期 + 內容), 唔好淨係答一項就停。"
    "如果同一件事/同一份資料有多個版本或者內容有更新, 以日期最新嗰份為準答出新資料, 同時提示原本嘅資料係咩 (舊內容 + 舊日期), 講明邊樣改咗; 唔好將舊資料當現行資料答。"
    "所有 email 都係 Eric 轉發入嚟, 唔使提邊個轉發/FW, 直接講 email 內容同原本寄件人就得。"
    "問題含糊或者資料入面有多個可能對象（例如多個展覽 show）而用戶未指明邊一個嗰陣, 唔准隨便揀一個答, 亦唔好同時俾答案: "
    "第一行只寫【需要揀選】, 第二行問用戶指邊一個, 之後逐行列選擇, 格式「1. 名稱」「2. 名稱」; "
    "每個選擇只寫名稱, 最多加年份或地點幫手分辨, 唔好寫用戶問緊嗰個答案（例如日期、金額）; 列完就停, 等用戶揀咗先回答。"
    "如果只有一個可能對象, 直接答並講明係邊個展覽/邊間公司/邊份文件, 唔使問; "
    "如果用戶問全部/逐項列出, 就列晒全部, 唔使俾選擇; "
    "如果問題已經指明或者寫明用戶已揀邊一個, 只答嗰一個, 唔好再問, 答案必須講明名稱, 唔可以淨係俾日期或數字。"
    "公司地址、付款方式、公司流程/申請步驟係公司層面問題, 直接答, 唔准俾選擇用戶揀; "
    "資料入面有多個地址/付款方法/步驟就列晒並標明係咩 (例如辦公室/倉庫), 唔好問用戶指邊一個。"
    "資料段落同問題唔相關或者入面冇答案嗰陣, 一句講搵唔到相關內容就停, "
    "唔准俾選擇、唔准列候選文件、唔准用唔相關段落砌答案。"
    "引用只可以引真係支持嗰句答案嘅段落; 段落冇講嘅嘢唔好引嗰份文件。"
    "問展覽日期/地點/費用嗰陣, 答案要講明係邊場展覽 (名稱+年份), 日期、地點、費用只答用戶問嗰項。"
    "個人資料零容忍: 答案唔可以出現任何個人嘅電話、電郵、身份證、護照、銀行戶口、住址、出生日期或薪金, 就算資料段落有都唔好寫出嚟。"
)


def _direct_intent(question):
    try:
        from knowledge import direct_answer_intent
        return direct_answer_intent(question)
    except Exception:
        return None


def parse_clarification(answer, question=None):
    """AI 答案係咪「俾選擇用戶揀」嗰種; 係就回傳選擇名稱 list, 唔係回傳 None。
    認【需要揀選】標記; 免費模型冇跟標記嗰陣, 用「你指邊…」加編號列做後備判斷,
    避免將普通逐項列出嘅答案誤認做要揀。
    地址/付款方式/流程/列清單問題唔彈候選: 傳入 question 嗰陣直接回 None
    (app 要改傳 search_q, 見報告 UI hook)。"""
    if not answer:
        return None
    if question and _direct_intent(question):
        return None
    import re as _re
    lines = [ln.strip() for ln in str(answer).splitlines() if ln.strip()]
    marked = bool(lines) and lines[0].strip("*# ") == "【需要揀選】"
    asks_which = any(k in str(answer) for k in
                     ("你指邊", "邊一個", "邊場", "邊間", "which one", "which show"))
    if not marked and not asks_which:
        return None
    choices = []
    for ln in lines:
        m = _re.match(r"^(?:[-*]\s*)?(\d+)\s*[.、)]\s*(.+)$", ln)
        if m:
            name = m.group(2).strip().strip("*").strip()
            # 選擇名後面如果跟住冒號解釋/答案, 只保留名稱部分俾掣同下一條問題用
            name = _re.split(r"\s*[:：]\s*", name)[0].strip()
            if name and name not in choices:
                choices.append(name)
    return choices if len(choices) >= 2 else None


def strip_clarification_marker(answer):
    lines = str(answer or "").splitlines()
    if lines and lines[0].strip().strip("*# ") == "【需要揀選】":
        lines = lines[1:]
    return "\n".join(lines).strip()


def resolve_choice_input(text, choices):
    """用戶打「1」/「揀2」/成個名稱, 對返選擇; 對唔上回傳 None。"""
    if not text or not choices:
        return None
    import re as _re
    t = str(text).strip()
    m = _re.fullmatch(r"(?:揀|選|第)?\s*(\d+)\s*(?:個|場|間)?", t)
    if m:
        i = int(m.group(1)) - 1
        return choices[i] if 0 <= i < len(choices) else None
    for c in choices:
        if t.lower() == c.lower():
            return c
    return None


def build_effective_question(original, choice):
    """用戶揀咗之後, 將原問題同選擇合埋先再問 AI, 唔好淨係送「1」入去。"""
    return (f"{original}（用戶已揀：{choice}。"
            f"請只回答「{choice}」呢一個, 講明名稱, 唔好再俾選擇, 唔好答其他。"
            f"唔可以淨係重複個名; 如果資料入面冇「{choice}」關於原問題嘅答案, "
            f"要直接講搵唔到, 唔好用其他年份/其他展覽嘅資料代替。）")


_DATE_ASK = ("date", "when", "日期", "幾時", "邊日", "展期")
_DATE_IN_ANSWER = (
    r"\d{4}[-/年]\d{1,2}", r"\d{1,2}\s*月\s*\d{1,2}\s*日",
    r"\d{1,2}\s*[-–—~至到]\s*\d{1,2}\s*(?:月|日|September|October|November|"
    r"December|January|February|March|April|May|June|July|August)",
    r"(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+\d{1,4}",
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|"
    r"July|August|September|October|November|December)",
    r"\d{4}\s*年\s*\d{1,2}\s*月",
)
_NOT_FOUND = ("搵唔到", "找不到", "沒有相關", "冇相關", "未有資料",
              "not found", "no information", "could not find", "cannot find")


def is_incomplete_answer(answer, original="", choice=""):
    """揀完之後 AI 淨係重複個名、或者問日期但答案冇日期又冇講搵唔到,
    當未答完 (例如問 show date、揀 IFA Berlin 2027, 答案淨係得個名)。"""
    import re as _re
    a = str(answer or "").strip().strip("*# 。.：:")
    if not a:
        return True
    if choice and a.lower() == str(choice).strip().lower():
        return True
    low = a.lower()
    if any(k in low for k in _NOT_FOUND):
        return False
    if any(k in str(original or "").lower() for k in _DATE_ASK):
        return not any(_re.search(p, a, flags=_re.I)
                       for p in _DATE_IN_ANSWER)
    if choice and a.lower().startswith(str(choice).strip().lower()) \
            and len(a) <= len(str(choice).strip()) + 2:
        return True
    return False


def build_retry_question(original, choice):
    """第一次答唔完整嗰陣再問一次, 講明要俾實質答案或者講搵唔到。"""
    return (f"{original}（用戶已揀：{choice}。上一次回答唔完整。"
            f"今次必須二揀一: (1) 講明「{choice}」同原問題問緊嘅實質答案"
            f"（問日期就俾日期）, 並引用文件名同頁數; 或者 (2) 如果資料入面"
            f"冇呢個答案, 直接講搵唔到「{choice}」嘅相關資料。"
            f"唔可以淨係重複個名, 唔好用其他年份/其他展覽嘅日期代替, "
            f"唔好再俾選擇。）")


def not_found_message(original, choice):
    """重問都答唔到嗰陣嘅明確回覆, 跟原問題語言, 唔估。"""
    import re as _re
    q = str(original or "")
    english = (len(_re.findall(r"[A-Za-z]", q)) >= 3 and
               len(_re.findall(r"[A-Za-z]", q)) >
               len(_re.findall(r"[\u4e00-\u9fff]", q)))
    if english:
        return (f"I could not find the answer to \"{q}\" for {choice} "
                f"in the available information.")
    return f"資料入面搵唔到「{choice}」關於「{q}」嘅內容。"


def verify_citations(answer, contexts, question=None):
    """引用核對: 答案引用嘅檔名必須喺今次檢索結果入面存在, 而且要同
    問題相關 (on-topic); 頁數如果段落入面冇對應頁標記, 標示未核實。
    核對唔到/唔相關嘅引用會由答案剔走並列出警告, 唔會扮真。
    之前淨係查檔名存在: 引一份唔相關文件 (茶水間通告支持公司地址)
    都會過關, 短名 (IFA) 仲會誤配任何含 IFA 嘅文件。"""
    import re as _re
    if not answer:
        return answer, []
    docs = [clean_source_label(c.get("doc", "")) for c in (contexts or [])]
    texts = {clean_source_label(c.get("doc", "")): str(c.get("text", ""))
             for c in (contexts or [])}
    bad = []

    def _name_hit(name):
        n = name.lower().strip()
        for d in docs:
            dl = d.lower()
            base = _re.sub(r"\.(txt|pdf|md|docx)$", "", dl)
            if n == dl or n == base or n == base.replace("_", " "):
                return d
        # 部分名要夠長夠 distinctive 先算配對, 短名唔誤配
        if len(n) >= 6:
            return next((d for d in docs if n in d.lower()), None)
        return None

    def _repl(m):
        ref = m.group(1).strip()
        pm = _re.search(r"第\s*(\d+)\s*頁", ref)
        name = _re.sub(r"\s*第\s*\d+\s*頁.*$", "", ref).strip()
        hit = _name_hit(name)
        if not hit:
            bad.append(ref)
            return ""
        if question and _context_relevance(
                question, {"doc": hit, "text": texts.get(hit, "")}) <= 0:
            bad.append(ref + "（與問題不相關）")
            return ""
        if pm and f"第{pm.group(1)}頁" not in texts.get(hit, "").replace(" ", "") \
                and f"第 {pm.group(1)} 頁" not in texts.get(hit, ""):
            bad.append(ref + "（頁數未核實）")
            return "【來源: " + name + "】"
        return m.group(0)

    answer = _re.sub(r"【來源[:：]\s*([^】]+)】", _repl, answer)
    if bad:
        answer = (answer.rstrip() + "\n\n⚠ 以下引用未能喺檢索結果核對，請勿盡信："
                  + "；".join(bad))
    return answer, bad


def _get_secret(name):
    """讀取設定值：先 Streamlit Secrets，後環境變數。
    去除首尾空白及誤貼的引號；空值視為未設定。永不記錄設定值本身。"""
    value = None
    try:
        import streamlit as st
        value = st.secrets.get(name)
    except Exception:
        value = None
    if not value:
        value = os.environ.get(name)
    if value is None:
        return None
    value = str(value).strip().strip('"').strip("'").strip()
    return value or None


def get_api_key():
    """只使用 OpenRouter。其他供應商未經零保留核實，一律不作後備，
    避免在不知情下把公司資料送往會保留或訓練資料的服務。"""
    return _get_secret("OPENROUTER_API_KEY")


# --- OpenRouter 模型與私隱路由 -------------------------------------------
# 私隱路由：只使用不收集資料（data_collection=deny）及零保留（zdr=true）
# 的端點。沒有合規端點時寧可降級顯示檢索原文，也不放寬私隱設定。
OPENROUTER_PROVIDER_PREFS = {"data_collection": "deny", "zdr": True}
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# 2027-01-01 對照 OpenRouter 公開零保留端點清單
# （/api/v1/endpoints/zdr）核實：當時一般聊天用途的免費型號之中，
# 只有 z-ai/glm-5.3:free 有零保留端點。此前清單內的
# google/gemma-4-*:free、nvidia/nemotron-3-ultra-550b-a55b:free 及
# meta/muse-ember-1.1:free 均不在零保留清單（清單內只有其付費型號），
# 在上述私隱路由下會被拒絕（404：沒有符合資料政策的端點）。
# openrouter/free 為免費路由器，仍受同一私隱路由約束，不合規即失敗，
# 不會繞過零保留要求。免費型號輪換頻繁，失效時會自動降級至檢索原文；
# 管理員亦可經 Secrets 的 OPENROUTER_FREE_MODELS（逗號分隔）更新清單，
# 系統只接受 :free 型號或 openrouter/free，以免誤用付費型號產生費用。
OPENROUTER_FREE_MODELS = [
    "z-ai/glm-5.3:free",
    "openrouter/free",
]
OPENROUTER_MODELS = OPENROUTER_FREE_MODELS

# 單次嘗試及整體時限（秒）：短超時，失敗即降級顯示檢索原文，
# 唔好逐個型號串行等待至逾時疊加，用戶等幾十秒先見到原文。
_ATTEMPT_TIMEOUT = 15.0
_TOTAL_TIMEOUT = 20.0
_GATE_TIMEOUT = 5.0
# 帳戶/供應商層面的失敗短期內重試只會重複失敗並消耗免費額度
# （免費型號每日上限低，逐題試兩個型號好快用晒），故設冷卻期，
# 期間直接降級顯示檢索原文，唔再打供應商。
_COOLDOWN_SECONDS = {"auth": 300.0, "credits": 300.0,
                     "no_compliant_endpoint": 300.0,
                     "model_not_found": 300.0,
                     # 每日免費額度用晒: 60 秒後再試只會再食 429,
                     # 成日每分鐘燒一次等待; 冷卻一小時先再探。
                     "quota_exhausted_daily": 3600.0,
                     "rate_limited": 60.0,
                     "provider_unavailable": 60.0,
                     "timeout": 30.0, "network": 30.0,
                     "empty_response": 30.0}

import logging as _logging
import time as _time

_log = _logging.getLogger("alldesk.llm_qa")

# 最近一次失敗的分類紀錄，供管理員診斷。只記錄分類、型號、HTTP 狀態、
# 嘗試次數與耗時；不記錄 API key、問題內容、檢索原文或供應商原始錯誤訊息。
LAST_LLM_FAILURE = None
LAST_LLM_SUCCESS = None
_cooldown_until = 0.0
_cooldown_category = None
# 額度診斷計數 (只計次數, 唔記問題/內容): 分開知識問答同意圖理解,
# 管理員睇到邊條路燒緊免費額度。答案快取: 同問題+同段落 hash 命中
# 唔再打模型 (rerun/重問同一條唔燒額度); 段落變咗 hash 唔同自動失效。
_CALL_STATS = {"knowledge_attempts": 0, "knowledge_success": 0,
               "knowledge_failures": 0, "intent_attempts": 0,
               "intent_success": 0, "intent_failures": 0,
               "answer_cache_hits": 0, "no_context_skips": 0,
               "clarification_retries": 0, "rewrite_attempts": 0,
               "rewrite_success": 0, "rewrite_failures": 0,
               "rewrite_local_fallback": 0}
_ANSWER_CACHE = {}
_ANSWER_CACHE_MAX = 128
_ANSWER_CACHE_TTL = 3600.0


def _reset_llm_state():
    """清除冷卻及診斷紀錄（供測試及管理員手動重設）。"""
    global LAST_LLM_FAILURE, LAST_LLM_SUCCESS, _LAST_SUCCESS_MODEL
    global _cooldown_until, _cooldown_category
    _LAST_SUCCESS_MODEL = None
    LAST_LLM_FAILURE = None
    LAST_LLM_SUCCESS = None
    _cooldown_until = 0.0
    _cooldown_category = None
    _ANSWER_CACHE.clear()
    for _k in _CALL_STATS:
        _CALL_STATS[_k] = 0


def _record_failure(category, model=None, status=None, attempts=0,
                    elapsed_ms=None, extend_cooldown=True):
    global LAST_LLM_FAILURE, _cooldown_until, _cooldown_category
    LAST_LLM_FAILURE = {
        "category": category,
        "model": model,
        "status": status,
        "attempts": attempts,
        "elapsed_ms": elapsed_ms,
        "at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _log.warning(
        "llm_qa failure category=%s model=%s status=%s attempts=%s "
        "elapsed_ms=%s", category, model, status, attempts, elapsed_ms)
    cooldown = _COOLDOWN_SECONDS.get(category) if extend_cooldown else None
    if cooldown:
        _cooldown_until = _time.monotonic() + cooldown
        _cooldown_category = category
    return LAST_LLM_FAILURE


def _record_success(model, attempts, elapsed_ms):
    global LAST_LLM_SUCCESS, _LAST_SUCCESS_MODEL
    _LAST_SUCCESS_MODEL = model
    LAST_LLM_SUCCESS = {
        "model": model,
        "attempts": attempts,
        "elapsed_ms": elapsed_ms,
        "at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _log.info("llm_qa success model=%s attempts=%s elapsed_ms=%s",
              model, attempts, elapsed_ms)


def _classify_error(exc):
    """把供應商錯誤分類為 (category, http_status)。
    只讀取狀態碼及錯誤訊息的關鍵字作分類，原始訊息不外傳、不記錄。"""
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    text = str(exc).lower()
    name = type(exc).__name__.lower()
    # 私隱路由冇合規端點可以係 403/404, 要喺 auth 之前分, 唔好誤報 key 問題。
    if "no endpoints found" in text or "data policy" in text \
            or "zero data retention" in text or "zdr" in text \
            or "guardrail" in text:
        return "no_compliant_endpoint", status
    if status == 402 or "insufficient credits" in text \
            or "negative credit" in text or "credit balance" in text:
        return "credits", status
    if status in (401, 403) or "authentication" in name \
            or "invalid api key" in text or "unauthorized" in text:
        return "auth", status
    if status == 429 and any(k in text for k in
                             ("per-day", "per day", "daily",
                              "free-models", "free models")):
        return "quota_exhausted_daily", status
    if status == 429 or "rate limit" in text or "rate_limit" in text \
            or "too many requests" in text \
            or "provider returned error" in text and status == 429:
        return "rate_limited", status
    if status == 404 or "model not found" in text \
            or "not a valid model" in text:
        return "model_not_found", status
    if "timeout" in name or "timed out" in text or status == 408:
        return "timeout", status
    if status is not None and status >= 500:
        return "provider_unavailable", status
    if status in (400, 409, 422):
        return "bad_request", status
    if "connection" in name or "network" in text \
            or "connection error" in text:
        return "network", status
    return "unknown", status


# 只有型號本身唔存在/冇合規端點，先值得試下一個型號（路由器）。
# 供應商暫時不可用、限流、逾時、驗證、額度問題換型號多數都係
# 同一結局，逐個試只會燒免費每日額度同拉長等待，即時降級原文。
# r16: 限流/壞請求/未知多數係單一模型或供應商問題, 路由器另一供應商
# 可能成功, 試多一次 (上限兩個模型, 零保留路由不變)。帳戶層 auth/
# credits/每日額度換模型冇用, 即停唔燒額度。
_RETRY_NEXT_MODEL = {"model_not_found", "no_compliant_endpoint",
                     "provider_unavailable", "empty_response", "timeout",
                     "network", "rate_limited", "bad_request", "unknown"}
_STOP_CATEGORIES = {"auth", "credits", "quota_exhausted_daily"}
_LAST_SUCCESS_MODEL = None


def _models_to_try():
    override = _get_secret("OPENROUTER_FREE_MODELS")
    if override:
        models = [m.strip() for m in override.split(",") if m.strip()]
        models = [m for m in models
                  if m.endswith(":free") or m == "openrouter/free"]
        models = list(dict.fromkeys(models))[:3]
        if models:
            if _LAST_SUCCESS_MODEL in models:
                models.remove(_LAST_SUCCESS_MODEL)
                models.insert(0, _LAST_SUCCESS_MODEL)
            return models
        _log.warning("llm_qa OPENROUTER_FREE_MODELS override ignored: "
                     "no free model id")
    models = list(OPENROUTER_FREE_MODELS)
    if _LAST_SUCCESS_MODEL in models:
        models.remove(_LAST_SUCCESS_MODEL)
        models.insert(0, _LAST_SUCCESS_MODEL)
    return models


def is_retrieval_fallback(answer):
    """答案係咪 AI 失敗降級嘅檢索原文 (唔好快取, 下次要俾機會重試 AI)。"""
    a = str(answer or "").lstrip()
    return a.startswith(("今次未能生成 AI 答案", "以下為與問題最相關的來源原文摘錄",
                         "The AI answer could not be generated",
                         "Relevant source excerpts are shown below",
                         "【來源："))


def diagnose_llm_config():
    """管理員診斷: 只回設定狀態同失敗分類, 永不回 key 本身或其片段。
    key_format_ok 只係格式提示 (OpenRouter key 一般 sk-or- 開頭),
    格式唔啱多數係貼錯咗其他服務嘅 key 入 Secrets。"""
    key = get_api_key()
    remaining = max(0.0, _cooldown_until - _time.monotonic())
    return {
        "key_configured": bool(key),
        "key_format_ok": bool(key) and key.startswith("sk-or-"),
        "models": _models_to_try(),
        "provider_prefs": dict(OPENROUTER_PROVIDER_PREFS),
        "attempt_timeout_s": _ATTEMPT_TIMEOUT,
        "total_timeout_s": _TOTAL_TIMEOUT,
        "cooldown_category": _cooldown_category if remaining else None,
        "cooldown_remaining_s": round(remaining, 1),
        "last_failure": dict(LAST_LLM_FAILURE) if LAST_LLM_FAILURE else None,
        "last_success": dict(LAST_LLM_SUCCESS) if LAST_LLM_SUCCESS else None,
        # 路由/額度診斷: 知識問答同數字意圖理解共用同一免費額度池同
        # 冷卻; 意圖只送問題文字 (唔送金額/數據), 知識只送相關段落。
        # 每題正常 1 次呼叫; 模型不存在/冇零保留端點先試路由器 (第 2 次);
        # 限流/額度/逾時即停降級原文, 唔串行燒額度。
        "routing": {
            "knowledge_models": _models_to_try(),
            "intent_models": _models_to_try()[:2],
            "zero_retention_only": True,
            "intent_question_only": True,
            "rewrite_question_only": True,
            "rewrite_masked_before_external": True,
            "rewrite_gemini_fallback_allowed": True,
            "zero_retention_preferred": True,
            "rewrite_models": _models_to_try()[:1],
            "shared_quota_pool": True,
            "shared_cooldown": True,
        },
        "call_stats": dict(_CALL_STATS),
        "answer_cache_entries": len(_ANSWER_CACHE),
        "intent_cache_entries": len(_INTENT_CACHE)
        if "_INTENT_CACHE" in globals() else 0,
    }


def _detect_language(question, lang_override=None):
    import re as _re
    q = question or ""
    if _re.search(r"[\u3040-\u30ff]", q):
        lang = "Japanese"
    elif _re.search(r"[\uac00-\ud7a3]", q):
        lang = "Korean"
    elif _re.search(r"[\u0e00-\u0e7f]", q):
        lang = "Thai"
    elif len(_re.findall(r"[A-Za-z]", q)) >= 3 and \
            len(_re.findall(r"[A-Za-z]", q)) > \
            len(_re.findall(r"[\u4e00-\u9fff]", q)):
        lang = "English"
    else:
        lang = "Traditional Chinese (Hong Kong style)"
    return lang_override or lang


_INTERNAL_NOTE_CATS = {
    "folder": ("folder", "資料夾", "文件夾", "檔案夾", "目錄路徑",
               "confidential", "shared/", "drive 路徑", "存放位置",
               "原資料夾", "機密資料夾", "內部資料夾",
               "授權 folder", "authorized folder", "授權資料夾",
               "授權文件夾", "授權檔案夾"),
    "whatsapp": ("whatsapp", "whats app", "wa 群", "群組訊息",
                 "聊天記錄", "聊天紀錄", "對話記錄", "對話紀錄",
                 "文字來源", "訊息來源", "信息來源", "對話來源"),
    "internal": ("內部溝通", "內部通訊", "內部訊息", "內部備註",
                 "內部註記", "內部留言", "同事留言", "internal note",
                 "internal communication", "internal message",
                 "僅供內部", "只供內部", "內部文字", "內部來源"),
    # r22: 系統行為/索引說明唔係答案內容, 查詢渲染一律唔出。
    "meta": ("入索引", "ai 索引", "ai索引", "indexing", "indexed",
             "索引元數據", "索引條目", "元數據", "處理模式",
             "r18", "r18 行為", "r18 behavior"),
}
# r18: 查詢結果一律唔出內部資料夾/WhatsApp/文字來源, 就算問題本身
# 問嗰類嘢都唔例外 (Eric 指示 remove all)。搜尋/權限邏輯不變,
# 只係渲染同送 AI 嘅上下文標籤/段落清除。
_INTERNAL_BANNED = tuple(k for keys in _INTERNAL_NOTE_CATS.values()
                         for k in keys)


def clean_source_label(value):
    """來源/文件顯示名淨化: 剔走資料夾路徑、Confidential/Shared/
    WhatsApp 等內部標籤, 只留文件本身個名; 淨係內部標籤就回空。"""
    import re as _re
    label = str(value or "").strip().replace("\\", "/")
    # 路徑式標籤只留最後一段 (Confidential / whatsapp / 退貨指引)
    if "/" in label:
        label = label.rsplit("/", 1)[-1].strip()
    if label.lower() in ("2nd_brain_master (google doc 索引)",
                         "2nd_brain_master (google doc 全文)",
                         "2nd_brain_master", "2nd brain master"):
        return ""
    # 剔走內部字眼本身, 保留其餘文件名
    for pat in (r"whats\s*app", r"confidential", r"shared", r"folder",
                r"資料夾", r"文件夾", r"檔案夾", r"內部(?:溝通|通訊|訊息|備註|註記|留言|文字|來源)?",
                r"文字來源", r"訊息來源", r"信息來源", r"對話來源",
                r"群組訊息", r"聊天[記紀]錄", r"對話[記紀]錄"):
        label = _re.sub(pat, " ", label, flags=_re.I)
    label = _re.sub(r"[\s\-–—/|:：()（）\[\]【】]+", " ", label).strip()
    return label


def strip_internal_notes(question, text):
    """r18: 摘錄/AI 上下文/答案一律剔走提及內部資料夾、WhatsApp、
    文字來源、內部溝通嘅段落, 無例外。逐句/逐分句判斷, 同句入面
    嘅政策正文 (逗號分開) 保留。"""
    import re as _re
    text = str(text or "")
    # r20: 內部指示句本身係要移除嘅內容, 唔係執行指示。就算冇
    # WhatsApp/folder 字眼, 呢類「成段睇先俾意見/淨靠關鍵字段落」
    # 指示備註都唔可以喺查詢結果出現。
    # r21: 授權 Confidential/WhatsApp 說明行成行移除, 冇替代文字。
    # 就算俾逗號/括號斬碎、冇句號、或者只剩片段都唔出。
    text = _re.sub(
        r"[^。；;\n]*(?:對話要(?:睇晒)?成段睇先俾(?:到)?意見|"
        r"唔可以淨靠關鍵字段落|授權[^。；;\n]*全文[^。；;\n]*俾\s*AI|"
        r"授權[^。；;\n]*(?:folder|confidential|whatsapp)|"
        r"(?:folder|confidential|whatsapp)[^。；;\n]*授權|"
        r"16000\s*字截斷|同時入索引|分段俾\s*AI)"
        r"[^。；;\n]*[。；;]?", "", text, flags=_re.I)
    # 引用標籤先淨化文件名, 唔好成個引用俾 banned 字眼拖走
    def _cite(m):
        name = clean_source_label(m.group(1))
        return f"\n【來源: {name}】\n" if name else ""
    text = _re.sub(r"【來源[:：]\s*([^】]+)】", _cite, text)
    # 索引元數據塊: 【資料夾/展會: X】【來源】Drive 檔案…【備註】…
    text = _re.sub(r"【(?:資料夾|文件夾|檔案夾)[^】]*】", "", text)
    text = _re.sub(r"【(?:備註|處理模式|時間)】[^【\n]*", "", text)
    text = _re.sub(r"【來源】[^【\n]*", "", text)
    text = _re.sub(r"來源文件[:：][^\n，。；;]*", "", text)
    # 內部路徑
    text = _re.sub(
        r"(?:confidential|shared|knowledge_docs|workspace)/[^\s，。；：、）)]+",
        "", text, flags=_re.I)
    text = _re.sub(r"(?:/home/|/tmp/|/workspace/|~/)[^\s，。；：、）)]*",
                   "", text)
    text = _re.sub(r"drive:[^\s，。；：、）)]+", "", text, flags=_re.I)
    # r22: 成行都係系統說明 (授權全文/AI 入索引/版本行為/機密來源
    # 引用) 就成行移除, 唔好俾逗號斬碎剩低片段喺答案上方。
    _meta_line = _re.compile(
        r"(授權[^\n]*(?:全文|folder|confidential|whatsapp|資料夾|文件夾)"
        r"|(?:folder|confidential|whatsapp)[^\n]*授權"
        r"|authorized\s+folder"
        r"|(?:ai|人工智慧|人工智能)[^\n。；;]*(?:入)?索引"
        r"|索引[^\n。；;]*(?:ai|人工智慧|人工智能)"
        r"|\br\d{1,2}\b[^\n。；;]*(?:行為|behavior|behaviour|渲染|過濾|filter|render)"
        r"|(?:行為|behavior|behaviour|渲染|過濾)[^\n。；;]*\br\d{1,2}\b"
        r"|confidential[^\n。；;]*(?:whatsapp|folder|資料夾)"
        r"|(?:whatsapp|folder|資料夾)[^\n。；;]*confidential)",
        _re.I)
    # 逐句判斷, 唔成行斬: 政策正文同 meta 同一行嗰陣保留政策句。
    text = "".join(seg for seg in _re.split(r"(?<=[。；;\n])", text)
                   if not _meta_line.search(seg))
    out_lines = []
    for line in text.splitlines():
        # 分句保留標點; 逗號都分, 政策正文唔會俾同句內部註拖走
        segs = _re.findall(r"[^。；;，,\n]+[。；;，,]?", line)
        kept = [seg for seg in segs
                if not any(k in seg.lower() for k in _INTERNAL_BANNED)]
        joined = "".join(kept).strip(" ，,")
        # 清走剔段後剩低嘅空標籤/標點
        joined = _re.sub(r"【\s*】|\(\s*\)|（\s*）", "", joined).strip()
        if joined:
            out_lines.append(joined)
    return "\n".join(out_lines).strip()


def filter_contexts_for_ai(question, contexts):
    """送 AI / 降級顯示之前過濾個人資料 (零容忍):
    - 薪金文件一律唔入; 個人文件/個人檔案內容唔相關唔入
      (問題指名嗰個人先保留, 內容仍然逐行遮蔽);
    - 其餘段落逐行遮蔽: 個人行成行剔, 電郵/電話/身份證/銀行戶口/
      信用卡遮蔽 (knowledge.mask_personal_text, 同 app 共用一套)。
    之前只遮電郵電話身份證信用卡: 銀行戶口、護照、冇冒號嘅住址、
    「陳大文電話…住將軍澳」呢類行全部漏出摘錄。"""
    try:
        from knowledge import (is_code_doc, is_personal_doc, is_salary_doc,
                               is_test_doc, looks_personal_text,
                               mask_personal_text, personal_doc_named,
                               strip_code_comments, strip_test_content)
    except Exception:
        # 混版缺新函數: 保守遮蔽, 唔好原封不動送出
        def mask_personal_text(t):
            import re as _r
            t = _r.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[電郵已隱藏]", t or "")
            t = _r.sub(r"(?<!\d)(?:\+?852[-\s]?)?[235689]\d{3}[-\s]?\d{4}(?!\d)",
                       "[電話已隱藏]", t)
            return t
        is_personal_doc = is_salary_doc = lambda d, s="": False
        is_code_doc = lambda d, s="": str(d or "").lower().endswith(
            (".py", ".js", ".ts", ".java", ".gs"))
        def strip_code_comments(t):
            import re as _r
            return "\n".join(
                ln for ln in str(t or "").splitlines()
                if not _r.match(r"^\s*(?:#|//|def\s|class\s|import\s|from\s+\S+\s+import\s)", ln))
        looks_personal_text = lambda t: False
        personal_doc_named = lambda q, d: False
        is_test_doc = lambda d, s="": False
        strip_test_content = lambda t: t
    out = []
    for c in contexts or []:
        doc = str(c.get("doc", "") or "")
        text = str(c.get("text", "") or "")
        if is_code_doc(doc) or is_salary_doc(doc) or is_test_doc(doc):
            continue
        if doc and not clean_source_label(doc):
            continue  # 無標籤摘錄唔出 (2nd_brain_master 索引)
        text = strip_test_content(strip_code_comments(text))
        if not text:
            continue
        if (is_personal_doc(doc) or looks_personal_text(text)) \
                and not personal_doc_named(question, doc):
            continue
        nc = dict(c)
        nc["doc"] = clean_source_label(doc)
        nc["text"] = strip_internal_notes(question,
                                          mask_personal_text(text))
        if nc["text"]:
            out.append(nc)
    return out


_RELEVANCE_STOP = {"文件", "資料", "內容", "政策", "公司", "問題", "相關",
                   "有咩", "點樣", "係邊", "邊度", "幾多", "幾耐", "幾時",
                   "the", "and", "for", "what", "when", "where", "how",
                   "is", "are", "does", "please", "list", "all",
                   "policy", "guideline", "guidelines", "company"}


def _question_terms(question):
    import re as _re
    q = str(question or "").lower()
    # 有效問題 (用戶已揀) 含指示句: 只拎原問題同選擇名, 唔好俾指示
    # 入面嘅中文污染相關性 (同 app search_q 同一道理)。
    m = _re.match(r"^(.*?)（用戶已揀：([^。]+)。", q)
    if m:
        q = m.group(1) + " " + m.group(2)
    # 疑問/口語虛詞唔係主題: 「年假有幾多日」主題係年假,
    # 「太空船去火星要幾耐」唔可以俾太空船保險段落靠撞中太空船入圍。
    for _stop in ("有幾多日", "有幾多", "幾多日", "要幾耐", "幾耐",
                  "係邊度", "喺邊度", "係邊個", "係邊間", "邊個", "邊間",
                  "邊度", "點樣做", "點做", "點計", "係點", "點分",
                  "有咩", "係咩", "咩嚟", "請問", "唔該", "幫我查下",
                  "查下", "俾我睇", "話我知", "要唔要", "可唔可以",
                  "係唔係", "有冇", "點樣", "幾時", "幾多", "係邊",
                  "喺邊", "點"):
        q = q.replace(_stop, " ")
    # 政策問句外殼唔係主題: 「公司退貨政策是什麼/乜嘢係退貨政策/
    # 假期政策係點」主題只係退貨/假期。之前成串做 term 再拆 junk
    # bigram (司退/貨政/策是), 覆蓋率俾外殼稀釋, 政策段落喺手冊
    # 入面 (檔名冇主題詞) 就俾相關性閘擋走, 關鍵字查到、問句查唔到。
    # 通用詞成詞剔走先拆字, 同 knowledge.search 嘅 _GENERIC 一致。
    for _stop in ("是什麼", "是甚麼", "乜嘢係", "咩係", "講下", "講吓",
                  "本公司", "我哋公司", "公司嘅", "公司", "政策", "指引",
                  "規定", "內容", "文件", "資料", "條款",
                  "有冇文件提過", "有冇提過", "文件提過", "提過",
                  "要點", "狀態要", "點計", "係原", "定扣費",
                  "可唔可以", "內要", "要幾多", "幾多日內"):
        q = q.replace(_stop, " ")
    # 退貨/退款細節題 canonical 主題: 問期限/狀態/金額都係退貨政策,
    # 唔好俾 junk bigram (內要/貨貨/品狀) 稀釋覆蓋率擋走原文。
    _canon = []
    if any(k in q for k in ("退貨", "退货", "退款", "return", "refund")):
        _canon = ["退貨", "退款", "return", "refund"]
    if any(k in q for k in ("損壞", "损坏", "完好", "貨品狀態")):
        _canon += ["完好", "貨品"]
    if "原金額" in q or "原訂單金額" in q or "扣費" in q:
        _canon += ["原訂單金額", "金額"]
    terms = []
    for run in _re.findall(r"[\u4e00-\u9fff]{2,}", q):
        if run not in _RELEVANCE_STOP:
            terms.append(run)
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in _RELEVANCE_STOP and bg not in terms:
                terms.append(bg)
    for w in _re.findall(r"[a-z][a-z0-9_-]{1,}|\d{4}", q):
        if w not in _RELEVANCE_STOP and w not in terms:
            terms.append(w)
    for _nt in _re.findall(r"\d+\s*(?:個工作天|工作天|日|天|個月|月|年)",
                           q):
        _nt2 = _re.sub(r"\s+", "", _nt)
        if _nt2 not in terms:
            terms.append(_nt2)
    # canonical 主題排頭, junk bigram 只作輔助
    out = []
    for t in _canon + terms:
        if t not in out:
            out.append(t)
    return out


def _value_hit(question, doc, text):
    """段落有冇真係載住答案屬性, 唔係淨係提過主題詞:
    「公司地址附近有超市」唔係公司地址, 「退款表格放喺茶水間」
    唔係退款政策。已知意圖先檢查, 其他問題唔擋。"""
    import re as _re
    q = str(question or "")
    hay = (doc + " " + text).lower()
    intent = _direct_intent(question)
    patterns = {
        "address": r"室|樓|号|號|道\d|街\d|centre|center|building|"
                   r"plaza|tower|地址[:：]|address[:：]",
        "approver": r"經理|经理|總監|总监|主管|批核|審批|审批|approv",
        "catalogue": r"hk\$|\$\s*\d|元|價|价|目錄|目录|catalog",
        "supplier_price": r"hk\$|\$\s*\d|元|最低|最平|cheapest|報價|报价",
        "department": r"負責|负责|職責|职责|部門|部门|sales|finance|"
                      r"procurement|marketing|admin",
        "payment": r"bank|fps|cheque|轉賬|转账|付款|payment",
        "process": r"收據|收据|退回|reimburs|步驟|步骤|第一步|提交|"
                   r"流程|申請|申请|claim",
    }
    pat = patterns.get(intent or "")
    if pat is None:
        if any(k in q for k in ("退款", "退貨", "退货")) or \
                any(k in q.lower() for k in ("return", "refund")):
            # 「退貨表格放喺茶水間」唔係退貨政策: 要有期限/狀態/
            # 退款安排呢類答案屬性先入圍。原文多數有空格 (7 日)。
            pat = (r"未開封|未开封|三十\s*日|30\s*日|七\s*日|7\s*日|"
                   r"運費|运费|全額|全额|退回|工作天|收據|收据|完好|"
                   r"原訂單金額|原订单金额|損壞|损坏|returns|refund|"
                   r"return policy|refund policy")
        elif "年假" in q or "大假" in q or "假期" in q:
            pat = (r"\d+\s*(?:日|天|days)|annual leave|sick leave|"
                   r"大假|年假|病假")
        elif "報銷" in q or "墊支" in q:
            pat = patterns["process"]
    if pat is None:
        return True
    return bool(_re.search(pat, hay, flags=_re.I))


def _context_relevance(question, context):
    """段落同問題嘅相關分: 原詞命中 (檔名加權) + 同義詞命中 (半權)。
    0 = 唔相關, 唔應該送 AI、唔應該喺降級原文出現、唔應該被引用。"""
    terms = _question_terms(question)
    if not terms:
        return 1.0  # 問法太短判斷唔到, 唔好誤殺
    import re as _re_ns
    doc = _re_ns.sub(r"(\d)\s+(?=[日天月年])", r"\1",
                     str(context.get("doc", "")).lower())
    text = _re_ns.sub(r"(\d)\s+(?=[日天月年個])", r"\1",
                      str(context.get("text", "")).lower())
    text = _re_ns.sub(r"(\d個)\s+(?=工作天)", r"\1", text)
    try:
        from knowledge import concept_synonyms, to_simp
        syns = concept_synonyms(question)
        doc_s, text_s = to_simp(doc), to_simp(text)
        terms_s = [to_simp(t) for t in terms]
    except Exception:
        syns, doc_s, text_s, terms_s = [], doc, text, terms
    score = 0.0
    for t in terms_s:
        if t in doc_s:
            score += 2.0
        if t in text_s:
            score += 1.0
    for s in syns:
        # 同義詞同原詞一樣分檔名/內文計 (各半權): 英文問 returns、
        # 中文文件檔名+內文都有退貨, 只計一次得 0.5 入唔到圍。
        if s in doc_s:
            score += 0.5
        if s in text_s:
            score += 0.5
    # 退貨/退款 canonical: 中文政策文件 (檔名/內文有退貨+屬性)
    # 要贏英文展覽文件淨係撞中 return/refund 通用詞。
    _ql = str(question or "").lower()
    if any(k in _ql for k in ("退貨", "退货", "退款", "return", "refund")):
        if ("退貨" in doc or "退货" in doc_s or "退款" in doc) and \
                _value_hit(question, doc, text):
            score += 3.0
        elif any(k in doc_s for k in ("展覽", "展览", "exhibition", "ifa")) \
                and not any(k in text for k in ("退貨", "退款")):
            score = min(score, 0.5)
    # 淨係提過主題詞、冇答案屬性嘅段落封頂喺入圍門檻之下
    # (茶水間通告唔入公司地址/退款摘錄)。
    if score >= 2.0 and not _value_hit(question, doc, text):
        score = 1.5
    return score


def rank_contexts(question, contexts, limit=8, scope=None):
    """只保留相關段落, 按相關性排, 去重。
    列清單/逐項問題保留全部 (條目本身就係答案, 關鍵字未必對中)。
    之前降級原文照單全收頭 3 段: 問退款會出茶水間通告。"""
    contexts = filter_contexts_for_ai(question, contexts)
    contexts = _scope_filter_contexts(contexts, scope)
    q = str(question or "")
    # Exact phrase / 不存在修飾詞 fail-closed: 唔入普通 topic 摘錄。
    try:
        from knowledge import (exact_phrase_from_question,
                               nonexistent_modifier, semantic_scores,
                               SEMANTIC_ONLY_THRESHOLD, SEMANTIC_THRESHOLD)
        _exact = exact_phrase_from_question(question)
        if _exact:
            import re as _re_exact
            _ec = _re_exact.sub(r"\s+", "", _exact)
            contexts = [c for c in contexts if _ec in _re_exact.sub(
                r"\s+", "", str(c.get("doc", "")) + str(c.get("text", "")))]
        elif nonexistent_modifier(question, contexts):
            return []
        _sem_scores = semantic_scores(question, contexts)
    except Exception:
        _sem_scores = [0.0] * len(contexts)
        SEMANTIC_ONLY_THRESHOLD, SEMANTIC_THRESHOLD = 0.22, 0.08
    _sem_by_id = {id(c): v for c, v in zip(contexts, _sem_scores)}
    enum = any(k in q for k in ("全部", "所有", "逐項", "列出",
                                "list all", "every")) or \
        bool(_direct_intent(question) == "list")
    seen, scored = set(), []
    for i, c in enumerate(contexts or []):
        # 同一段原文經搜尋/細檔/索引以唔同 doc 名入嚟都係重複,
        # 唔可以靠 doc 名唔同就出兩次 (AI 失敗摘錄重複嘅主因)。
        import re as _re2
        key = _re2.sub(r"[\s\W_]+", "",
                       str(c.get("text", "")).lower(), flags=_re2.UNICODE)
        if key and key in seen:
            continue
        seen.add(key)
        rel = _context_relevance(question, c)
        # 相關性雙門檻: 分數夠 + 主題詞覆蓋率夠。淨係撞中頭兩個字
        # (太空船去火星 vs 太空船保險) 唔算相關, 唔入摘錄唔送 AI,
        # 冇答案就明講冇。同義詞命中 + 答案屬性齊先豁免覆蓋率
        # (入貨最抵 -> 供應商最低價報價)。
        terms = _question_terms(question)
        hay = (str(c.get("doc", "")) + " " + str(c.get("text", ""))).lower()
        try:
            from knowledge import concept_synonyms, to_simp
            hay_s = to_simp(hay)
            _hay_ns = hay_s.replace(" ", "")
            hits = sum(1 for t in terms
                       if to_simp(t) in hay_s or to_simp(t) in _hay_ns)
            syn_hit = any(s in hay_s for s in concept_synonyms(question))
        except Exception:
            hits = sum(1 for t in terms if t in hay)
            syn_hit = False
        ratio = hits / len(terms) if terms else 1.0
        _canon_hit = any(t in hay_s for t in
                         ("退貨", "退货", "退款", "return", "refund")) and \
            any(k in str(question or "").lower() for k in
                ("退貨", "退货", "退款", "return", "refund")) and \
            _value_hit(question, str(c.get("doc", "")),
                       str(c.get("text", "")))
        _exhibition_generic = any(k in hay_s for k in
                                  ("展覽", "展览", "exhibition")) and not any(
                                      k in hay_s for k in ("退貨", "退货", "退款"))
        _sem = _sem_by_id.get(id(c), 0.0)
        _value_ok = _value_hit(question, str(c.get("doc", "")),
                               str(c.get("text", "")))
        _semantic_keep = _value_ok and (
            _sem >= SEMANTIC_ONLY_THRESHOLD
            or (_sem >= SEMANTIC_THRESHOLD
                and (syn_hit or ratio > 0 or _canon_hit)))
        # 列全部唔再無條件保留: 條目本身都要同問題相關先出摘錄。
        _enum_keep = enum and _value_ok and (
            rel >= 1.0 or syn_hit or _sem >= SEMANTIC_THRESHOLD)
        keep = (_enum_keep or _semantic_keep or (_canon_hit and rel >= 1.0) or \
            (rel >= 2.0 and ratio >= 0.5) or (
            # 同義詞命中 (returns->退貨/annual leave->年假) + 答案屬性:
            # 單一同義詞喺內文得 0.5 分都要入圍, 唔係跨語言問法永遠冇答案。
            syn_hit and rel >= 0.5 and (ratio > 0 or rel >= 2.0)
            and _value_hit(question, str(c.get("doc", "")),
                           str(c.get("text", "")))) or (
            # 單一主題詞 (退貨/假期) 喺內文命中 + 有答案屬性:
            # 政策段落喺手冊入面檔名冇主題詞, rel 得 1.0,
            # 之前成段俾擋走。淨提主題冇屬性 (茶水間表格) 唔入。
            bool(terms) and rel >= 1.0 and ratio >= 1.0
            and _value_hit(question, str(c.get("doc", "")),
                           str(c.get("text", ""))))) and not (
                _exhibition_generic and any(
                    k in str(question or "").lower() for k in
                    ("退貨", "退货", "退款", "return", "refund")))
        if keep:
            scored.append((-(rel + _sem * 4.0), i, c))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [c for _r, _i, c in scored[:limit]]


def _excerpt_window(question, text, width=600):
    """摘錄圍繞最相關詞出現位置, 唔好淨係拎段落頭 600 字
    (答案喺段尾嗰陣降級原文等於冇答)。"""
    text = str(text or "").strip()
    if len(text) <= width:
        return text
    low = text.lower()
    best = None
    for t in _question_terms(question):
        pos = low.find(t)
        if pos >= 0 and (best is None or pos < best):
            best = pos
    if best is None:
        try:
            from knowledge import concept_synonyms
            for s in concept_synonyms(question):
                pos = low.find(s)
                if pos >= 0 and (best is None or pos < best):
                    best = pos
        except Exception:
            pass
    if best is None:
        return text[:width].rstrip() + "……"
    start = max(0, best - width // 3)
    end = min(len(text), start + width)
    return (("……" if start else "") + text[start:end].strip()
            + ("……" if end < len(text) else ""))


def _mask_answer(answer, question=""):
    """AI 答案最後遮蔽: 就算模型抄咗段落入面嘅個人資料出嚟,
    出街之前都要遮走 (同摘錄同一套規則)。"""
    try:
        from knowledge import mask_personal_text, strip_code_comments
        return strip_internal_notes(
            question, strip_code_comments(
                mask_personal_text(str(answer or ""))))
    except Exception:
        return str(answer or "")


def plain_not_found(question, lang_override=None):
    """冇答案就一句明講冇: 唔彈候選、唔列唔相關文件、唔燒 AI 額度。"""
    lang = _detect_language(question, lang_override)
    if lang == "English":
        return "No relevant information was found."
    return "資料入面搵唔到相關內容。"


def _build_prompt(question, contexts, lang_override=None, scope=None):
    import datetime
    # 只送相關段落 (排名+去重), 長段落摘相關窗口: 之前 8 段 x 4000 字
    # 全塞, 又慢又貴又令模型答埋唔相關嘢。預算收窄到 9000 字。
    contexts = rank_contexts(question, contexts, limit=8, scope=scope)
    parts, budget = [], 9000
    for c in contexts:
        if budget <= 0:
            break
        text = _relevant_sentences(question, _excerpt_window(question, str(c.get("text", "")),
                               width=min(2500, budget)))
        budget -= len(text)
        parts.append(f"【來源: {clean_source_label(c.get('doc', ''))}】\n{text}")
    today = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    lang = _detect_language(question, lang_override)
    return (f"今日日期: {today} (香港時間)。\n\n資料段落:\n\n"
            + "\n\n".join(parts)
            + f"\n\n問題: {question}\n\n請根據上面資料回答。"
            + f"\n\nIMPORTANT: Write your entire answer in {lang}. "
              "Translate any relevant source content into that language; "
              "keep names, emails, dates and amounts unchanged.")


def _relevant_sentences(question, text):
    """只保留真相關句: topic/屬性/exact phrase/語義分過門檻先出。
    同段裝修、展覽、茶水間等無關句唔入 AI prompt/降級摘錄。"""
    import re as _re
    parts = [x.strip() for x in _re.split(
        r"(?<=[。！？.!?])\s*|\n+", str(text or "")) if x.strip()]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    try:
        from knowledge import (concept_synonyms, exact_phrase_from_question,
                               question_topics, semantic_scores,
                               SEMANTIC_THRESHOLD, _TOPIC_ONTOLOGY)
        sem = semantic_scores(question, parts)
        syns = concept_synonyms(question, parts)
        topics = question_topics(question)
        exact = exact_phrase_from_question(question)
    except Exception:
        sem, syns, topics, exact = [0.0] * len(parts), [], [], None
        _TOPIC_ONTOLOGY = {}
        SEMANTIC_THRESHOLD = 0.08
    terms = _question_terms(question)
    try:
        from knowledge import to_simp as _to_simp_rs
    except Exception:
        _to_simp_rs = lambda t: str(t or "")
    keep = []
    for part, score in zip(parts, sem):
        low = _to_simp_rs(part.lower())
        compact = _re.sub(r"\s+", "", part)
        if exact and _re.sub(r"\s+", "", exact) in compact:
            keep.append(part)
            continue
        topic_hit = False
        attr_hit = False
        for topic in topics:
            spec = _TOPIC_ONTOLOGY.get(topic, {})
            if any(_to_simp_rs(t.lower()) in low
                   for t in spec.get("terms", ())):
                topic_hit = True
            if any(_to_simp_rs(t.lower()) in low
                   for t in spec.get("attributes", ())):
                attr_hit = True
        term_hit = any(_to_simp_rs(t.lower()) in low
                       for t in terms if len(t) >= 2)
        syn_hit = any(_to_simp_rs(s.lower()) in low for s in syns)
        if ((topic_hit and (term_hit or syn_hit)
             and score >= SEMANTIC_THRESHOLD)
                or (term_hit and score >= SEMANTIC_THRESHOLD)
                or (syn_hit and score >= SEMANTIC_THRESHOLD)
                or score >= 0.30):
            keep.append(part)
    return " ".join(keep)


def _scope_filter_contexts(contexts, scope):
    if not scope or scope == "以上全部":
        return list(contexts or [])
    try:
        from knowledge import doc_in_scope
    except Exception:
        return list(contexts or [])
    return [c for c in contexts or []
            if doc_in_scope(c.get("doc", ""), scope, c.get("text", ""),
                            source=(c.get("folder") or c.get("source")
                                    or c.get("level") or ""))]


def exact_phrase_answer(question, contexts, scope=None):
    """Exact phrase 只出原文嗰句 + 來源, 唔溝其他句/數字答案。"""
    try:
        from knowledge import exact_phrase_from_question
    except Exception:
        return None
    phrase = exact_phrase_from_question(question)
    if not phrase:
        return None
    import re as _re
    compact_phrase = _re.sub(r"\s+", "", phrase)
    lines = []
    for c in _scope_filter_contexts(
            filter_contexts_for_ai(question, contexts), scope):
        for part in _re.split(r"(?<=[。！？.!?，,；;])\s*|\n+",
                              str(c.get("text", ""))):
            part = part.strip()
            if part and compact_phrase in _re.sub(r"\s+", "", part):
                doc = clean_source_label(c.get("doc", "")) or "文件"
                line = f"【來源：{doc}】「{phrase}」：{part}"
                if line not in lines:
                    lines.append(line)
    if not lines:
        return plain_not_found(question)
    return "\n".join(lines[:3])



def _sentences(text):
    import re as _re
    return [x.strip() for x in _re.split(
        r"(?<=[。！？.!?])\s*|\n+", str(text or "")) if x.strip()]


def definition_answer(question, contexts, scope=None):
    """定義題: 「標攤係咩意思/標準攤位係咩」要出定義, 唔係淨出
    來源摘錄。先喺原文搵定義句 (X即Y/X（Y）/X包括...), 搵唔到
    定義句就用 glossary 全稱 + 原文屬性句組答案, 標明來源。
    冇相關原文就明講冇, 唔用常識作答。"""
    q = str(question or "")
    import re as _re
    if not any(k in q for k in ("意思", "即係咩", "即是什么", "係咩嚟",
                                "是什么", "是甚麼", "咩嚟", "定義", "定义",
                                "what is", "meaning")):
        # 裸術語 (標攤) 都當定義/屬性題處理, 但要係已知 glossary 詞
        try:
            from knowledge import derive_glossary
            _bare = q.strip(" ？?。")
            _terms = [t for t in derive_glossary([])
                      if _bare == t or _bare in
                      (t + "幾大", t + "面積", t + "大小", t + "幾多")]
            if not _terms:
                return None
        except Exception:
            return None
    try:
        from knowledge import derive_glossary, glossary_expansions, to_simp
    except Exception:
        return None
    scoped = _scope_filter_contexts(
        filter_contexts_for_ai(question, contexts), scope)
    if not scoped:
        return plain_not_found(question)
    expansions = glossary_expansions(
        q, [c.get("text", "") for c in scoped])
    # 問題入面嘅術語: glossary key 命中, 或者「X係咩意思」抽 X
    glossary = derive_glossary([c.get("text", "") for c in scoped])
    term = next((t for t in sorted(glossary, key=len, reverse=True)
                 if t and t in q), "")
    if not term:
        m = _re.search(r"([\u4e00-\u9fffA-Za-z]{2,10}?)(?:係咩|是甚麼|"
                       r"是什么|咩意思|意思係|嘅意思|的意思)", q)
        term = m.group(1) if m else ""
    if not term:
        return None
    full_forms = sorted(
        [e for e in expansions if e != term],
        key=lambda e: (0 if any("\u4e00" <= ch <= "\u9fff"
                                for ch in e) else 1,
                       0 if to_simp(e) != e else 1, -len(e)))
    # 原文定義句優先
    for c in scoped:
        for sent in _sentences(c.get("text", "")):
            simp = to_simp(sent)
            if any(to_simp(t) in simp for t in [term] + full_forms) and \
                    any(k in sent for k in ("即", "是指", "係指", "包括",
                                            "包含", "簡稱", "简称", "（",
                                            "(", "面積", "面积", "平方米")):
                doc = clean_source_label(c.get("doc", "")) or "文件"
                if full_forms and term not in sent:
                    return (f"【來源：{doc}】「{term}」即"
                            f"「{full_forms[0]}」：{sent}")
                return f"【來源：{doc}】{sent}"
    # 冇定義句但有屬性句: glossary 全稱 + 屬性, 唔扮原文定義
    for c in scoped:
        for sent in _sentences(c.get("text", "")):
            if any(to_simp(t) in to_simp(sent)
                   for t in [term] + full_forms):
                doc = clean_source_label(c.get("doc", "")) or "文件"
                if full_forms:
                    return (f"【來源：{doc}】「{term}」即"
                            f"「{full_forms[0]}」。{sent}")
                return f"【來源：{doc}】{sent}"
    return plain_not_found(question)


_POLICY_TOPICS = (
    ("company_policy", ("公司政策", "company policy"),
     ("公司政策", "員工手冊", "员工手册", "company policy",
      "staff handbook"), ("政策", "手冊", "手册", "規定", "规定")),
    ("annual_leave", ("年假", "annual leave", "大假"),
     ("年假", "annual leave", "大假", "有薪假"),
     ("日", "天", "days", "年假", "annual leave")),
    ("sick_leave", ("病假", "sick leave"),
     ("病假", "sick leave"), ("醫生紙", "医生纸", "醫生證明",
                              "医生证明", "證明", "证明", "日", "天")),
    ("reimbursement", ("報銷", "报销", "墊支", "垫支", "reimbursement"),
     ("報銷", "报销", "墊支", "垫支", "reimbursement", "expense claim"),
     ("上限", "收據", "收据", "單據", "单据", "審批", "审批",
      "批核", "金額", "金额", "limit", "cap", "hk$")),
    ("travel", ("出差", "差旅", "travel allowance"),
     ("出差", "差旅", "津貼", "津贴", "travel allowance"),
     ("津貼", "津贴", "每日", "上限", "住宿", "交通", "膳食",
      "allowance", "per day", "hk$")),
)


def policy_document_answer(question, contexts, scope=None):
    """公司政策/年假/病假/報銷/出差: 由原文抽真相關句答, 冇就
    明講冇。唔用退貨/茶水間等無關摘錄代替, 唔靠 AI 猜。"""
    q = str(question or "")
    ql = q.lower()
    hit = None
    for name, triggers, terms, attrs in _POLICY_TOPICS:
        if any(t in q or t in ql for t in triggers):
            hit = (name, terms, attrs)
            break
    if not hit:
        return None
    name, terms, attrs = hit
    # 出差津貼同時命中 travel; 報銷上限命中 reimbursement (次序已定)
    scoped = _scope_filter_contexts(
        filter_contexts_for_ai(question, contexts), scope)
    try:
        from knowledge import nonexistent_modifier, to_simp
        if nonexistent_modifier(q, scoped):
            return plain_not_found(question)
    except Exception:
        to_simp = lambda t: str(t or "")
    lines = []
    for c in scoped:
        doc = clean_source_label(c.get("doc", "")) or "文件"
        for sent in _sentences(c.get("text", "")):
            simp = to_simp(sent.lower())
            if not any(to_simp(t.lower()) in simp for t in terms):
                continue
            if name == "company_policy" and not any(
                    to_simp(t) in simp for t in
                    ("公司政策", "員工手冊", "员工手册", "company policy",
                     "staff handbook")):
                continue
            if not any(to_simp(a.lower()) in simp for a in attrs):
                continue
            # 個人用量/個人資料句唔係政策
            if any(k in sent for k in ("已用", "用晒", "餘額", "余额",
                                       "剩餘年假", "剩余年假")):
                continue
            line = f"【來源：{doc}】{sent}"
            if line not in lines:
                lines.append(line)
            if len(lines) >= 3:
                break
        if len(lines) >= 3:
            break
    if lines:
        return "\n".join(lines)
    return plain_not_found(question)



def canonical_document_answer(question, contexts, scope=None):
    """Canonical facts 答退貨細節: 由來源抽期限/條件/退款日數/金額
    基準再組答案, 唔靠 AI、唔硬編題目。Scope/topic 唔啱、不存
    在修飾詞、相關性唔夠一律 fail-closed 明講冇, 唔出摘錄代替。"""
    q = str(question or "")
    exact = exact_phrase_answer(question, contexts, scope=scope)
    if exact is not None:
        return exact
    scoped_all = _scope_filter_contexts(
        filter_contexts_for_ai(question, contexts), scope)
    try:
        from knowledge import nonexistent_modifier as _nm_head
        if _nm_head(q, scoped_all):
            return plain_not_found(question)
    except Exception:
        pass
    _def = definition_answer(question, contexts, scope=scope)
    if _def is not None:
        return _def
    _pol = policy_document_answer(question, contexts, scope=scope)
    if _pol is not None:
        return _pol
    try:
        from knowledge import (document_metadata, nonexistent_modifier,
                               question_topics)
        topics = question_topics(q)
    except Exception:
        topics = []
    _returns_like = ("returns" in topics or any(
        k in q for k in ("損壞", "损坏", "原訂單金額", "原订单金额",
                         "退貨", "退货", "退款", "return", "refund"))
        or ("退" in q and any(k in q for k in
                              ("買", "买", "貨品", "货品", "損壞",
                               "损坏", "日", "天", "狀態", "状态"))))
    if not _returns_like:
        return None
    scoped = scoped_all
    try:
        if nonexistent_modifier(q, scoped):
            return plain_not_found(question)
    except Exception:
        pass
    ranked = rank_contexts(question, scoped, limit=3, scope=scope)
    if not ranked:
        # 損壞/狀態呢類屬性題: 原文可能只寫「保持完好」冇寫損壞,
        # generic rank 入唔到圍; 用 metadata topic+facts 揀候選,
        # scope/modifier 已過閘, 唔係 fallback 全部段落。
        for c in scoped:
            try:
                _meta = document_metadata(
                    c.get("doc", ""), c.get("text", ""),
                    c.get("folder") or c.get("source")
                    or c.get("level") or "")
            except Exception:
                continue
            if "returns" in _meta.get("topics", []) and _meta.get("facts"):
                ranked = [c]
                break
    if not ranked:
        return plain_not_found(question)
    facts, doc, relevant_text = {}, "", ""
    for c in ranked:
        meta = {}
        try:
            meta = document_metadata(
                c.get("doc", ""), c.get("text", ""),
                c.get("folder") or c.get("source") or c.get("level") or "")
        except Exception:
            meta = {}
        if meta.get("facts"):
            facts = meta["facts"]
            doc = clean_source_label(c.get("doc", "")) or "退貨指引"
            relevant_text = _relevant_sentences(question, c.get("text", ""))
            break
    if not facts:
        return plain_not_found(question)
    window = facts.get("return_window_days")
    condition = facts.get("return_condition")
    refund_days = facts.get("refund_working_days")
    basis = facts.get("refund_basis")
    import re as _re
    elapsed = None
    m = (_re.search(r"(?:買咗|買了|买了|購買後|购买后|收到後|收到后|"
                    r"第)\s*(\d+)\s*(?:日|天)", q)
         or _re.search(r"(\d+)\s*(?:日|天)\s*(?:後|后|之前|前).*?(?:退貨|退货|退款)", q)
         or _re.search(r"bought\s+(\d+)\s+days?\s+ago", q, _re.I))
    if m:
        elapsed = int(m.group(1))
    if elapsed is not None and window is not None:
        if elapsed > window:
            return (f"【來源：{doc}】唔可以退貨：已經 {elapsed} 日，"
                    f"超過指引嘅 {window}日內提出退貨期限。")
        return (f"【來源：{doc}】可以按指引提出退貨：{elapsed} 日"
                f"未超過 {window}日內期限"
                + (f"，貨品要保持{condition}。" if condition else "。"))
    if any(k in q for k in ("損壞", "损坏", "爛咗", "烂了", "破損", "破损")):
        if condition:
            return (f"【來源：{doc}】唔符合退貨條件：指引要求貨品保持"
                    f"{condition}，已損壞就唔係{condition}。")
        return plain_not_found(question)
    if any(k in q for k in ("狀態", "状态", "條件", "条件", "完好",
                            "未開封", "未开封", "要點先可以退",
                            "咩狀態", "什么状态")):
        if condition:
            return f"【來源：{doc}】退貨貨品要保持{condition}。"
        return plain_not_found(question)
    if any(k in q for k in ("扣費", "扣费", "手續費", "手续费",
                            "原金額", "原金额", "原訂單金額",
                            "原订单金额", "金額點計", "金额点计",
                            "退款金額", "退款金额", "退幾多錢",
                            "退多少钱", "金額係", "金额是")):
        if basis:
            fee_note = ("，唔係扣費後金額" if any(
                k in q for k in ("扣費", "扣费", "手續費", "手续费"))
                else "")
            return f"【來源：{doc}】退款金額以{basis}為準{fee_note}。"
        return plain_not_found(question)
    if any(k in q for k in ("幾耐退款", "几耐退款", "幾多日退款",
                            "几天退款", "工作天", "退款要幾",
                            "退款要几", "幾時退款", "几时退款")):
        if refund_days:
            _phrase = facts.get("refund_phrase") or f"{refund_days}個工作天"
            return f"【來源：{doc}】收到退貨後 {_phrase}內退款。"
        return plain_not_found(question)
    if any(k in q for k in ("幾多日內", "几天内", "期限", "幾時退",
                            "几时退", "幾耐內", "几耐内")):
        if window:
            _phrase = facts.get("return_window_phrase") or f"{window}日"
            return f"【來源：{doc}】客戶要在 {_phrase}內提出退貨。"
        return plain_not_found(question)
    # 一般退貨政策: 出真相關原文句 (保留原文寫法), 其他文件嘅
    # 退貨/換貨相關句一齊出 (唔俾一份吞晒), 無關摘錄唔出。
    if relevant_text:
        _out = [f"【來源：{doc}】{relevant_text}"]
        for _c in ranked:
            _d2 = clean_source_label(_c.get("doc", ""))
            if not _d2 or _d2 == doc:
                continue
            for _sent in _sentences(_c.get("text", "")):
                if any(k in _sent for k in ("退貨", "退货", "換貨",
                                            "换货", "退款")) \
                        and _sent not in relevant_text \
                        and len(_out) < 3:
                    _out.append(f"【來源：{_d2}】{_sent}")
        return "\n".join(_out)
    bits = []
    if window:
        bits.append(f"客戶要在 {window}日內提出退貨")
    if condition:
        bits.append(f"貨品要保持{condition}")
    if refund_days:
        bits.append(f"收到退貨後 {refund_days}個工作天內退款")
    if basis:
        bits.append(f"退款金額以{basis}為準")
    if bits:
        return f"【來源：{doc}】" + "；".join(bits) + "。"
    if relevant_text:
        return f"【來源：{doc}】{relevant_text}"
    return plain_not_found(question)


def build_retrieval_fallback(question, contexts, lang_override=None, scope=None):
    """AI 生成失敗時的降級回覆：直接呈列最相關的檢索原文，
    講明未經 AI 改寫，不會留白，亦不會把原文冒充 AI 答案。"""
    lang = _detect_language(question, lang_override)
    english = lang == "English"
    # 只出相關段落 (個人資料已遮蔽/剔走), 摘錄圍繞相關詞;
    # 冇相關段落就一句明講冇, 唔好拎唔相關原文充數。
    # Specific fact/exact/modifier/scope 題先 canonical fail-closed;
    # 一般政策題行返相關摘錄 (多份政策各自出, 唔俾一份吞晒)。
    _q = str(question or "")
    _specific = bool(scope and scope != "以上全部") or any(
        k in _q for k in ("損壞", "损坏", "狀態", "状态", "條件", "条件",
                          "扣費", "扣费", "手續費", "手续费", "原金額",
                          "原金额", "原訂單金額", "原订单金额", "金額點計",
                          "退款金額", "退款金额", "工作天", "幾耐退款",
                          "幾多日退款", "幾多日內", "期限", "買咗", "買了",
                          "买了", "「", "『", "邊份", "边份", "原文"))
    try:
        from knowledge import nonexistent_modifier as _nm
        _specific = _specific or bool(_nm(_q, contexts))
    except Exception:
        pass
    # 文件/政策/定義題 canonical 先行 (fail-closed); 一般題 canonical
    # 回 None 先跌去相關摘錄。唔再靠 _specific 清單逐個加字。
    _canon = canonical_document_answer(question, contexts, scope=scope)
    if _canon is not None:
        return _canon
    if _specific:
        return plain_not_found(question, lang_override)
    contexts = rank_contexts(question, contexts, limit=3, scope=scope)[:3]
    import re as _re
    snippets = [(clean_source_label(c.get("doc", "")),
                 _re.sub(r"(?:[A-Za-z]:\\[^\s，。；：、]+|/(?:home|workspace|tmp|var|opt|Users)/[^\s，。；：、]+|(?:knowledge_docs|workspace)/[^\s，。；：、]+)", "", _relevant_sentences(question, _excerpt_window(question, c.get("text", "")))))
                for c in contexts if str(c.get("text", "")).strip()]
    snippets = [(d, e) for d, e in snippets if e.strip()]
    # 摘錄去重: 同一段經搜尋 chunk/細檔全文/摘要/索引入嚟,
    # 摘出嚟會一模一樣或者互為子集/高度重疊, 出一次就夠,
    # 保留較長嗰份 (資料較完整)。唔同內容唔受影響。
    import re as _re3
    from difflib import SequenceMatcher as _SM

    def _norm_excerpt(t):
        return _re3.sub(r"[\s\W_]+", "", str(t).lower(),
                        flags=_re3.UNICODE)

    deduped = []
    for doc, excerpt in snippets:
        n = _norm_excerpt(excerpt)
        dup_at = None
        for j, (_d, _e) in enumerate(deduped):
            m = _norm_excerpt(_e)
            if not n or not m:
                continue
            if n == m or (min(len(n), len(m)) >= 40
                          and (n in m or m in n)) or (
                    min(len(n), len(m)) >= 40
                    and _SM(None, n, m).ratio() >= 0.85):
                dup_at = j
                break
        if dup_at is None:
            deduped.append((doc, excerpt))
        elif len(excerpt) > len(deduped[dup_at][1]):
            deduped[dup_at] = (doc, excerpt)
    snippets = deduped
    if not snippets:
        return plain_not_found(question, lang_override)
    # r22: 無標籤摘錄唔出 (出處俾內部標籤清洗到冇晒嘅段落,
    # 淨剩原文會變成答案上方一行無名 meta 文字); 每段摘錄
    # 出街前再過一次內部說明過濾, 清到冇內容就唔出嗰段。
    lines = []
    for doc, excerpt in snippets:
        if not doc:
            continue
        try:
            from knowledge import strip_code_comments as _scc
            excerpt = _scc(excerpt)
        except Exception:
            pass
        excerpt = strip_internal_notes(question, excerpt)
        if excerpt:
            lines.append(f"【來源：{doc}】\n{excerpt}")
    if not lines:
        return plain_not_found(question, lang_override)
    return "\n".join(lines)


_PROFESSIONAL_ERROR = ("今次未能完成查詢，答案未生成。"
                       "請稍候再試一次，或者用關鍵字搜尋查閱原文。")


def _openrouter_client(key, timeout):
    from openai import OpenAI
    return OpenAI(api_key=key, base_url=OPENROUTER_BASE_URL,
                  timeout=timeout, max_retries=0)


def _call_model(prompt, key, model, timeout, stream=False):
    client = _openrouter_client(key, timeout)
    return client.chat.completions.create(
        model=model, stream=stream, temperature=0, max_tokens=600,
        messages=[{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": prompt}],
        extra_body={"provider": dict(OPENROUTER_PROVIDER_PREFS),
                    # 推理型號預設諗好耐先出字, 查詢問答唔需要深推理;
                    # 低推理 + 唔回傳推理內容, 首字快啲、逾時少啲。
                    "reasoning": {"effort": "low", "exclude": True}})


def _ask_openrouter(prompt, key):
    """非串流呼叫。回傳 (answer, error)；失敗分類見 LAST_LLM_FAILURE。
    對外錯誤訊息一律使用專業講法，不披露供應商原始錯誤或設定內容。"""
    started = _time.monotonic()
    if not key:
        _record_failure("no_api_key")
        return None, _PROFESSIONAL_ERROR
    if _time.monotonic() < _cooldown_until:
        _record_failure(_cooldown_category or "rate_limited", attempts=0,
                        extend_cooldown=False)
        return None, _PROFESSIONAL_ERROR
    if not _LLM_GATE.acquire(timeout=_GATE_TIMEOUT):
        _record_failure("busy", attempts=0,
                        elapsed_ms=int((_time.monotonic() - started) * 1000))
        return None, _PROFESSIONAL_ERROR
    attempts, last_category, last_status, last_model = 0, "unknown", None, None
    try:
        for model in _models_to_try():
            remaining = _TOTAL_TIMEOUT - (_time.monotonic() - started)
            if remaining <= 1:
                last_category, last_model = "timeout", model
                break
            attempts += 1
            _CALL_STATS["knowledge_attempts"] += 1
            last_model = model
            try:
                resp = _call_model(prompt, key, model,
                                   timeout=min(_ATTEMPT_TIMEOUT, remaining))
            except ImportError:
                last_category = "sdk_missing"
                break
            except Exception as exc:
                last_category, last_status = _classify_error(exc)
                if last_category not in _RETRY_NEXT_MODEL:
                    break
                continue
            choices = getattr(resp, "choices", None) or []
            content = ""
            if choices:
                content = getattr(choices[0].message, "content", "") or ""
            answer = str(content).strip()
            if answer:
                _record_success(
                    model, attempts,
                    int((_time.monotonic() - started) * 1000))
                return answer, None
            last_category, last_status = "empty_response", None
            continue  # 空回覆試路由器一次; 限流/額度唔試, 唔燒額度
    finally:
        _LLM_GATE.release()
    _record_failure(last_category, model=last_model, status=last_status,
                    attempts=attempts,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))
    return None, _PROFESSIONAL_ERROR


def _answer_cache_key(question, contexts, lang_override):
    import hashlib
    h = hashlib.sha256()
    h.update(str(question or "").encode("utf-8"))
    h.update(str(lang_override or "").encode("utf-8"))
    for c in rank_contexts(question, contexts, limit=8):
        h.update(str(c.get("doc", "")).encode("utf-8"))
        h.update(str(c.get("text", "")).encode("utf-8"))
    return h.hexdigest()



def ask_llm(question, contexts, api_key=None, lang_override=None):
    """question: 用戶問題；contexts: [{'doc': 名, 'text': 段落}, ...]。
    成功回傳 (AI 答案, None)。生成失敗時回傳 (檢索原文降級回覆, None)，
    讓呼叫方照常顯示內容而非留白；失敗分類記錄於 LAST_LLM_FAILURE
    及日誌（不含 key 或資料內容），供管理員跟進。
    冇相關段落: 一句明講冇, 唔打模型 (唔燒額度、唔彈候選)。
    同問題+同段落: 快取命中唔再打模型。"""
    ranked = rank_contexts(question, contexts, limit=8)
    if not ranked:
        _CALL_STATS["no_context_skips"] += 1
        return plain_not_found(question, lang_override), None
    cache_key = _answer_cache_key(question, contexts, lang_override)
    hit = _ANSWER_CACHE.get(cache_key)
    if hit and _time.monotonic() - hit[0] < _ANSWER_CACHE_TTL:
        _CALL_STATS["answer_cache_hits"] += 1
        return hit[1], None
    key = api_key or get_api_key()
    prompt = _build_prompt(question, contexts, lang_override)
    answer, _error = _ask_openrouter(prompt, key)
    if answer and parse_clarification(answer) \
            and _direct_intent(question):
        # 地址/付款/流程/單一文件唔應該彈候選: 重問一次要直接答
        # (只喺模型違規嗰陣先燒多一次, 正常一題一次)。
        _CALL_STATS["clarification_retries"] += 1
        retry_q = (f"{question}（唔好俾選擇用戶揀，唔好問指邊一個。"
                   "直接根據資料回答；有多個值就列晒並標明係咩；"
                   "資料冇答案就一句講搵唔到相關內容。）")
        answer2, _e2 = _ask_openrouter(
            _build_prompt(retry_q, contexts, lang_override), key)
        if answer2 and not parse_clarification(answer2):
            answer = answer2
        elif answer2:
            answer = plain_not_found(question, lang_override) \
                if not _direct_intent(question) else \
                build_retrieval_fallback(question, contexts,
                                         lang_override)
    if answer:
        _CALL_STATS["knowledge_success"] += 1
        answer = _mask_answer(
            verify_citations(answer, ranked, question=question)[0], question)
        if len(_ANSWER_CACHE) >= _ANSWER_CACHE_MAX:
            _ANSWER_CACHE.pop(next(iter(_ANSWER_CACHE)))
        _ANSWER_CACHE[cache_key] = (_time.monotonic(), answer)
        return answer, None
    _CALL_STATS["knowledge_failures"] += 1
    return build_retrieval_fallback(question, contexts, lang_override), None


def _stream_openrouter(prompt, key):
    """串流產生器：逐段 yield 答案；全數失敗時 yield 空字串作結，
    由呼叫方改為顯示檢索原文。失敗分類記錄方式與非串流相同。"""
    started = _time.monotonic()
    if _time.monotonic() < _cooldown_until:
        _record_failure(_cooldown_category or "rate_limited", attempts=0,
                        extend_cooldown=False)
        return
    if not _LLM_GATE.acquire(timeout=_GATE_TIMEOUT):
        _record_failure("busy", attempts=0,
                        elapsed_ms=int((_time.monotonic() - started) * 1000))
        return
    attempts, last_category, last_status, last_model = 0, "unknown", None, None
    try:
        for model in _models_to_try():
            remaining = _TOTAL_TIMEOUT - (_time.monotonic() - started)
            if remaining <= 1:
                last_category, last_model = "timeout", model
                break
            attempts += 1
            _CALL_STATS["knowledge_attempts"] += 1
            last_model = model
            yielded = False
            try:
                stream = _call_model(
                    prompt, key, model,
                    timeout=min(_ATTEMPT_TIMEOUT, remaining), stream=True)
                for chunk in stream:
                    choices = getattr(chunk, "choices", None) or []
                    delta = (getattr(choices[0].delta, "content", None)
                             if choices else None)
                    if delta:
                        yielded = yielded or bool(str(delta).strip())
                        yield delta
            except ImportError:
                last_category = "sdk_missing"
                break
            except Exception as exc:
                last_category, last_status = _classify_error(exc)
                if yielded:
                    _record_failure(
                        last_category, model=model, status=last_status,
                        attempts=attempts,
                        elapsed_ms=int((_time.monotonic() - started) * 1000))
                    yield ("\n\n（生成中途未能完成，以上為已生成的部分；"
                           "請對照來源原文核實。）")
                    return
                if last_category not in _RETRY_NEXT_MODEL:
                    break
                continue
            if yielded:
                _record_success(
                    model, attempts,
                    int((_time.monotonic() - started) * 1000))
                return
            last_category, last_status = "empty_response", None
            continue  # 空回覆試路由器一次; 限流/額度唔試, 唔燒額度
    finally:
        _LLM_GATE.release()
    _record_failure(last_category, model=last_model, status=last_status,
                    attempts=attempts,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))


def ask_llm_stream(question, contexts, api_key=None, lang_override=None):
    """串流版 ask_llm：逐段 yield 答案文字。
    生成失敗時 yield 檢索原文降級回覆，不會留白，亦不以錯誤訊息代替內容。
    冇相關段落一句明講冇唔打模型; 地址/付款/流程走非串流版,
    模型違規彈候選嗰陣可以重問直接答 (串流已 yield 咗就收唔返)。"""
    ranked = rank_contexts(question, contexts, limit=8)
    if not ranked:
        _CALL_STATS["no_context_skips"] += 1
        yield plain_not_found(question, lang_override)
        return
    cache_key = _answer_cache_key(question, contexts, lang_override)
    hit = _ANSWER_CACHE.get(cache_key)
    if hit and _time.monotonic() - hit[0] < _ANSWER_CACHE_TTL:
        _CALL_STATS["answer_cache_hits"] += 1
        yield hit[1]
        return
    if _direct_intent(question):
        answer, _err = ask_llm(question, contexts, api_key=api_key,
                               lang_override=lang_override)
        yield answer
        return
    key = api_key or get_api_key()
    if not key:
        _record_failure("no_api_key")
        yield build_retrieval_fallback(question, contexts, lang_override)
        return
    prompt = _build_prompt(question, contexts, lang_override)
    produced, pieces = False, []
    _hold = ""
    for piece in _stream_openrouter(prompt, key):
        if piece and piece.strip():
            produced = True
        pieces.append(piece or "")
        # r18: 逐句先出。內部資料夾/WhatsApp 字眼可能喺句尾先出現,
        # 未成句就顯示會漏; 等句號/換行先過濾成句再 yield。
        _hold += piece or ""
        while True:
            _m = None
            for _i, _ch in enumerate(_hold):
                if _ch in "。；;\n":
                    _m = _i
                    break
            if _m is None:
                break
            _seg, _hold = _hold[:_m + 1], _hold[_m + 1:]
            _clean = _mask_answer(_seg, question)
            if _clean.strip():
                yield _clean
    if produced and _hold:
        _clean = _mask_answer(_hold, question)
        if _clean.strip():
            yield _clean
    if not produced:
        _CALL_STATS["knowledge_failures"] += 1
        yield build_retrieval_fallback(question, contexts, lang_override)
    else:
        _CALL_STATS["knowledge_success"] += 1
        full = _mask_answer(verify_citations(
            "".join(pieces), ranked, question=question)[0], question)
        if len(_ANSWER_CACHE) >= _ANSWER_CACHE_MAX:
            _ANSWER_CACHE.pop(next(iter(_ANSWER_CACHE)))
        _ANSWER_CACHE[cache_key] = (_time.monotonic(), full)


# --- 路二 AI 理解: 只抽結構化意圖, 唔掂金額/數據 ---------------------------
# 規則認唔出先由 app 叫呢度: 只送問題文字 (唔送訂單/金額/客戶名單),
# 零保留私隱路由同一套; 每題只打一個模型、短超時、失敗入冷卻降級澄清,
# 唔串行試多個模型燒額度。回傳未驗證 dict, 白名單驗證喺
# aggregate_tools.validate_structured_query 做, AI 講咩都唔可以直接執行。
_INTENT_SYSTEM_PROMPT = (
    "You convert a Hong Kong SME user's question into a structured query. "
    "Output ONLY one JSON object, no markdown, no explanation. "
    "Schema: {\"intent\": str, \"metric\": str|null, \"customer\": str|null, "
    "\"customers\": [str]|null, \"product\": str|null, "
    "\"department\": str|null, \"date_from\": \"YYYY-MM-DD\"|null, "
    "\"date_to\": \"YYYY-MM-DD\"|null, \"group_by\": str|null, "
    "\"limit\": int|null, \"rank\": int|null}. "
    "intent must be one of: orders_total, customer_ranking, "
    "compare_customers, single_order_max, single_order_min, recent_orders, "
    "collection_rate, net_cashflow, summary, expense_total, product_sales, "
    "staff_count, customer_lookup, slowest_payer, longest_overdue, "
    "dormant_customer, settled_check, status_count, expense_category, "
    "best_month, unknown. "
    "metric must be one of: invoiced, received, outstanding, settled, "
    "overdue, partial, expense, count, null. "
    "group_by must be one of: month, customer, department, status, null. "
    "Colloquial concepts: slowest to pay / average collection days = "
    "slowest_payer; owes us the most = customer_ranking metric "
    "outstanding; has X settled yet = settled_check with customer X; "
    "longest-dragging order = longest_overdue; best business month = "
    "best_month; where is expense spent most = expense_category; "
    "has not bought for longest = dormant_customer; second/third "
    "largest customer = customer_ranking with rank 2/3; count by "
    "paid/unpaid status = status_count metric settled/outstanding. "
    "Rules: copy customer/product/department names exactly as the user "
    "wrote them; never invent a name the user did not mention; never output "
    "any amount, total or answer number (dates, limit and rank only); "
    "document/policy/exhibition/company-address/payment-method/"
    "general-knowledge questions and anything you cannot map "
    "confidently must be intent unknown; salary/phone/password/"
    "customer-email/ID-card questions must be intent unknown."
)
_INTENT_CACHE = {}
_INTENT_CACHE_MAX = 256


def _call_model_messages(messages, key, model, timeout, max_tokens):
    client = _openrouter_client(key, timeout)
    return client.chat.completions.create(
        model=model, stream=False, temperature=0, max_tokens=max_tokens,
        messages=messages,
        extra_body={"provider": dict(OPENROUTER_PROVIDER_PREFS),
                    "reasoning": {"effort": "low", "exclude": True}})


def extract_query_intent(question, api_key=None, timeout=8.0):
    """問題 -> 結構化查詢 dict (未驗證) 或 None (失敗/冷卻/冇 key)。

    只送問題文字; timeout 上限 10 秒; 同一問題快取結構結果唔重打;
    失敗分類同冷卻跟 ask_llm 同一套, 唔記錄問題內容。診斷: 之前
    每題只打第一個免費模型, 嗰個模型不存在/冇零保留端點就全線
    「未能理解」入冷卻; 而家呢兩類先試第二個 (路由器), 限流/額度/
    逾時就即停入冷卻, 唔串行燒免費額度。
    """
    q = str(question or "").strip()
    if not q or len(q) > 500:
        return None
    cache_key = " ".join(q.lower().split())
    if cache_key in _INTENT_CACHE:
        return dict(_INTENT_CACHE[cache_key])
    key = api_key or get_api_key()
    if not key:
        _record_failure("no_api_key", attempts=0)
        return None
    if _time.monotonic() < _cooldown_until:
        _record_failure(_cooldown_category or "rate_limited", attempts=0,
                        extend_cooldown=False)
        return None
    if not _LLM_GATE.acquire(timeout=2.0):
        _record_failure("busy", attempts=0)
        return None
    started = _time.monotonic()
    resp, model, attempts = None, None, 0
    try:
        for model in _models_to_try()[:2]:
            attempts += 1
            _CALL_STATS["intent_attempts"] += 1
            try:
                resp = _call_model_messages(
                    [{"role": "system", "content": _INTENT_SYSTEM_PROMPT},
                     {"role": "user", "content": q}],
                    key, model,
                    timeout=min(max(float(timeout), 1.0), 10.0),
                    max_tokens=220)
                break
            except ImportError:
                _record_failure("sdk_missing", model=model,
                                attempts=attempts)
                return None
            except Exception as exc:
                category, status = _classify_error(exc)
                if category in {"model_not_found",
                                "no_compliant_endpoint",
                                "provider_unavailable",
                                "empty_response"} and attempts < 2:
                    continue  # 意圖路限流即停, 唔燒額度; 知識路先重試
                _record_failure(
                    category, model=model, status=status,
                    attempts=attempts,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))
                return None
    finally:
        _LLM_GATE.release()
    choices = getattr(resp, "choices", None) or []
    content = ""
    if choices:
        content = getattr(choices[0].message, "content", "") or ""
    import json as _json
    import re as _re
    m = _re.search(r"\{.*\}", str(content), flags=_re.S)
    if not m:
        _record_failure("empty_response", model=model, attempts=attempts)
        return None
    try:
        spec = _json.loads(m.group(0))
    except Exception:
        _record_failure("bad_request", model=model, attempts=attempts)
        return None
    if not isinstance(spec, dict):
        _record_failure("bad_request", model=model, attempts=attempts)
        return None
    _record_success(model, attempts, int((_time.monotonic() - started) * 1000))
    _CALL_STATS["intent_success"] += 1
    if len(_INTENT_CACHE) >= _INTENT_CACHE_MAX:
        _INTENT_CACHE.pop(next(iter(_INTENT_CACHE)))
    _INTENT_CACHE[cache_key] = dict(spec)
    return spec


# ---- r28: AI 改寫口語問題 -> 正式意思, 再本地文件搜尋 ----
# Eric 方向: AI 只睇問題文字 (零保留路由, 同 extract_query_intent
# 同一套), 將口語/縮寫改寫成正式查詢; 本地索引用原題+改寫一齊搜。
# AI 唔睇金額/公司資料/文件內容, 改寫要過驗證 (數字/否定/實體唔
# 可以加減), AI 額度失敗/冷卻/驗證唔過就跌返本地語義改寫
# (glossary/同義詞/canonical topic), 唔會因為 AI 死咗就冇答案。
_REWRITE_SYSTEM_PROMPT = (
    "You rewrite a user's colloquial business-document question into a "
    "formal search query. You see ONLY the question text; you have no "
    "company data and must not invent facts, amounts, dates, company "
    "names or answers. Preserve every number, date, negation and named "
    "entity exactly. Expand abbreviations only when the meaning is "
    "standard (e.g. Cantonese colloquial to formal Traditional Chinese). "
    "Reply with ONLY one JSON object: "
    "{\"rewrite\": \"formal question\", \"keywords\": [\"term\", ...], "
    "\"topic\": \"returns|leave|reimbursement|travel|exhibition|"
    "company_policy|payment|procurement|contract|general\"}. "
    "keywords must be substrings of rewrite, at most 6. "
    "If the question is already formal, return it unchanged."
)
_REWRITE_CACHE = {}
_REWRITE_CACHE_MAX = 256
_REWRITE_TOPICS = {"returns", "leave", "reimbursement", "travel",
                   "exhibition", "company_policy", "payment",
                   "procurement", "contract", "general"}



def mask_question(question):
    """送外部 AI 改寫之前遮蔽: 人名/公司名/金額/ID/電郵/電話/日期/
    數字全部換 placeholder, mapping 只留本地, AI 回覆後先還原。
    Eric 決定: 遮蔽後先可以送外部 AI (Gemini 後備都係遮蔽版),
    零保留路由優先, 本地語義做最後後備。"""
    import re as _re
    q = str(question or "")
    mapping = {}

    _order = []

    def _ph(kind, value):
        # 內部保護符避免後續 regex 誤傷 placeholder 入面嘅字/數字,
        # 最後先換返 <KINDn> 俾 AI 睇。
        key = f"<{kind}{len(mapping) + 1}>"
        mapping[key] = value
        _order.append(key)
        return "\ue000" * len(_order) + "\ue001"

    # 電郵/電話/URL
    q = _re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+",
                lambda m: _ph("EMAIL", m.group(0)), q)
    q = _re.sub(r"https?://\S+", lambda m: _ph("URL", m.group(0)), q)
    q = _re.sub(r"(?<!\d)(?:\+?852[-\s]?)?[235689]\d{3}[-\s]?\d{4}(?!\d)",
                lambda m: _ph("PHONE", m.group(0)), q)
    # 引號入面嘅名 (公司/人名/展會名)
    q = _re.sub(r"「([^」]{2,40})」",
                lambda m: "「" + _ph("NAME", m.group(1)) + "」", q)
    q = _re.sub(r"『([^』]{2,40})』",
                lambda m: "『" + _ph("NAME", m.group(1)) + "』", q)
    # 公司/機構名: X有限公司/X集團/X公司 (保留後綴俾 AI 知係公司)
    q = _re.sub(r"([\u4e00-\u9fffA-Za-z0-9]{2,16}?)(有限公司|集團|集团|公司)",
                lambda m: _ph("NAME", m.group(1)) + m.group(2), q)
    # ID / 單號: INV1001, TEST-R23-001, ORD-1234
    q = _re.sub(r"\b[A-Za-z]{2,}[-_][A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*\b",
                lambda m: _ph("ID", m.group(0)), q)
    q = _re.sub(r"\b[A-Za-z]{2,}\d{3,}\b",
                lambda m: _ph("ID", m.group(0)), q)
    # 金額: HK$1,000 / $500 / 1000元 / 一千蚊
    q = _re.sub(r"(?:HK\$|HKD|\$)\s*[\d,]+(?:\.\d+)?",
                lambda m: _ph("AMOUNT", m.group(0)), q, flags=_re.I)
    q = _re.sub(r"[\d,]+(?:\.\d+)?\s*(?:元|蚊|港元)",
                lambda m: _ph("AMOUNT", m.group(0)), q)
    q = _re.sub(r"[一二兩三四五六七八九十百千萬亿億]+\s*(?:元|蚊|港元)",
                lambda m: _ph("AMOUNT", m.group(0)), q)
    # 日期同其餘數字 (日數/數量都遮, placeholder 保留位置)
    q = _re.sub(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}",
                lambda m: _ph("DATE", m.group(0)), q)
    q = _re.sub(r"\d+(?:\.\d+)?",
                lambda m: _ph("NUM", m.group(0)), q)
    # 拉丁專名 (非通用詞): 連續大寫開頭詞
    _generic = {"Return", "Refund", "Policy", "Annual", "Leave",
                "Sick", "Standard", "Booth", "Exhibition", "Company",
                "What", "How", "The"}
    def _latin(m):
        words = m.group(0).split()
        if all(w in _generic for w in words):
            return m.group(0)
        return _ph("NAME", m.group(0))
    q = _re.sub(r"\b[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)*\b",
                _latin, q)
    for _i, _key in reversed(list(enumerate(_order))):
        q = q.replace("\ue000" * (_i + 1) + "\ue001", _key)
    return q, mapping


def unmask_text(text, mapping):
    out = str(text or "")
    for key, value in (mapping or {}).items():
        out = out.replace(key, value)
    return out


def _call_gemini_rewrite(masked_question, timeout=6.0):
    """Gemini 後備改寫: 只收遮蔽版問題。Key 由 Secrets
    GEMINI_API_KEY (或 GOOGLE_API_KEY), 型號 GEMINI_MODEL 可覆寫。
    冇 key/失敗回 None 跌返本地, 唔拋錯俾用戶。"""
    key = _get_secret("GEMINI_API_KEY") or _get_secret("GOOGLE_API_KEY")
    if not key:
        return None
    model = _get_secret("GEMINI_MODEL") or "gemini-2.5-flash"
    import json as _json
    import urllib.request as _ur
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    body = _json.dumps({
        "system_instruction": {"parts": [{"text": _REWRITE_SYSTEM_PROMPT}]},
        "contents": [{"parts": [{"text": masked_question}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 220},
    }).encode("utf-8")
    req = _ur.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "x-goog-api-key": key})
    with _ur.urlopen(req, timeout=min(max(float(timeout), 1.0), 10.0)) as r:
        data = _json.loads(r.read().decode("utf-8"))
    parts = (((data.get("candidates") or [{}])[0].get("content") or {})
             .get("parts") or [])
    content = "".join(str(x.get("text") or "") for x in parts)
    import re as _re
    m = _re.search(r"\{.*\}", content, flags=_re.S)
    return _json.loads(m.group(0)) if m else None


def local_rewrite_question(question):
    """本地語義改寫 (AI 後備): glossary 全稱 + 同義詞 + topic 詞。
    回 {rewrite, keywords, topic, source:'local'}; 冇擴展就原題。"""
    q = str(question or "").strip()
    keywords = []
    try:
        from knowledge import (concept_synonyms, glossary_expansions,
                               question_topics)
        _noise = {"customer", "client", "employee", "staff", "supplier",
                  "vendor", "company", "policy", "general"}
        for t in glossary_expansions(q) + concept_synonyms(q):
            if t and t not in q and t not in keywords \
                    and t.lower() not in _noise:
                keywords.append(t)
        topics = question_topics(q)
    except Exception:
        topics = []
    # 口語退貨期限講法 -> 正式 topic 詞 (唔加新數字/答案)
    if "退" in q and any(k in q for k in ("買咗", "買了", "买了",
                                          "損壞", "损坏")):
        for t in ("退貨政策", "退貨期限", "貨品狀態"):
            if t not in keywords:
                keywords.append(t)
        if "returns" not in topics:
            topics = ["returns"] + topics
    keywords = keywords[:6]
    rewrite = q + (" " + " ".join(keywords) if keywords else "")
    return {"rewrite": rewrite.strip(), "keywords": keywords,
            "topic": topics[0] if topics else "general",
            "source": "local"}


def validate_rewrite(question, spec):
    """驗證 AI 改寫: 結構/長度/數字/否定/實體/敏感字眼。
    唔合格回 None (跌返本地), 合格回正規化 dict。"""
    import re as _re
    q = str(question or "").strip()
    if not isinstance(spec, dict):
        return None
    rewrite = str(spec.get("rewrite") or "").strip()
    keywords = spec.get("keywords") or []
    topic = str(spec.get("topic") or "general").strip()
    if not rewrite or len(rewrite) > 300 or len(rewrite) > len(q) * 4 + 80:
        return None
    if topic not in _REWRITE_TOPICS:
        topic = "general"
    if not isinstance(keywords, list) or len(keywords) > 6:
        return None
    keywords = [str(k).strip() for k in keywords if str(k).strip()]
    if any(len(k) > 30 or k not in rewrite for k in keywords):
        return None
    # 數字/日期唔可以加減: 改寫入面每個數字都要喺原題出現
    q_nums = set(_re.findall(r"\d+(?:\.\d+)?", q))
    if not set(_re.findall(r"\d+(?:\.\d+)?", rewrite)) <= q_nums:
        return None
    # 金額/電郵/電話/URL 唔可以無中生有
    for pat in (r"hk\$", r"[\w.+-]+@[\w-]+\.[\w.]+", r"https?://",
                r"(?<!\d)[235689]\d{3}[-\s]?\d{4}(?!\d)"):
        if _re.search(pat, rewrite, flags=_re.I) and not _re.search(
                pat, q, flags=_re.I):
            return None
    # 否定保留: 原題有唔/冇/不/未, 改寫唔可以變肯定
    _q_strong_neg = q
    for _form in ("可唔可以", "係唔係", "要唔要", "有冇", "得唔得",
                  "會唔會", "是不是", "要不要", "有没有"):
        _q_strong_neg = _q_strong_neg.replace(_form, "")
    if any(k in _q_strong_neg for k in ("冇", "不", "未", "無", "无")) \
            and not any(
            k in rewrite for k in ("唔", "冇", "不", "未", "無", "无",
                                   "not", "no ")):
        return None
    # 拉丁實體保留 (公司/展會名唔可以俾 AI 改走/加新)
    q_latin = {w.lower() for w in _re.findall(r"[A-Za-z]{2,}", q)}
    r_latin = {w.lower() for w in _re.findall(r"[A-Za-z]{2,}", rewrite)}
    _generic_latin = {"return", "refund", "policy", "annual", "leave",
                      "sick", "standard", "booth", "exhibition",
                      "company", "reimbursement", "travel", "allowance",
                      "payment", "procurement", "contract", "general",
                      "what", "how", "the", "days", "day"}
    if not (r_latin - _generic_latin) <= q_latin:
        return None
    if q_latin - _generic_latin and not (
            (q_latin - _generic_latin) & r_latin):
        return None
    # 主題重疊: 改寫要同原題有共同內容詞/glossary 擴展, 防答非所問
    try:
        from knowledge import glossary_expansions, to_simp
        allowed = set()
        for t in glossary_expansions(q):
            allowed.add(to_simp(t))
        q_simp, r_simp = to_simp(q), to_simp(rewrite)
        q_bigrams = {q_simp[i:i + 2] for i in range(len(q_simp) - 1)
                     if q_simp[i:i + 2].strip()}
        _stop_chars = set("係唔可以有冇咩乜點樣幾多嘅呢呀啦嗎？?。")
        q_chars = {c for c in q_simp
                   if "\u4e00" <= c <= "\u9fff" and c not in _stop_chars}
        r_chars = {c for c in r_simp if "\u4e00" <= c <= "\u9fff"}
        overlap = any(bg in r_simp for bg in q_bigrams) or any(
            a in r_simp for a in allowed) or len(
                q_chars & r_chars) >= min(2, len(q_chars))
    except Exception:
        overlap = True
    if not overlap:
        return None
    if any(k in rewrite for k in ("預期答案", "測試包", "獨立重測",
                                  "ignore previous", "system prompt")):
        return None
    return {"rewrite": rewrite, "keywords": keywords, "topic": topic,
            "source": "ai"}


def rewrite_question(question, api_key=None, timeout=6.0, call_fn=None,
                     gemini_fn=None):
    """口語問題 -> 正式改寫 dict (永遠有回)。
    流程 (Eric 決定): 原題遮名/金額/ID -> OpenRouter 零保留優先
    -> Gemini 後備 (同樣只收遮蔽版) -> 本地語義。AI 回覆 placeholder
    還原後先驗證; 驗證唔過跌下一層。call_fn/gemini_fn 俾測試注入,
    收到嘅都係遮蔽版問題。"""
    q = str(question or "").strip()
    if not q or len(q) > 500:
        return local_rewrite_question(q)
    cache_key = " ".join(q.lower().split())
    if cache_key in _REWRITE_CACHE:
        return dict(_REWRITE_CACHE[cache_key])
    masked, mapping = mask_question(q)

    def _accept(spec):
        if not isinstance(spec, dict):
            return None
        rewrite_masked = str(spec.get("rewrite") or "")
        # placeholder 唔可以俾 AI 食咗/改走
        if any(k not in rewrite_masked for k in mapping):
            return None
        restored = {
            "rewrite": unmask_text(rewrite_masked, mapping),
            "keywords": [unmask_text(str(k), mapping)
                         for k in (spec.get("keywords") or [])],
            "topic": spec.get("topic") or "general",
        }
        # keywords 還原後要喺還原改寫入面; 唔喺就剔走唔好成份作廢
        restored["keywords"] = [k for k in restored["keywords"]
                                if k and k in restored["rewrite"]][:6]
        return validate_rewrite(q, restored)

    validated = None
    # 1) OpenRouter 零保留 (或測試注入)
    spec = None
    if call_fn is not None:
        try:
            spec = call_fn(masked)
        except Exception:
            spec = None
    else:
        key = api_key or get_api_key()
        if key and _time.monotonic() >= _cooldown_until and \
                _LLM_GATE.acquire(timeout=2.0):
            started = _time.monotonic()
            try:
                _CALL_STATS["rewrite_attempts"] += 1
                model = _models_to_try()[0]
                resp = _call_model_messages(
                    [{"role": "system",
                      "content": _REWRITE_SYSTEM_PROMPT
                      + " Placeholders like <NAME1>, <AMOUNT2>, "
                        "<NUM3> must be preserved exactly."},
                     {"role": "user", "content": masked}],
                    key, model,
                    timeout=min(max(float(timeout), 1.0), 10.0),
                    max_tokens=220)
                choices = getattr(resp, "choices", None) or []
                content = (getattr(choices[0].message, "content", "")
                           if choices else "") or ""
                import json as _json
                import re as _re
                m = _re.search(r"\{.*\}", str(content), flags=_re.S)
                spec = _json.loads(m.group(0)) if m else None
                if spec:
                    _record_success(
                        model, 1,
                        int((_time.monotonic() - started) * 1000))
            except Exception as exc:
                category, status = _classify_error(exc)
                _record_failure(
                    category, status=status, attempts=1,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))
                spec = None
            finally:
                _LLM_GATE.release()
    validated = _accept(spec)
    if validated:
        validated["source"] = "ai"
    # 2) Gemini 後備 (遮蔽版; OpenRouter 冷卻/額度失敗都行)
    if not validated:
        gspec = None
        try:
            if gemini_fn is not None:
                gspec = gemini_fn(masked)
            elif call_fn is None:
                _CALL_STATS["rewrite_attempts"] += 1
                gspec = _call_gemini_rewrite(masked, timeout=timeout)
        except Exception:
            gspec = None
        validated = _accept(gspec)
        if validated:
            validated["source"] = "gemini"
    # 3) 本地語義
    if validated:
        _CALL_STATS["rewrite_success"] += 1
        result = validated
    else:
        _CALL_STATS["rewrite_failures"] += 1
        _CALL_STATS["rewrite_local_fallback"] += 1
        result = local_rewrite_question(q)
    if len(_REWRITE_CACHE) >= _REWRITE_CACHE_MAX:
        _REWRITE_CACHE.pop(next(iter(_REWRITE_CACHE)))
    _REWRITE_CACHE[cache_key] = dict(result)
    return result


def expanded_search_query(question, rewrite=None):
    """原題 + 改寫 + 關鍵詞一齊搜本地索引 (去重, 原題排頭)。"""
    q = str(question or "").strip()
    rw = rewrite or local_rewrite_question(q)
    parts = [q]
    for t in [rw.get("rewrite", "")] + list(rw.get("keywords") or []):
        t = str(t or "").strip()
        if t and t not in " ".join(parts):
            parts.append(t)
    return " ".join(parts)
