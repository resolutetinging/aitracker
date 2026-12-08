#!/usr/bin/env python3
"""
AI Tracker 每日自動更新腳本 v3
新聞來源：RSS feeds（主）+ DuckDuckGo（副）
"""

import json, os, sys, smtplib, urllib.request, urllib.error, xml.etree.ElementTree as ET, time, re, copy
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from groq import Groq

FORCE_REGEN   = '--force' in sys.argv
PIGEON_ONLY   = '--pigeon-only' in sys.argv

# 跨分類生成端避重（2026-10-13）：corp 的 prompt 追加 hw 今日已產出條目清單，
# 避免同一事件同日出現在兩個分類。回復：改成 False，或環境變數 CROSS_BUCKET_AVOID=0。
# 關閉時 prompt 與改動前逐字相同。詳見 ../ROLLBACK_20261013.md
CROSS_BUCKET_AVOID = True
if os.environ.get('CROSS_BUCKET_AVOID', '').strip() == '0':
    CROSS_BUCKET_AVOID = False
CROSS_BUCKET_MAX_ITEMS = 15
CROSS_BUCKET_TITLE_CHARS = 80

# 傳聞寫成事實／補寫原文沒有的數字（2026-10-13 方案 A＋B）。三個開關全關時，
# 擷取結果與 prompt 和 tag quality-baseline-20261013b 逐字相同。詳見 ../ROLLBACK_20261013.md
# A1 擷取端：全文抓取時過濾樣板段落（同頁重複段、高連結密度、非句子、訂閱/cookie/活動廣告），
#    不足再補 <article> 內段落與 og:description。回復：False 或環境變數 CLEAN_BOILERPLATE=0。
CLEAN_BOILERPLATE = True
if os.environ.get('CLEAN_BOILERPLATE', '').strip() == '0':
    CLEAN_BOILERPLATE = False
# A2 生成端：prompt 加「數字/日期/規格只能寫原文有的；預告/傳聞須用預計/據報導語氣」，
#    並放寬「每句必含數字」與 body 最低字數。回復：False 或環境變數 STRICT_SOURCE_PROMPT=0。
STRICT_SOURCE_PROMPT = True
if os.environ.get('STRICT_SOURCE_PROMPT', '').strip() == '0':
    STRICT_SOURCE_PROMPT = False
# C 補深：LLM 選中、但只用 RSS 短摘要寫成的卡片，補抓原文全文後只重寫那張卡片；
#    補抓或重寫失敗則標 thin_source=true（前端與 Email 顯示「僅摘要」）。
#    回復：False 或環境變數 DEEPEN_THIN_CARDS=0（關閉時行為與改動前相同）。詳見 ../ROLLBACK_20261102.md
DEEPEN_THIN_CARDS = True
# 11-24：補深時原來源抓不到全文（403、付費牆、影片頁、內文不符），改找「同一事件」抓得到全文的其他來源。
DEEPEN_ALT_SOURCE = True
DEEPEN_ALT_MAX_CANDS = 3        # 每張卡最多試幾個替代來源
DEEPEN_ALT_GN_QUERIES = 3       # 全批 Google News 搜尋查詢上限
# 11-25：替代來源只接受可信新聞網域（白名單，子網域也算，例：asia.nikkei.com、biz.chosun.com）。
#    由來：11-25 首跑挑到 kucoin.com（加密貨幣站轉載、日期錯誤）、explainx.ai（課程站 AI 改寫聚合）。
#    基礎＝RSS_FEEDS 網域＋HW/APP_SOURCE_PRIORITY 高優先來源，再加通訊社、財經／科技媒體、韓媒英文版。
#    不在名單內一律跳過，記進 run_stats.deepen.alt_rejected_domain。
DEEPEN_ALT_ALLOWED_DOMAINS = frozenset((
    # RSS_FEEDS 與來源優先表
    'semiengineering.com', 'eetimes.com', 'digitimes.com', 'theregister.com', 'cnbc.com',
    'datacenterdynamics.com', 'techcrunch.com', 'arstechnica.com', 'theverge.com', 'venturebeat.com',
    'spectrum.ieee.org', 'technologyreview.com', 'datacenterknowledge.com', 'tomshardware.com',
    # 通訊社
    'reuters.com', 'apnews.com', 'bloomberg.com', 'afp.com', 'kyodonews.net', 'focustaiwan.tw', 'yna.co.kr',
    # 財經媒體
    'wsj.com', 'ft.com', 'nikkei.com', 'barrons.com', 'marketwatch.com', 'economist.com', 'fortune.com',
    'forbes.com', 'businessinsider.com', 'axios.com', 'theinformation.com', 'nytimes.com',
    'washingtonpost.com', 'aljazeera.com', 'bbc.com', 'bbc.co.uk', 'theguardian.com', 'scmp.com', 'asia.nikkei.com',
    # 科技／半導體媒體
    'wired.com', 'zdnet.com', 'engadget.com', 'anandtech.com', 'servethehome.com', 'nextplatform.com',
    'hpcwire.com', 'trendforce.com', 'eenewseurope.com', 'electronicsweekly.com', 'semianalysis.com',
    'siliconangle.com', 'fiercebiotech.com', 'fiercehealthcare.com',
    'statnews.com', 'computerworld.com', 'networkworld.com', 'infoworld.com', 'crn.com', 'ithome.com.tw',
    # 韓媒英文版與台灣財經媒體
    'chosun.com', 'koreaherald.com', 'koreajoongangdaily.joins.com', 'joongang.co.kr', 'businesskorea.co.kr',
    'thelec.net', 'koreatimes.co.kr', 'kedglobal.com', 'taipeitimes.com', 'money.udn.com', 'udn.com',
    'cna.com.tw', 'ctee.com.tw', 'technews.tw',
    # 11-30 第三輪審查補：The Globe and Mail、鉅亨網（zacks.com／tradingview.com 維持排除）
    'theglobeandmail.com', 'cnyes.com',
    # 11-30 試跑補：馬來西亞國家通訊社 Bernama（含財經站）、The Edge Malaysia
    'bernama.com', 'bernamabiz.com', 'theedgemalaysia.com',
))
if os.environ.get('DEEPEN_THIN_CARDS', '').strip() == '0':
    DEEPEN_THIN_CARDS = False

def _env_int(name, default):
    """讀整數環境變數；沒設或格式錯回 default。"""
    try:
        v = os.environ.get(name, '').strip()
        return int(v) if v else default
    except Exception:
        return default

# 11-30 A 補深擴大：薄卡全部進補深（上限 DEEPEN_MAX_CARDS 張，core 優先）；每卡替代來源候選
#    DEEPEN_ALT_MAX_CANDS_EXPANDED 個；搜尋改為每卡 Google News 最多 DEEPEN_ALT_GN_PER_CARD 組
#    （原文標題、專有名詞組）＋ ddgs 新聞搜尋（專有名詞組）。仍沿用白名單與同事件比對。
#    由來：11-30 七張卡四張只有 RSS 一兩句描述。回復：環境變數 DEEPEN_MAX_CARDS=0
#    （回到舊行為：最多 3 張、每卡 3 個候選、全批 GN 3 組、不用 ddgs）。
DEEPEN_MAX_CARDS = _env_int('DEEPEN_MAX_CARDS', 8)
DEEPEN_ALT_MAX_CANDS_EXPANDED = 6
DEEPEN_ALT_GN_PER_CARD = 2
DEEPEN_ALT_DDGS_RESULTS = 10
# 11-30 B 來源權威性查證：卡片來源網域不在可信白名單（也不在 RSS_FEEDS 網域）時，即使有全文
#    也找可信替代來源，找到就換來源並以其全文重寫；找不到則 rating 上限 opp。
#    由來：11-30 卡片來源為加密貨幣券商部落格 PrimeXBT 且細節寫錯。回復：環境變數 SOURCE_AUTHORITY_GATE=0。
SOURCE_AUTHORITY_GATE = _env_int('SOURCE_AUTHORITY_GATE', 1) != 0
SOURCE_AUTHORITY_MAX_CARDS = 3   # 權威性替代來源搜尋名額（與薄卡補深名額分開，不互相擠佔）
SOURCE_ALT_DATE_WINDOW = 2       # 替代來源發布日須在原素材發布日 ±2 天內
# 11-30 官方一級來源（公司新聞室、官方部落格、新聞稿發布平台、政府網站）：視為可信來源，也可當替代來源；
#    另外網域以 .gov 結尾者一律視為官方來源。
OFFICIAL_SOURCE_DOMAINS = frozenset((
    'nvidianews.nvidia.com', 'blogs.nvidia.com', 'nvidia.com', 'tsmc.com', 'pr.tsmc.com',
    'news.microsoft.com', 'blogs.microsoft.com', 'openai.com', 'anthropic.com', 'blog.google',
    'googleblog.com', 'abc.xyz', 'aboutamazon.com', 'aws.amazon.com', 'about.fb.com', 'amd.com',
    'intel.com', 'micron.com', 'news.samsung.com', 'skhynix.com', 'apple.com', 'kioxia.com',
    'broadcom.com', 'arm.com', 'qualcomm.com', 'oracle.com', 'businesswire.com', 'prnewswire.com',
    'globenewswire.com', 'sec.gov',
))
# 11-30 C 背景補充：core 卡（及有全文的 opp 卡）搜尋同主題近 CONTEXT_LOOKBACK_DAYS 天的相關動態，
#    最多 CONTEXT_MAX_SENTENCES 句寫入卡片 context 欄位。LLM 只回 {text, quote, material_id}，
#    程式檢查 quote 為素材原文連續子字串、數字／專有名詞出自素材、不與 body 重複、不是同一事件、
#    必須中文、不得有推論預測語氣；不符的句子丟掉，全丟光就不加 context。
#    11-30 兩次真 Groq 試跑皆 0 句、語意查核未實際執行過 → 預設關閉，修好素材搜尋並真跑驗過再開（CONTEXT_ENRICH=1）。
CONTEXT_ENRICH = _env_int('CONTEXT_ENRICH', 0) != 0
CONTEXT_MAX_CARDS = 4            # 每次執行最多幾張卡做背景補充（每張 1 次 Groq 呼叫）
CONTEXT_MAX_SENTENCES = 2
CONTEXT_LOOKBACK_DAYS = 30       # 搜尋結果只收近 30 天
CONTEXT_HISTORY_DAYS = 7         # history.json 只看近 7 天其他日期的卡片（save_history 只留 7 天）
CONTEXT_HISTORY_MAX = 3          # 每卡最多帶幾張歷史卡（重抓其原文全文）當素材
CONTEXT_WEB_MAX = 2              # 每卡最多帶幾篇搜尋到的全文當素材
CONTEXT_WEB_FETCH_TRIES = 4      # 每卡最多試抓幾篇搜尋結果
CONTEXT_WEB_CHARS = 1500         # 每篇搜尋素材送進 prompt 的字數上限
CONTEXT_MAX_TOKENS = 1500        # 回應只有 2 句 JSON，reasoning low 仍留餘裕
CONTEXT_TOKEN_BUDGET = 6800      # 單次請求 prompt＋max_tokens 估算上限（免費檔 TPM 8K）
# 11-24 實體閘門 entity_gate（純程式，不靠 prompt）：body／impact／insight／chain 提到的公司、組織、地點
#    必須出現在該卡素材原文（中文名以別名表對到英文原文，例：台積電↔TSMC）。找不到 → 刪該句／該 chain 節點
#    （chain 剩不到 2 個節點整條清空；body 刪光則移除該卡，比照 numeric_gate）。
#    ENTITY_SCOPE_GATE：範圍擴大檢查——卡片某子句把「數字」和「地點／非標題主角的公司」寫在一起時，
#    該地點／公司必須出現在原文含同一數字那句的前後 ENTITY_SCOPE_WINDOW 句內，否則刪該句。
#    回復：False 或環境變數 ENTITY_GATE=0（整個關掉）／ENTITY_SCOPE_GATE=0（只關範圍檢查）。
ENTITY_GATE = True
ENTITY_SCOPE_GATE = True
ENTITY_SCOPE_WINDOW = 2
if os.environ.get('ENTITY_GATE', '').strip() == '0':
    ENTITY_GATE = False
if os.environ.get('ENTITY_SCOPE_GATE', '').strip() == '0':
    ENTITY_SCOPE_GATE = False
# 11-25 未來日期閘門 future_date_gate：句子含明確日期（X月Y日／英文月份＋日）且晚於執行日（台北時間），
#    又沒有未來語氣（將、預計、預定…）→ 刪句；body 刪光則移除該卡（比照 numeric_gate）。
#    由來：11-25 三星卡「三星於11月29日的第三季財報電話會議表示…」（執行日 11-25，來源本身寫錯）被當已發生事實。
#    回復：False 或環境變數 FUTURE_DATE_GATE=0。
FUTURE_DATE_GATE = True
if os.environ.get('FUTURE_DATE_GATE', '').strip() == '0':
    FUTURE_DATE_GATE = False
# 11-29 比較基準閘門 COMPARE_GATE（數字閘門內）：body 句子寫「較上季／季增」或「年增／較去年」，
#    原文須有對應的比較基準（QoQ、sequential、previous quarter／YoY、year ago…），否則刪該句。
#    由來：11-26 Okta 卡原文只有單季數字，卡片自加「較上季」。回復：False 或環境變數 COMPARE_GATE=0。
COMPARE_GATE = True
if os.environ.get('COMPARE_GATE', '').strip() == '0':
    COMPARE_GATE = False
# 11-29 標題複述閘門 TITLE_ECHO_GATE（流程最後）：卡片 body 只是把標題重講一次、且沒有 impact／insight
#    → 移除該卡（分類空了補佔位卡）。只有標題素材的卡（清理後 body＝標題直譯句）一律落入此條。
#    由來：11-29 印尼卡「印尼回應美國 AI 晶片出口管制的三項措施。」使用者回報看不出要表達什麼。
#    回復：False 或環境變數 TITLE_ECHO_GATE=0。
TITLE_ECHO_GATE = True
if os.environ.get('TITLE_ECHO_GATE', '').strip() == '0':
    TITLE_ECHO_GATE = False
# 12-07 補寫分析 ANALYSIS_FILL（流程最後、背景補充之前）：每張上線的 core／opp 卡「供應鏈影響分析 impact」
#    與「注意方向 insight」是硬需求。被 11-16 起的防造假清空規則（headline_only／desc_only／LLM 查核／模板清除）
#    清掉欄位的卡，整批請 LLM 只根據卡片自己的 title＋body 補寫；程式閘門不合格、漏答、Groq 失敗 → 該卡移除。
#    回復（不補也不移除，回到現況）：False 或環境變數 ANALYSIS_FILL=0。
ANALYSIS_FILL = True
if os.environ.get('ANALYSIS_FILL', '').strip() == '0':
    ANALYSIS_FILL = False
# 12-07 D＋A＋B（使用者 12-07：品質變差，查證時要花很多時間想在寫什麼；診斷：生成後 34 關中至少 8 關就地刪句改寫，
#    沒有一關保證整卡讀得通；另有「句句有出處卻主旨抓錯、方向誇大」類閘門攔不到）。三個開關預設開，設 0 回到舊行為：
#    GIST_FIRST：主生成／補深每卡先回結構欄位 gist（主旨、受影響對象、方向、程度、因果，各附原文引用句），
#       程式檢查標題強詞不超過程度（程度引用句驗證通過才算）、impact／chain 方向與 gist 一致；引用未驗證只記錄。
#    GATE_REWRITE：會就地刪句／改寫的閘門改成只記違規；title／body 或 gist 方向／程度違規的卡整卡重寫一次（D 格式），
#       重寫後補齊再驗（程式閘門、幻覺降評、validate_impact、去重、LLM 查核）；重寫沒成功或仍違規 → 還原原卡走
#       舊就地模式（最差＝main）。只有分析欄違規 → 清空該欄交補寫分析，補寫也不合格才用主題模板。
#    MATERIAL_TIER_FORMAT：desc_only 卡 body 最多 2 句（同 main）＋補寫分析（失敗才用主題模板）；headline_only 不做卡，
#       改放當日 other_headlines（標題＋連結，網址納入隔天不重複比對）。
GIST_FIRST = _env_int('GIST_FIRST', 1) != 0
GATE_REWRITE = _env_int('GATE_REWRITE', 1) != 0
GATE_REWRITE_LLM_RECHECK = _env_int('GATE_REWRITE_LLM_RECHECK', 1) != 0
MATERIAL_TIER_FORMAT = _env_int('MATERIAL_TIER_FORMAT', 1) != 0
# 12-08 素材完整度（12-08 真 Groq 試跑：Meta 卡 body／impact 照抄 RSS 描述被截在半個字的「Google Clo」；
#    Digitimes 付費文章只抓到一句預告卻被當全文，沒標 desc_only）。兩個開關預設開，設 0 回到舊行為：
#    TRUNC_TAIL_TRIM：RSS／DDG 描述被程式截斷（[:200]／[:150]）、全文被 max_chars 截斷、或以 …／[...]／... 結尾時，
#       切掉殘缺尾段（退回最後一個句末；沒有就退回最後一個子句或完整字詞），被切斷的半個字記為殘詞；
#       gist_gate 另加判定：卡片任何欄位含該來源的殘詞 → 記違規 trunc_stub，走 A 整卡重寫（不就地刪句）。
#    PAYWALL_TEASER_GATE：抓回的「全文」其實是付費牆／og 描述預告句 → 不算全文（fetch_article_text 回 None，
#       原因 paywall_teaser），主素材改用預告句當描述（比 RSS 描述長才換），卡片因此標 desc_only。
#       判準見 _is_paywall_teaser；門檻依 11-30～12-08 五次 dryrun 全文長度分布：真全文都到截斷上限
#       （1100 字），1000 字以下的 13 則全是預告句（Digitimes 226–267、Chosun 150、ET 189–195）。
TRUNC_TAIL_TRIM = _env_int('TRUNC_TAIL_TRIM', 1) != 0
PAYWALL_TEASER_GATE = _env_int('PAYWALL_TEASER_GATE', 1) != 0
# 主生成每卡多回 gist 約 150–200 tokens，依該次素材可成卡數（最多 4 張）估算，計入預期 completion（make_prompt 會相應縮減新聞字數）
GIST_TOKENS_PER_CARD = _env_int('GIST_TOKENS_PER_CARD', 200)
# B 生成後比對：卡片數字/日期/型號是否出現在所掛 source 的素材原文。
#    off＝不跑；log＝只寫 run_stats.fact_audit，不改卡片與評級；
#    enforce＝刪除含疑似補寫的句子，刪完不達標 core→opp，全部句子都疑似則 rating 改 noise（預設）。環境變數 FACT_CHECK_MODE 覆寫。
#    11-02 依 fact_audit_review_20261102.md 啟用 enforce（已修單位夾字、區間共用單位兩項誤報，
#    標題檢查只記錄不刪改）。回復：此處改 'log'，或環境變數 FACT_CHECK_MODE=log；
#    基準 tag factcheck-baseline-20261102。enforce 只對 coverage=full 的卡刪句／降評，
#    low_coverage（僅摘要素材）維持只記錄，計入 low_coverage.skipped_enforce。
FACT_CHECK_MODE = 'enforce'
if os.environ.get('FACT_CHECK_MODE', '').strip().lower() in ('off', 'log', 'enforce'):
    FACT_CHECK_MODE = os.environ['FACT_CHECK_MODE'].strip().lower()

# ── 內容正確性（11-16）：稽核 11-09～11-15 共 36 則有 12 則與原文不符，成因分兩類：
# (a) 輸入假內文（Google News 轉址頁介紹句、付費牆廣告字被當成全文）；(b) 有原文仍寫錯
# （時間範圍、指標種類、限定語、發言歸屬、人名翻譯、數字矛盾）。對應四層防線：
# 1. Google News 解碼（只對即將抓全文的候選）＋內文與標題相關性檢查
# 2. 抓不到全文的候選在素材行標 [HEADLINE_ONLY]；該類卡片最高 opp、寫入 headline_only=true
# 3. 程式數字閘門 numeric_gate（title/body 數字一致、須出自原文）
# 4. LLM 查核關卡 llm_fact_check（ok／fix／drop，以編號對應），fix 後再跑一次數字閘門
# DRY_RUN（11-16）：環境變數 DRY_RUN=1。照常抓新聞、解碼、呼叫 Groq、跑所有閘門與查核，
# 但不寄信、不推 Notion、不寫 data/ 任何檔（history/run_stats/notes_backup）；
# 改把 data 物件、RUN_STATS、每則條目的原文素材寫到 dryrun/result_YYYYMMDD_HHMM.json。
DRY_RUN = os.environ.get('DRY_RUN', '').strip() == '1'
DRY_RUN_DIR = os.environ.get('DRY_RUN_DIR', '').strip() or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'dryrun')
GNEWS_DECODE = True
if os.environ.get('GNEWS_DECODE', '').strip() == '0':
    GNEWS_DECODE = False
GNEWS_DECODE_MAX = 15        # 單次執行解碼上限（Google 對 batchexecute 連打約 40 次就回 429）
GNEWS_DECODE_GAP = 5         # 每則解碼之間至少間隔秒數
GNEWS_TIMEOUT = 15
# 429 退避（11-19）：11-19 第 1 則就 429、舊行為立刻停掉其餘 11 則 → 12 則全成只有標題／描述。
# 改成同一則等待後重試：有 Retry-After（秒數或 HTTP 日期）就照它，否則依序等 GNEWS_429_WAITS 秒；
# 同一則最多再試 len(GNEWS_429_WAITS) 次，仍 429（連續 429）才停止本次所有後續解碼。
# 整次執行退避總等待 ≤ GNEWS_429_TOTAL_WAIT_MAX 秒（下一次需要的等待超過剩餘額度就直接停），避免拖長 Actions。
# 重試也計入 attempted（GNEWS_DECODE_MAX／GNEWS_DECODE_GAP 不變，對 Google 的總請求量不增加）。
GNEWS_429_WAITS = (45, 60)
GNEWS_429_TOTAL_WAIT_MAX = 150
GNEWS_429_RETRY_AFTER_MIN = 10
# 內文有效性：標題關鍵詞（英文去停用詞、長度≥4；中文取 bigram）至少命中幾個才算真內文
TEXT_TITLE_MIN_HITS = 2
# 摘要候選的 RSS 描述扣掉標題後，至少要有幾個新詞才算有內容（Google News 描述＝標題＋媒體名）
HEADLINE_DESC_MIN_NEW_WORDS = 5
HEADLINE_ONLY_TAG = '[HEADLINE_ONLY]'
# LLM 查核關卡：環境變數 LLM_FACT_CHECK=0 關閉；查核失敗一律保留原卡，不影響當日輸出
LLM_FACT_CHECK = True
if os.environ.get('LLM_FACT_CHECK', '').strip() == '0':
    LLM_FACT_CHECK = False
# Groq 免費檔 gpt-oss-120b/20b：TPM 8K（11-16 查官方 rate-limits 頁），prompt＋max_tokens 預留須 ≤ 約 7K
FACT_CHECK_TOKEN_BUDGET = 7000
FACT_CHECK_MAX_TOKENS = 4000      # 與 call_groq 分類主呼叫相同，留足 reasoning 餘裕
FACT_CHECK_MATERIAL_CHARS = 1500  # 每則送查核的原文素材上限字數
FACT_CHECK_REASONING = 'low'      # 與其餘生成後呼叫一致，降低推理吃光 max_tokens 的機率
# 人名中文對照表：表外人名一律保留原文英文拼寫（prompt 明令不得自行翻譯）
PERSON_NAME_ZH = {
    'Jensen Huang': '黃仁勳',
    'Lisa Su': '蘇姿丰',
    'Donald Trump': '川普',
    'Morris Chang': '張忠謀',
    'C.C. Wei': '魏哲家',
    'Elon Musk': '馬斯克',
    'Xi Jinping': '習近平',
    'Joe Biden': '拜登',
    'Masayoshi Son': '孫正義',
    'Lip-Bu Tan': '陳立武',
}

TW = timezone(timedelta(hours=8))
NOW = datetime.now(TW)
DATE_STR = NOW.strftime('%Y-%m-%d')
IS_SUNDAY = NOW.weekday() == 6

KNOWN_TERMS = ["HBM","CoWoS","CSP","OSAT","VLA 模型",
               "Reticle Limit","CapEx","Agentic AI","Physical AI","TSV"]

# ══════════════════════════════════════════════════════════════════
#  漏斗可觀測性：各管線邊界計數收集，跑完寫入 data/run_stats.json
#  （鐵律：統計收集本身絕不可讓主管線崩潰——所有寫入點需 try/except，
#   失敗只印警告，資料照樣往下生成）
# ══════════════════════════════════════════════════════════════════
RUN_STATS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'run_stats.json')

RUN_STATS = {
    'feeds': {},
    'digest_filtered': 0,
    'after_dedup': 0,
    'buckets': {},
    'news_char_budget': {},
    # 11-09：各分類實際送進 LLM 的素材組成（候選數、全文篇數、送出字數、被截掉的候選數），
    # 見 _fit_news_context；用來分辨「來源少」還是「素材被預算截掉」
    'news_context': {},
    'enriched': 0,
    # llm_items＝LLM 原始回傳條數（call_groq 解析後立即記，任何閘門之前；含 LLM 自己給的佔位卡）
    'llm_items': {},
    # 11-09：各分類主呼叫的 Groq usage（prompt/completion tokens），供日後 TPM 試算用實測值
    'llm_usage': {},
    # 11-09：生成後各閘門每刪一張／改一次評級／清掉來源網址就記一筆，見 _run_gate
    'gate_removed': [],
    'llm_failed': {},
    'final': {},
    'placeholders': 0,
}

def save_run_stats(stats):
    """把本次執行的漏斗計數寫入 data/run_stats.json：新到舊排列、同日覆寫、
    最近 14 筆上限。呼叫端必須自行包 try/except（本函式的檔案寫入可能失敗，
    但絕不可因此中斷主管線）。"""
    if DRY_RUN:
        print("  → DRY_RUN：不寫 data/run_stats.json")
        return
    entry = dict(stats)
    entry['date'] = DATE_STR
    entry['generated_at'] = datetime.now(TW).isoformat()
    try:
        with open(RUN_STATS_PATH, 'r', encoding='utf-8') as f:
            existing = json.load(f)
        runs = existing.get('runs', [])
    except Exception:
        runs = []
    runs = [r for r in runs if r.get('date') != entry['date']]
    runs.insert(0, entry)
    runs = runs[:14]
    with open(RUN_STATS_PATH, 'w', encoding='utf-8') as f:
        json.dump({'runs': runs}, f, ensure_ascii=False, indent=2)

# ══════════════════════════════════════════════════════════════════
#  1. RSS FEEDS（主要新聞來源，穩定免費）
# ══════════════════════════════════════════════════════════════════
RSS_FEEDS = [
    # ── 硬體供應鏈 & 半導體（供應鏈投資訊號優先）───────────────────────
    ("Semiconductor", "https://semiengineering.com/feed/"),
    ("Semiconductor", "https://www.eetimes.com/feed/"),
    ("Semiconductor", "https://www.digitimes.com/rss/daily.xml"),  # 台灣供應鏈第一手（11-24：舊 /rss/ 對腳本 403，daily.xml 實測 200、72h 約 25 篇）
    ("Semiconductor", "https://www.theregister.com/headlines.atom"),
    ("Semiconductor", "https://www.cnbc.com/id/19854910/device/rss/rss.html"),  # Micron/NVIDIA 財報
    # ── 產業採用 / 巨頭投資 ──────────────────────────────────────────
    ("CSP/CapEx",    "https://www.datacenterdynamics.com/en/rss/"),
    ("CSP/CapEx",    "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("CSP/CapEx",    "https://www.cnbc.com/id/19854910/device/rss/rss.html"),
    # ── AI 應用落地（跨行業）──────────────────────────────────────────
    ("App/AI",       "https://feeds.arstechnica.com/arstechnica/technology-lab"),
    ("App/AI",       "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("App/AI",       "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("App/AI",       "https://venturebeat.com/category/ai/feed/"),  # 企業 AI 採用與垂直行業落地
    # ── Google News RSS 主題查詢（覆蓋面大，補齊 app 類長期擠不進的缺口）───
    ("gnews-chip", "https://news.google.com/rss/search?q=AI+chip+OR+semiconductor+when:1d&hl=en-US&gl=US&ceid=US:en"),
    ("gnews-dc",   "https://news.google.com/rss/search?q=%22data+center%22+AI+when:1d&hl=en-US&gl=US&ceid=US:en"),
    ("gnews-app",  "https://news.google.com/rss/search?q=AI+adoption+enterprise+OR+healthcare+OR+fintech+when:1d&hl=en-US&gl=US&ceid=US:en"),
    # ── 垂直媒體補強（實測有效者）───────────────────────────────────
    ("Semiconductor", "https://spectrum.ieee.org/feeds/topic/artificial-intelligence.rss"),  # IEEE Spectrum AI
    ("App/AI",        "https://www.technologyreview.com/feed/"),        # MIT Technology Review
    ("CSP/CapEx",      "https://www.datacenterknowledge.com/rss.xml"),   # Data Center Knowledge
    ("Semiconductor", "https://www.tomshardware.com/feeds/all"),        # Tom's Hardware（301→200，urllib 預設會跟隨轉址）
    # 註：HPCwire（https://www.hpcwire.com/feed/）實測回傳 403 Cloudflare 人機驗證頁，非有效 RSS，捨棄不加入
]

# 硬體供應鏈關鍵字（hw 分類必須命中其中之一）
HW_KEYWORDS = [
    "hbm","cowos","tsmc","nvidia","amd","intel","sk hynix","micron","samsung foundry",
    "semiconductor","packaging","wafer","gpu","chip","osat","asic","foundry",
    "advanced packaging","chiplet","tsv","emib","soi","reticle","capacity","fab",
    "export control","export ban","restriction","sanction","supply chain","earnings","revenue",
    "computex","ces","gtc"  # 重大展會：展覽期間新聞直通 hw section
]

# CSP / 巨頭關鍵字
CORP_KEYWORDS = [
    "microsoft","google","meta","amazon","apple","capex","data center","cloud",
    "investment","revenue","earnings","openai","anthropic","infrastructure"
]

# 通用 AI 關鍵字（寬篩選，用於 fetch_rss 初步過濾）
AI_KEYWORDS = [
    "nvidia","hbm","cowos","tsmc","ai chip","gpu","semiconductor","memory",
    "microsoft","google","meta","amazon","capex","data center","cloud",
    "agentic","robot","humanoid","physical ai","inference","llm","foundation model",
    "artificial intelligence","machine learning","openai","anthropic","groq",
    "packaging","wafer","foundry","chiplet","osat",
    "export control","export ban","restriction","sanction","supply chain","earnings","revenue",
    "computex","ces","gtc",  # 展會關鍵字
    # 應用行業關鍵字：企業採用與垂直行業落地
    "healthcare","hospital","clinical","drug discovery","pharma","diagnosis","medical ai",
    "autonomous","self-driving","robotaxi","adas","automotive ai",
    "fintech","fraud","trading","financial services","insurance ai",
    "manufacturing","industrial","factory","automation","enterprise",
    "deployment","commercial launch","production","real-world"
]

# 高信號關鍵字：公司/產品名或財務詞，出現代表有實質新聞素材
HIGH_SIGNAL_PAT = re.compile(
    r'nvidia|tsmc|hbm|cowos|micron|sk hynix|samsung foundry|amd|\bintel\b|\barm\b|'
    r'earnings|revenue|\$\d+\s*[bm]\b|capex|data.?center investment|'
    r'openai|anthropic|gemini|gpt-\d|claude|llama|mistral|'
    r'robot|humanoid|autonomous vehicle|physical ai|agentic|'
    r'export (?:ban|control|restriction)|supply chain disruption|'
    r'chip ban|wafer capacity|foundry capacity|'
    # 應用領域關鍵字：企業導入/垂直行業落地，避免應用類新聞永遠低信號
    r'healthcare|clinical|hospital|diagnos|medical ai|drug discovery|pharma|醫療|臨床|'
    r'fintech|fraud detection|financial services|insurance ai|金融科技|詐欺偵測|'
    r'manufacturing|industrial automation|factory automation|製造|工廠自動化|'
    r'enterprise deployment|enterprise adoption|企業導入|企業部署|'
    r'retail|e-commerce|零售|'
    r'logistics|supply chain automation|物流|'
    r'legal tech|legaltech|法律科技|'
    r'edtech|education technology|教育科技',
    re.IGNORECASE
)

def count_high_signal(news_text: str) -> int:
    """計算 news_text 中包含高信號關鍵字的行數（代表有實質新聞素材）"""
    return sum(1 for line in news_text.splitlines()
               if line.strip() and HIGH_SIGNAL_PAT.search(line))

# ══════════════════════════════════════════════════════════════════
#  分類路由：把 enrich 後的新聞素材分流到 hw/corp/app 三個桶，
#  取代舊版「單一素材池、先到先贏」的設計——一篇文章可同時命中多桶（不互斥），
#  三桶都沒命中的進「其餘」桶，附加到當下素材最少的那個桶，避免浪費。
# ══════════════════════════════════════════════════════════════════
CATEGORY_ROUTE_PATS = {
    'hw': re.compile(
        r'nvidia|tsmc|台積|hbm|cowos|micron|sk.?hynix|samsung foundry|amd|\bintel\b|\barm\b|'
        r'半導體|晶片|封裝|晶圓|foundry|\bwafer\b|\bfab\b|osat|asic|chiplet|\btsv\b|emib|reticle|'
        r'export (?:ban|control|restriction)|chip ban|供應鏈|supply chain',
        re.IGNORECASE
    ),
    'corp': re.compile(
        r'data.?center|資料中心|\bcsp\b|capex|\bcloud\b|hyperscaler|\bmw\b|\bgw\b|'
        r'收購|acquisition|merger|融資|funding|投資|microsoft|google|meta|amazon|apple|'
        r'openai|anthropic|infrastructure investment',
        re.IGNORECASE
    ),
    'app': re.compile(
        r'healthcare|clinical|hospital|diagnos|medical ai|drug discovery|pharma|醫療|臨床|'
        r'fintech|fraud|financial services|insurance ai|金融科技|詐欺|'
        r'manufacturing|industrial automation|factory automation|製造|工廠自動化|'
        r'enterprise deployment|enterprise adoption|企業導入|企業部署|'
        r'retail|e-commerce|零售|logistics|物流|legal.?tech|法律科技|'
        r'edtech|education technology|教育科技',
        re.IGNORECASE
    ),
}

# corp 桶選材 80/20 原則用：全球市占領先巨頭清單（中英文皆收，命中即視為「巨頭」）。
# 用於 route_snippets 內把 corp 桶排序、讓 enrich_with_full_text 的 round-robin
# 優先分到巨頭文章的全文抓取名額，避免區域性小型雜訊擠佔巨頭動態的版面。
MAJOR_PLAYERS_PAT = re.compile(
    r'\baws\b|amazon|microsoft|\bazure\b|\bgoogle\b|alphabet|\bmeta\b|\bapple\b|'
    r'\bnvidia\b|openai|anthropic|\boracle\b|\bxai\b|\btesla\b|'
    r'alibaba|阿里|tencent|騰訊|bytedance|字節|samsung|三星|'
    r'tsmc|台積|broadcom|\bamd\b|\bintel\b|英特爾|softbank|軟銀|coreweave',
    re.IGNORECASE
)

# 11-29 corp 三層平衡（使用者：供應鏈、資本支出、政策都重要，都要）：
#   route_snippets 依層輪流排序（資本支出→供應鏈→政策→其他，每層內巨頭優先），
#   讓全文抓取名額與 prompt 裝箱都涵蓋三層；make_prompt 的 corp 規則請 LLM 各層有具體素材時各挑一則。
#   其他＝融資、產品、人事等；仍保留，只是不再佔滿前段。回復：False 或環境變數 CORP_LAYER_BALANCE=0。
CORP_LAYER_BALANCE = True
if os.environ.get('CORP_LAYER_BALANCE', '').strip() == '0':
    CORP_LAYER_BALANCE = False
CORP_LAYER_ORDER = ('capex', 'supply', 'policy', 'other')
CORP_LAYER_PATS = {
    'policy': re.compile(
        r'export (?:ban|control|restriction|licen[cs]e)|tariff|sanction|antitrust|regulat|lawsuit|\bsued?\b|'
        r'\bftc\b|\bdoj\b|commerce department|department of commerce|\bbis\b|white house|congress|senate|'
        r'\beu\b|european commission|government|ministry|\bban\b|probe|investigation|national security|'
        r'testif(?:y|ies)|countersuit|(?:pause|halt|suspend)s? (?:on )?(?:\w+ )?shipments|'
        r'出口管制|關稅|制裁|反壟斷|監管|法規|政府|禁令|調查', re.I),
    'supply': re.compile(
        r'supply chain|supplier|shortage|foundry|\bwafer|\bfab\b|packaging|cowos|\bhbm\b|\bdram\b|'
        r'\bnand\b|memory (?:chip|price|supply)|components?|(?:production|manufacturing) capacity|tsmc|sk ?hynix|micron|'
        r'供應鏈|供應商|缺貨|短缺|代工|晶圓|封裝|記憶體|產能', re.I),
    'capex': re.compile(
        r'capex|capital expenditure|data.?cent(?:er|re)|\bgw\b|\bmw\b|gigawatt|megawatt|power plant|'
        r'\bgrid\b|electricity|infrastructure|compute (?:deal|contract|capacity)|cloud (?:deal|contract)|'
        r'spending|build-?out|\blease|資本支出|資料中心|電力|算力|基礎建設', re.I),
}
# 摘要階段的資本支出只認明確字詞（spending、infrastructure 在摘要裡太泛，11-29 審查：GTA VI、Anthropic 聲明被誤判）
_CORP_CAPEX_STRICT = re.compile(r'capex|capital expenditure|data.?cent(?:er|re)|\bgw\b|gigawatt|資本支出|資料中心', re.I)

def _corp_layer(s):
    """corp 候選的層別：先只看標題（摘要雜訊多），標題判不出再看摘要；
    政策優先判（出口管制新聞常同時提到晶片），再供應鏈、資本支出，都沒命中＝other。"""
    # 去掉開頭的 RSS 標籤（如 [CSP/CapEx]），否則標籤字樣會讓每則都判成 capex
    text = re.sub(r'^\[[^\]]+\]\s*', '', s.split(' | SOURCE_URL:', 1)[0])
    title = text.split(' — ', 1)[0]
    for k in ('policy', 'supply', 'capex'):
        if CORP_LAYER_PATS[k].search(title):
            return k
    for k in ('policy', 'supply'):
        if CORP_LAYER_PATS[k].search(text):
            return k
    return 'capex' if _CORP_CAPEX_STRICT.search(text) else 'other'

def balance_corp_layers(items):
    """依 CORP_LAYER_ORDER 輪流取，每層內維持原順序（巨頭優先）。穩定、決定性。"""
    queues = {k: [] for k in CORP_LAYER_ORDER}
    for it in items:
        queues[_corp_layer(it)].append(it)
    out, idx = [], 0
    while len(out) < len(items):
        for k in CORP_LAYER_ORDER:
            if idx < len(queues[k]):
                out.append(queues[k][idx])
        idx += 1
    return out

# ── hw / app 桶內排序（讓全文挑選與 6000 字裝箱都先吃到最對題的來源）──
# 來源鍵：gnews-* 用 label；其餘用 SOURCE_URL 的網域（RSS label 如 "Semiconductor" 多來源共用，
# 無法區分）。優先級 0=高、1=中（未列者預設）、2=低。分級理由與調整方式：
#  - hw：gnews-chip／Tom's Hardware／DCD／digitimes／eetimes 直接報晶片與基礎設施，最對題；
#    semiengineering 常為研討會場次、CNBC 常被單一事件洗版，降為低優先（仍保留，排在後面）。
#  - app：gnews-app 與垂直／科技媒體為高優先；CNBC、semiengineering 與 app 關聯弱，降為低。
#  - DDG 的 label（產業投資／出口管制／企業採用／應用落地）不在表內者視為中優先。
HW_SOURCE_PRIORITY = {
    'gnews-chip': 0, 'tomshardware.com': 0, 'datacenterdynamics.com': 0,
    'digitimes.com': 0, 'eetimes.com': 0,
    'semiengineering.com': 2, 'cnbc.com': 2,
}
APP_SOURCE_PRIORITY = {
    'gnews-app': 0, 'technologyreview.com': 0, 'venturebeat.com': 0,
    'theverge.com': 0, 'arstechnica.com': 0, 'techcrunch.com': 0,
    '企業採用': 0, '應用落地': 0,
    'semiengineering.com': 2, 'cnbc.com': 2,
}
BUCKET_SOURCE_PRIORITY = {'hw': HW_SOURCE_PRIORITY, 'app': APP_SOURCE_PRIORITY}
# 同話題判定：標題關鍵詞共享 >= 2 個，或 Jaccard >= 0.3，視為同話題；同話題最多 2 條排前面
TOPIC_SHARED_KW_MIN = 2
TOPIC_JACCARD_MIN = 0.3
TOPIC_MAX_PER_BUCKET = 2
_TOPIC_STOPWORDS = frozenset((
    'this that with from have will says said about after over into more than what when '
    'their they them been were also just your like amid could would should while where '
    'which these those here there some most much many other only news report reports '
    'chip chips data center centers new year week today first back make makes made '
).split())

def _snippet_source_key(s):
    m = re.match(r'\[([^\]]+)\]', s)
    label = m.group(1) if m else ''
    # gnews 與 DDG 主題標籤（企業採用／應用落地）以 label 為準，不看網域
    if label.startswith('gnews') or label in ('企業採用', '應用落地'):
        return label
    um = re.search(r'SOURCE_URL:https?://([^/\s]+)', s)
    if um:
        host = um.group(1).lower()
        return host[4:] if host.startswith('www.') else host
    return label

def _funnel_add(stage, source_key, n=1):
    """11-25：每來源漏斗計數 RUN_STATS['source_funnel'][來源鍵][stage] += n（純記錄，不影響選材；
    失敗只印警告）。stage：candidates＝去重＋近三日預過濾後的候選、dropped_unmatched＝三類都沒命中被丟、
    sent＝實際進主呼叫 prompt 的條目、final＝最終成卡（來源網址網域）。"""
    try:
        f = RUN_STATS.setdefault('source_funnel', {})
        row = f.setdefault(source_key or '?', {})
        row[stage] = row.get(stage, 0) + n
    except Exception as e:
        print(f"  ⚠ source_funnel 記錄失敗（不影響資料生成）：{e}")

def _snippet_topic_kw(s):
    body = re.sub(r'^\[[^\]]+\]\s*', '', s).split(' — ', 1)[0].split(' | SOURCE_URL:', 1)[0]
    kws = set()
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", body):
        lw = w.lower().strip("'-")
        if lw in _TOPIC_STOPWORDS:
            continue
        if len(lw) >= 4 or (len(lw) >= 3 and w.isupper()):
            kws.add(lw)
    return kws

def _same_topic(a, b):
    if not a or not b:
        return False
    inter = len(a & b)
    return inter >= TOPIC_SHARED_KW_MIN or inter / len(a | b) >= TOPIC_JACCARD_MIN

def rank_bucket(items, priorities):
    """hw/app 桶排序（穩定、決定性、不用隨機）：
    1) 依來源優先級分層；2) 同層內各來源輪流取（round-robin，來源依首次出現順序）；
    3) 同話題最多保留 TOPIC_MAX_PER_BUCKET 條在前，其餘移到最後（不刪除）。"""
    tiers = {}
    for s in items:
        key = _snippet_source_key(s)
        tiers.setdefault(priorities.get(key, 1), {}).setdefault(key, []).append(s)
    ordered = []
    for tier in sorted(tiers):
        queues = list(tiers[tier].values())
        idx = 0
        while any(idx < len(q) for q in queues):
            for q in queues:
                if idx < len(q):
                    ordered.append(q[idx])
            idx += 1
    clusters, head, tail = [], [], []
    for s in ordered:
        kw = _snippet_topic_kw(s)
        hit = None
        for c in clusters:
            if any(_same_topic(kw, m) for m in c['kws']):
                hit = c
                break
        if hit is None:
            clusters.append({'kws': [kw], 'n': 1})
            head.append(s)
        else:
            hit['kws'].append(kw)
            if hit['n'] < TOPIC_MAX_PER_BUCKET:
                hit['n'] += 1
                head.append(s)
            else:
                tail.append(s)
    return head + tail

def route_snippets(snippets):
    """把新聞摘要分流到 hw/corp/app 三桶；可同時命中多桶（不互斥）；
    三桶都沒命中者：原邏輯會附加到當下素材最少的桶，現改為只在該桶是 corp 時保留
    （corp 行為與舊版完全相同），若會落入 hw/app 則丟棄（避免雜訊稀釋對題新聞）。
    corp 桶另依 80/20 選材原則排序：命中 MAJOR_PLAYERS_PAT（全球市占領先巨頭）
    的文章排到最前面，讓後續 enrich_with_full_text 的全文抓取名額與
    enrich 揀選都優先落在巨頭動態上，抑制區域性小型雜訊。
    hw/app 桶另以 rank_bucket 排序（來源分級、輪流取、同話題上限）。"""
    buckets = {'hw': [], 'corp': [], 'app': []}
    unmatched = []
    for s in snippets:
        hit_any = False
        for cat, pat in CATEGORY_ROUTE_PATS.items():
            if pat.search(s):
                buckets[cat].append(s)
                hit_any = True
        if not hit_any:
            unmatched.append(s)
    sizes = {k: len(v) for k, v in buckets.items()}
    dropped_unmatched = 0
    for s in unmatched:
        target = min(sizes, key=lambda k: sizes[k])
        sizes[target] += 1
        if target == 'corp':
            buckets['corp'].append(s)
        else:
            dropped_unmatched += 1
            try:
                _funnel_add('dropped_unmatched', _snippet_source_key(s))
            except Exception:
                pass
    buckets['corp'].sort(key=lambda s: 0 if MAJOR_PLAYERS_PAT.search(s) else 1)
    if CORP_LAYER_BALANCE:
        try:
            buckets['corp'] = balance_corp_layers(buckets['corp'])
            _cl = {}
            for _s in buckets['corp']:
                _k = _corp_layer(_s)
                _cl[_k] = _cl.get(_k, 0) + 1
            RUN_STATS['corp_layers'] = {'candidates': _cl}
        except Exception as e:
            print(f"  ⚠ corp 分層排序失敗（維持巨頭優先排序）：{e}")
    for cat in ('hw', 'app'):
        buckets[cat] = rank_bucket(buckets[cat], BUCKET_SOURCE_PRIORITY[cat])
    print(f"  → 分類分流：hw {len(buckets['hw'])} / corp {len(buckets['corp'])} / app {len(buckets['app'])} 條"
          + (f"（其中 {len(unmatched)} 條無命中，{dropped_unmatched} 條丟棄）" if unmatched else ""))
    try:
        RUN_STATS['buckets'] = {c: len(buckets[c]) for c in ('hw', 'corp', 'app')}
        RUN_STATS['unmatched_dropped'] = dropped_unmatched
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（route_snippets，不影響資料生成）：{e}")
    return buckets

def make_empty_day() -> dict:
    """素材不足時回傳空日結構，不呼叫 LLM"""
    return {
        'date': DATE_STR,
        'is_sunday': IS_SUNDAY,
        'hw': [],
        'corp': [],
        'app': [],
        'glossary_new': [],
        'weekly_summary': None,
        '_skip_reason': 'insufficient_source_material',
    }

def parse_rss_date(item, ns):
    """嘗試解析 RSS/Atom 條目的發布時間，失敗回傳 None"""
    raw = (item.findtext('pubDate') or item.findtext('published') or
           item.findtext('atom:published', namespaces=ns) or
           item.findtext('updated') or item.findtext('atom:updated', namespaces=ns) or '')
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw.strip())
    except Exception:
        pass
    # 嘗試 ISO 8601
    for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%SZ', '%Y-%m-%d %H:%M:%S%z'):
        try:
            return datetime.strptime(raw.strip()[:25], fmt)
        except Exception:
            pass
    return None

# 彙整型文章標題 pattern：論文彙整/週報/每日摘要，本身是 meta-post 而非單一新聞事件，跳過
DIGEST_TITLE_PATS = re.compile(
    r'(?:literature digest|research digest|technical digest|chip industry.*digest|'
    r'\bweek\s+in\s+review\b|weekly\s+(?:digest|roundup|update|wrap)|'
    r'daily\s+(?:digest|roundup|briefing)|'
    r'\broundup\b|'
    r'論文匯總|技術論文|研究簡報|每週.*摘要|週報|每日簡報)',
    re.IGNORECASE
)

def fetch_rss():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=72)
    snippets = []
    feed_counts = {}
    digest_filtered = 0
    # 11-16：1116b 試跑 gnews 三個 feed 全部消失卻看不出原因 → 每個 feed 失敗原因、0 則、抓取時間都記錄
    feed_errors = []
    gnews_times = []
    for label, url in RSS_FEEDS:
        host = url.split('/')[2]
        if label.startswith('gnews'):
            gnews_times.append({'label': label, 'at': datetime.now(TW).isoformat(timespec='seconds')})
        try:
            req = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    raw = r.read()
            except urllib.error.HTTPError as he:
                raw = None
                if he.code == 403:
                    # 11-25：TechCrunch 對過短 UA 回 403、完整瀏覽器 UA 回 200；只在 403 時改用完整 UA 重試一次，
                    # 原本抓得到的 feed 行為不變
                    try:
                        req2 = urllib.request.Request(url, headers={'User-Agent': _GNEWS_UA})
                        with urllib.request.urlopen(req2, timeout=10) as r2:
                            raw = r2.read()
                        print(f"  RSS 403 改用完整 UA 重試成功（{host}）")
                    except Exception:
                        raw = None
                if raw is None:
                    feed_errors.append({'label': label, 'host': host, 'error': f"HTTP {he.code}",
                                        'detail': str(he.reason)[:120]})
                    print(f"  RSS failed ({host}): HTTP {he.code}")
                    continue
            try:
                root = ET.fromstring(raw)
            except ET.ParseError as pe:
                # 11-24：The Register 偶發 ParseError（not well-formed）→ 先移除 XML 1.0 不允許的控制字元再 parse；
                # 仍失敗就把回應開頭寫進 detail（判斷是不是擋爬蟲的 HTML 頁），再往外拋
                cleaned = re.sub(rb'[\x00-\x08\x0b\x0c\x0e-\x1f]', b'', raw)
                try:
                    root = ET.fromstring(cleaned)
                except ET.ParseError:
                    head = raw[:160].decode('utf-8', 'replace').replace('\n', ' ')
                    raise ET.ParseError(f"{pe}; head={head}")
            ns = {'atom':'http://www.w3.org/2005/Atom'}
            # Handle both RSS and Atom
            items = root.findall('.//item') or root.findall('.//atom:entry', ns)
            kept = 0
            for item in items[:25]:
                title = (item.findtext('title') or item.findtext('atom:title',namespaces=ns) or '').strip()
                desc  = (item.findtext('description') or item.findtext('summary') or
                         item.findtext('atom:summary',namespaces=ns) or '').strip()
                # 跳過彙整型 meta-post（論文匯總、每週/每日摘要等）
                if DIGEST_TITLE_PATS.search(title):
                    digest_filtered += 1
                    continue
                # 擷取真實 URL（RSS <link> 或 Atom <link href>）
                link = item.findtext('link') or ''
                if not link:
                    link_el = item.find('atom:link', ns)
                    if link_el is not None:
                        link = link_el.get('href', '')
                link = link.strip()
                # 日期過濾：跳過 48h 前的舊文章
                pub = parse_rss_date(item, ns)
                if pub:
                    if pub.tzinfo is None:
                        pub = pub.replace(tzinfo=timezone.utc)
                    if pub < cutoff:
                        continue
                # Strip HTML tags
                desc_raw = re.sub(r'<[^>]+>', '', desc)
                desc = desc_raw[:200]
                if title and any(kw in (title+desc).lower() for kw in AI_KEYWORDS):
                    url_part = f" | SOURCE_URL:{link}" if link else ""
                    desc = trim_snippet_desc(desc_raw, 200, link, 'rss')   # 12-08：截斷尾段（開關關＝原 [:200]）
                    _src_el = item.find('source')
                    _record_meta(link, pub, _host_of(_src_el.get('url', '')) if _src_el is not None else '',
                                 path='gnews' if label.startswith('gnews') else 'rss')
                    snippets.append(f"[{label}] {title} — {desc}{url_part}")
                    kept += 1
            feed_counts[label] = feed_counts.get(label, 0) + kept
            if kept == 0:
                feed_errors.append({'label': label, 'host': host, 'error': 'zero_kept',
                                    'detail': f"items={len(items)} bytes={len(raw)}"})
            print(f"  RSS {label}({host}): {len(items)} items, {kept} kept (72h filter)")
        except Exception as e:
            feed_errors.append({'label': label, 'host': host, 'error': type(e).__name__,
                                'detail': str(e)[:300]})
            print(f"  RSS failed ({host}): {e}")
    try:
        RUN_STATS['feeds'] = feed_counts
        RUN_STATS['feed_errors'] = feed_errors
        RUN_STATS['gnews_feed_times'] = gnews_times
        RUN_STATS['digest_filtered'] = digest_filtered
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（fetch_rss，不影響資料生成）：{e}")
    return snippets

def fetch_ddg():
    snippets = []
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS
        except ImportError:
            return snippets
    queries = [
        ("產業投資",  "AI chip supply chain CapEx capacity investment strategic 2026"),
        ("出口管制",  "semiconductor export control restriction China supply chain 2026"),
        ("企業採用",  "enterprise AI deployment healthcare finance manufacturing commercial 2026"),
        ("應用落地",  "AI product launch real-world deployment industry adoption 2026"),
    ]
    ddgs = DDGS()
    for label, q in queries:
        for attempt in range(3):
            try:
                results = list(ddgs.news(q, max_results=5, timelimit="w"))
                for r in results:
                    link = r.get('url', '')
                    url_part = f" | SOURCE_URL:{link}" if link else ""
                    try:
                        _record_meta(link, _ctx_parse_date(r.get('date')), path='ddg')
                    except Exception:
                        pass
                    _body = trim_snippet_desc(r.get('body', ''), 150, link, 'ddg')   # 12-08：截斷尾段
                    snippets.append(f"[{label}] {r.get('title','')} — {_body}{url_part}")
                print(f"  DDG '{label}': {len(results)} results")
                break
            except Exception as e:
                if attempt < 2:
                    time.sleep(3)
                else:
                    print(f"  DDG '{label}' failed after 3 attempts: {e}")
    return snippets

# ── 內文有效性（11-16）：舊判準「>80 字元即成功」會把 Google News 轉址頁介紹句、
# 付費牆會員廣告當成內文。改成結構性判準：抓回的文字必須含該則標題的實質關鍵詞
# （英文去停用詞、長度≥4；中文取 bigram）至少 TEXT_TITLE_MIN_HITS 個，不寫死任何網站或句子。
_RELEVANCE_STOPWORDS = frozenset((
    'with from that this will says said about after over into more than what when their '
    'they them been were also just your like amid could would should while where which '
    'these those here there some most much many other only news report reports year week '
    'today first back make makes made have has having being does doing gets than then '
    'amid against among before below between during under until upon within without '
    'latest update updates live watch video photos exclusive analysis opinion '
).split())
_FETCH_STATE = {'last_reason': ''}

def _strip_media_suffix(title):
    """Google News 標題尾端「 - 媒體名」不算標題內容（媒體名常出現在任何頁面）。"""
    return re.sub(r'\s+[-–—|]\s+[^-–—|]{2,40}$', '', (title or '').strip())

def _title_keywords(title):
    t = _strip_media_suffix(title)
    eng = set()
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", t):
        lw = w.lower().strip("'-")
        if lw.endswith("'s"):
            lw = lw[:-2]
        if len(lw) >= 4 and lw not in _RELEVANCE_STOPWORDS and not lw.isdigit():
            eng.add(lw)
    cjk = set()
    for run in re.findall(r'[一-鿿]{2,}', t):
        cjk.update(run[i:i + 2] for i in range(len(run) - 1))
    return eng, cjk

def text_matches_title(text, title, min_hits=None):
    """抓回的內文是否真的是這則新聞：標題關鍵詞命中數 ≥ min(門檻, 關鍵詞總數)；
    標題完全沒有可用關鍵詞時無法判定，視為不通過（保守）。"""
    if not text:
        return False
    min_hits = TEXT_TITLE_MIN_HITS if min_hits is None else min_hits
    eng, cjk = _title_keywords(title)
    total = len(eng) + len(cjk)
    if total == 0:
        return False
    low = text.lower()
    hits = sum(1 for w in eng if re.search(r'(?<![a-z0-9])' + re.escape(w), low))
    hits += sum(1 for b in cjk if b in text)
    if total == 1 and min_hits >= 2:
        # 11-16 審查：只有 1 個關鍵詞（如 "Nvidia's big week"）時，任何提到該公司的付費牆頁都會通過；
        # 改要求該詞＋標題中至少 1 個數字或短專有名詞（全大寫或首字大寫、2～3 字母）同時命中，否則判失敗
        if hits < 1:
            return False
        t = _strip_media_suffix(title)
        extras = set(re.findall(r'(?<![\w.])\d+(?:\.\d+)?(?![\w])', t))
        extras |= {w.lower() for w in re.findall(r'\b[A-Z][A-Za-z]{1,2}\b', t)
                   if w.lower() not in ('ai', 'the', 'and', 'for', 'new', 'its', 'to', 'in', 'on', 'of', 'at', 'by', 'is', 'as')}
        return any(re.search(r'(?<![a-z0-9])' + re.escape(x) + r'(?![a-z0-9])', low) for x in extras)
    return hits >= min(min_hits, total)

def _desc_residue_empty(title, desc):
    """RSS 描述是否為空，或扣掉標題已有的詞（英數詞、中文單字）後什麼都不剩。"""
    if not (desc or '').strip():
        return True
    tw = {w.lower() for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", title or '')}
    rest_eng = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", desc) if w.lower() not in tw]
    t_cjk = set(re.findall(r'[一-鿿]', title or ''))
    rest_cjk = [c for c in re.findall(r'[一-鿿]', desc) if c not in t_cjk]
    return not rest_eng and not rest_cjk

def summary_is_headline_only(title, desc):
    """摘要候選的 RSS 描述是否只是標題（＋媒體名）：扣掉標題已有的詞後，新詞少於
    HEADLINE_DESC_MIN_NEW_WORDS 個（中文以 bigram 計，門檻×2）即視為只有標題。"""
    tw = {w.lower() for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", title or '')}
    dw = [w.lower() for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", desc or '')]
    new_eng = {w for w in dw if w not in tw and len(w) >= 3}
    t_cjk = set()
    for run in re.findall(r'[一-鿿]{2,}', title or ''):
        t_cjk.update(run[i:i + 2] for i in range(len(run) - 1))
    new_cjk = set()
    for run in re.findall(r'[一-鿿]{2,}', desc or ''):
        new_cjk.update(b for b in (run[i:i + 2] for i in range(len(run) - 1)) if b not in t_cjk)
    return len(new_eng) < HEADLINE_DESC_MIN_NEW_WORDS and len(new_cjk) < HEADLINE_DESC_MIN_NEW_WORDS * 2

# ── Google News 解碼（11-16）：news.google.com/rss/articles/… 直接抓只會拿到 Google 介紹頁。
# 取文章頁的 data-n-a-sg／data-n-a-ts 簽章，POST batchexecute（rpcid Fbv4je，garturlreq）
# 換回原網址。只對 enrich_with_full_text 即將抓全文的候選解碼；每則間隔 ≥ GNEWS_DECODE_GAP 秒、
# 單次上限 GNEWS_DECODE_MAX 則；遇 HTTP 429 依 GNEWS_429_WAITS 退避重試（11-19），連續 429 才停止。失敗不中斷管線。
_GNEWS_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
             '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
_GNEWS_ARTICLE_PAT = re.compile(r'^https?://news\.google\.com/(?:rss/)?articles/([^?/#]+)', re.I)

class GNewsRateLimited(Exception):
    def __init__(self, msg='', retry_after=None):
        super().__init__(msg)
        self.retry_after = retry_after  # 秒數（float）或 None

def _parse_retry_after(value):
    """Retry-After 標頭 → 秒數；支援整數秒與 HTTP 日期，解析不了回 None。"""
    if not value:
        return None
    value = str(value).strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return None

def is_gnews_url(url):
    return bool(_GNEWS_ARTICLE_PAT.match(url or ''))

def _gnews_get(url, data=None, headers=None):
    import urllib.error
    h = {'User-Agent': _GNEWS_UA}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=GNEWS_TIMEOUT) as r:
            return r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        if e.code == 429:
            ra = None
            try:
                ra = _parse_retry_after(e.headers.get('Retry-After') if e.headers else None)
            except Exception:
                ra = None
            raise GNewsRateLimited(str(e), retry_after=ra)
        raise

def _gnews_parse_batchexecute(out):
    """從 batchexecute 回應取原網址：先正規解析（JSON 內嵌 JSON，\\u003d 等跳脫由 json 還原），
    失敗再用正規式退回並手動還原 unicode 跳脫。"""
    for line in (out or '').splitlines():
        line = line.strip()
        if not line.startswith('[['):
            continue
        try:
            arr = json.loads(line)
        except Exception:
            continue
        for row in arr:
            if isinstance(row, list) and len(row) > 2 and row[0] == 'wrb.fr' and isinstance(row[2], str):
                try:
                    inner = json.loads(row[2])
                except Exception:
                    continue
                if isinstance(inner, list) and len(inner) > 1 and inner[0] == 'garturlres' \
                        and isinstance(inner[1], str) and inner[1].startswith('http'):
                    return inner[1]
    m = re.search(r'garturlres\\+",\\+"(.*?)\\+"', out or '')
    if not m:
        return None
    u = m.group(1)
    u = re.sub(r'\\+u([0-9a-fA-F]{4})', lambda x: chr(int(x.group(1), 16)), u)
    u = u.replace('\\/', '/').replace('\\', '')
    return u if u.startswith('http') else None

def decode_gnews_url(url):
    """回傳原網址或 None；遇 429 拋 GNewsRateLimited（呼叫端據此停止後續解碼）。"""
    import urllib.parse
    m = _GNEWS_ARTICLE_PAT.match(url or '')
    if not m:
        return None
    aid = m.group(1)
    sg = ts = None
    for page in (f"https://news.google.com/articles/{aid}", f"https://news.google.com/rss/articles/{aid}"):
        html = _gnews_get(page)
        sgm = re.search(r'data-n-a-sg="([^"]+)"', html)
        tsm = re.search(r'data-n-a-ts="([^"]+)"', html)
        if sgm and tsm:
            sg, ts = sgm.group(1), tsm.group(1)
            break
    if not (sg and ts):
        return None
    inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
             '"X","X",1,[1,1,1],1,1,null,0,0,null,0],"' + aid + '",' + ts + ',"' + sg + '"]')
    payload = json.dumps([[["Fbv4je", inner, None, "generic"]]])
    body = urllib.parse.urlencode({'f.req': payload}).encode()
    out = _gnews_get('https://news.google.com/_/DotsSplashUi/data/batchexecute', body,
                     {'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'})
    dec = _gnews_parse_batchexecute(out)
    if dec and not is_gnews_url(dec):
        return dec
    return None

def _gnews_429_wait(state, retry_no, retry_after):
    """第 retry_no 次重試（0 起算）前要等的秒數；超過總額度回 None（呼叫端據此停止）。"""
    if retry_no >= len(GNEWS_429_WAITS):
        return None
    if retry_after is not None:
        wait = max(float(GNEWS_429_RETRY_AFTER_MIN), float(retry_after))
    else:
        wait = float(GNEWS_429_WAITS[retry_no])
    remaining = GNEWS_429_TOTAL_WAIT_MAX - state.get('backoff_wait_sec', 0)
    if wait > remaining:
        return None
    return wait

def gnews_decode_limited(url, state):
    """加上次數上限、間隔與 429 退避／熔斷的解碼；state 會被更新並寫進 RUN_STATS['gnews_decode']。
    11-19：遇 429 不再立刻放棄整批，見 GNEWS_429_WAITS 註解；backoff_count／backoff_wait_sec 記退避次數與秒數。"""
    if not GNEWS_DECODE or state.get('rate_limited'):
        state['skipped'] = state.get('skipped', 0) + 1
        return None
    if state.get('attempted', 0) >= GNEWS_DECODE_MAX:
        state['skipped_cap'] = state.get('skipped_cap', 0) + 1
        return None
    if 'started_at' not in state:
        state['started_at'] = datetime.now(TW).isoformat(timespec='seconds')
    state.setdefault('backoff_count', 0)
    state.setdefault('backoff_wait_sec', 0)
    dec = None
    retry_no = 0
    while True:
        wait = GNEWS_DECODE_GAP - (time.time() - state.get('_last', 0.0))
        if state.get('_last') and wait > 0:
            time.sleep(wait)
        state['attempted'] = state.get('attempted', 0) + 1
        try:
            dec = decode_gnews_url(url)
            state['_last'] = time.time()
            break
        except GNewsRateLimited as e:
            state['_last'] = time.time()
            dec = None
            bw = _gnews_429_wait(state, retry_no, getattr(e, 'retry_after', None))
            if bw is None or state['attempted'] >= GNEWS_DECODE_MAX:
                state['rate_limited'] = True
                print("  ⚠ Google News 解碼連續遇到 HTTP 429（或退避額度／次數用完），本次執行停止所有後續解碼")
                break
            retry_no += 1
            state['backoff_count'] += 1
            state['backoff_wait_sec'] = int(round(state['backoff_wait_sec'] + bw))
            print(f"  ⚠ Google News 解碼遇到 HTTP 429，等待 {bw:.0f} 秒後重試（第 {retry_no} 次）")
            time.sleep(bw)
            state['_last'] = 0.0  # 剛退避完，不再疊加 GNEWS_DECODE_GAP
        except Exception as e:
            state['_last'] = time.time()
            dec = None
            print(f"  ⚠ Google News 解碼失敗（不影響管線）：{str(e)[:80]}")
            break
    if dec:
        state['ok'] = state.get('ok', 0) + 1
    else:
        state['failed'] = state.get('failed', 0) + 1
    return dec

# ── 12-08 素材完整度：截斷尾段（TRUNC_TAIL_TRIM）與付費牆預告句（PAYWALL_TEASER_GATE）──
_TT_ELLIPSIS_TAIL = re.compile(r'\s*(?:\[\s*(?:…|\.{3}|&#8230;|&hellip;)\s*\]|…+|\.{3,}|&#8230;|&hellip;)\s*$')
_TT_SENT_END = re.compile(r'[.!?]["”’)\]]?(?=\s|$)|[。！？]["”’」』)\]]?')
_TT_CLAUSE = re.compile(r'[,;:](?=\s)|[，；：、]|\s[—–-](?=\s)')
_TT_LAST_WORD = re.compile(r'([A-Za-z][A-Za-z0-9\-]*)$')
_TT_ABBR = re.compile(r'(?:^|\s)(?:[A-Z]\.){1,3}$|(?:Mr|Ms|Mrs|Dr|Inc|Corp|Co|Ltd|vs|No|St|Jr|Sr)\.$')
_TRUNC_STUBS = {}   # {正規化網址: 素材被切斷的半個字}（gist_gate 的 trunc_stub 判定用）
_TEASER_URLS = set()   # 預告句換成描述的網址：_fa_index_materials 同全文一樣補接原 RSS 描述

def _tt_stats():
    return RUN_STATS.setdefault('material_trim', {'truncated_trimmed': 0, 'by_source': {}, 'stubs': 0,
                                                  'paywall_teaser_downgraded': 0, 'paywall_items': [],
                                                  'trunc_stub_viol': 0})

def trim_truncated_tail(text, original=None):
    """殘缺尾段處理。original＝程式截斷前的原字串（有給且比 text 長＝確定被截）；
    以 …／[...]／... 結尾也視為被截。沒被截 → 原樣回傳。被截 → 先去掉省略號；
    結尾已是句末就保留；否則退回最後一個句末（保留 ≥40%），再不行退回最後一個子句分隔（保留 ≥50%），
    最後退回最後一個完整字詞。回傳 (新文字, 殘詞)；殘詞＝確定被切斷的半個英文字（≥3 字元），否則 ''。"""
    t = (text or '').rstrip()
    if not t:
        return text, ''
    cut = original is not None and len(original.rstrip()) > len(t)
    partial = bool(cut and t[-1:].isalnum() and original[len(t):len(t) + 1].isalnum())
    attached = False   # 省略號緊貼字詞（例：Clo…）：最後一個字可能不完整，但不確定，不記殘詞
    if cut and re.search(r'\d\.$', t) and original[len(t):len(t) + 1].isdigit():
        t = t[:-1]         # 截在小數點（rose 3.｜5%）：不是句末，數字不完整，整個數字當殘缺尾段
        partial = True
    ell = _TT_ELLIPSIS_TAIL.search(t)
    if ell:
        attached = not ell.group(0)[:1].isspace() and t[ell.start() - 1:ell.start()].isalnum()
        t = t[:ell.start()].rstrip()
        cut = True
    if not cut or not t:
        return text, ''
    stub = ''
    if partial:
        m = _TT_LAST_WORD.search(t)
        stub = m.group(1) if (m and len(m.group(1)) >= 3) else ''   # 2 字母殘詞（an、Te）太容易誤中，不記
    if re.search(r'[.!?。！？]["”’」』)\]]?$', t) and not _TT_ABBR.search(t):
        return t, ''   # 省略號前已是完整句
    n = len(t)
    ends = [m.end() for m in _TT_SENT_END.finditer(t) if not _TT_ABBR.search(t[:m.end()])]
    if ends and ends[-1] >= 0.4 * n:
        return t[:ends[-1]].rstrip(), stub
    clauses = [m.start() for m in _TT_CLAUSE.finditer(t)]
    if clauses and clauses[-1] >= 0.5 * n and clauses[-1] >= 20:
        return t[:clauses[-1]].rstrip(' ,;:，；：、—–-'), stub
    if partial or attached:
        sp = t.rfind(' ')
        if sp >= 20:
            return t[:sp].rstrip(' ,;:，；：、—–-'), stub
    return t, stub

def _tt_record(kind, url, before, after, stub):
    """記錄一次修剪（只在真的有變時計數）；殘詞記在該網址下。"""
    try:
        if after == before:
            return
        st = _tt_stats()
        st['truncated_trimmed'] += 1
        st['by_source'][kind] = st['by_source'].get(kind, 0) + 1
        if stub and url:
            _TRUNC_STUBS[_norm_url(url)] = stub
            st['stubs'] += 1
    except Exception as e:
        print(f"  ⚠ 截斷尾段統計失敗（不影響資料生成）：{e}")

def trim_snippet_desc(desc_raw, limit, url, kind):
    """RSS／DDG 描述：原本 desc_raw[:limit]；TRUNC_TAIL_TRIM 開時再切掉殘缺尾段。"""
    cut = desc_raw[:limit]
    if not TRUNC_TAIL_TRIM:
        return cut
    try:
        new, stub = trim_truncated_tail(cut, desc_raw)
        _tt_record(kind, url, cut, new, stub)
        return new
    except Exception as e:
        print(f"  ⚠ 描述截斷處理失敗（沿用原描述）：{e}")
        return cut

# 付費牆／登入牆常見網域（12-08 盤點 history 與 dryrun：digitimes 佔 23/31 張卡、抓回一律只有預告段）
PAYWALL_DOMAINS = ('digitimes.com', 'bloomberg.com', 'wsj.com', 'ft.com', 'theinformation.com', 'nikkei.com',
                   'barrons.com', 'economist.com', 'nytimes.com', 'washingtonpost.com', 'businessinsider.com',
                   'reuters.com', 'semianalysis.com', 'theelec.net', 'chosun.com', 'economictimes.indiatimes.com')
PAYWALL_TEASER_MAX_CHARS = 300        # 任何網域：短於此且 ≤3 句 → 預告句（真全文都到 max_chars 上限 1100；
                                      # 不在名單的網域取保守值，避免誤傷 300–400 字的短完整稿）
PAYWALL_DOMAIN_MAX_CHARS = 700        # 付費牆網域，或以省略號結尾：短於此 → 預告句
PAYWALL_TEASER_MAX_SENTS = 3

def _is_paywall_teaser(text, url):
    """抓回的文字是否只是預告句（og:description／付費牆導言），而不是全文。回傳理由字串或 ''。"""
    t = (text or '').strip()
    if not t:
        return ''
    n = len(t)
    h = (_host_of(url) or '').lower()
    on_list = any(h == d or h.endswith('.' + d) for d in PAYWALL_DOMAINS)
    if n < PAYWALL_DOMAIN_MAX_CHARS and on_list:
        return f'付費牆網域 {h} 且只有 {n} 字'
    if n < PAYWALL_DOMAIN_MAX_CHARS and _TT_ELLIPSIS_TAIL.search(t):
        return f'以省略號結尾且只有 {n} 字'
    sents = len([m for m in _TT_SENT_END.finditer(t) if not _TT_ABBR.search(t[:m.end()])])
    if n < PAYWALL_TEASER_MAX_CHARS and sents <= PAYWALL_TEASER_MAX_SENTS:
        return f'只有 {n} 字、{sents} 句'
    return ''

def fetch_article_text(url, max_chars=1100, timeout=6, title=None, paywall_check=True):
    """抓取文章內文前幾段真實段落，取代單薄的 RSS/DDG 摘要（title+200字短句無法支撐具體事實）。
    title：給了就做內文有效性檢查（text_matches_title），不通過視為抓取失敗回 None。
    _FETCH_STATE['last_reason'] 記錄最近一次失敗原因（http_4xx／invalid_text／error／paywall_teaser）。
    12-08：PAYWALL_TEASER_GATE 開時，預告句不算全文（回 None，預告句放 _FETCH_STATE['last_teaser']）；
    TRUNC_TAIL_TRIM 開時，被 max_chars 截斷的尾段切到最後一個句末。
    paywall_check=False：不做預告句判定（補深／替代來源／背景補充沿用各自原本的收件標準，如補深 ≥300 字）。"""
    _FETCH_STATE['last_reason'] = ''
    if not (TRUNC_TAIL_TRIM or PAYWALL_TEASER_GATE):
        text = _fetch_article_text_raw(url, max_chars, timeout)
        if text and title and not text_matches_title(text, title):
            _FETCH_STATE['last_reason'] = 'invalid_text'
            return None
        if not text and not _FETCH_STATE['last_reason']:
            _FETCH_STATE['last_reason'] = 'invalid_text'
        return text
    _FETCH_STATE['last_teaser'] = ''
    raw = _fetch_article_text_raw(url, max_chars + 1, timeout) if TRUNC_TAIL_TRIM \
        else _fetch_article_text_raw(url, max_chars, timeout)
    text = raw[:max_chars] if raw else raw
    if text and title and not text_matches_title(text, title):
        _FETCH_STATE['last_reason'] = 'invalid_text'
        return None
    if not text and not _FETCH_STATE['last_reason']:
        _FETCH_STATE['last_reason'] = 'invalid_text'
    if text and PAYWALL_TEASER_GATE and paywall_check:
        try:
            why = _is_paywall_teaser(text, url)
        except Exception as e:
            why = ''
            print(f"  ⚠ 預告句判定失敗（視為全文）：{e}")
        if why:
            teaser = text
            if TRUNC_TAIL_TRIM:
                try:
                    teaser = trim_truncated_tail(text)[0]
                except Exception:
                    pass
            _FETCH_STATE['last_reason'] = 'paywall_teaser'
            _FETCH_STATE['last_teaser'] = teaser
            _FETCH_STATE['last_teaser_why'] = why
            return None
    if text and TRUNC_TAIL_TRIM:
        try:
            new, stub = trim_truncated_tail(text, raw)
            if len(new) > 80:
                _tt_record('fulltext', url, text, new, stub)
                text = new
        except Exception as e:
            print(f"  ⚠ 全文截斷處理失敗（沿用原文）：{e}")
    return text

_OG_TYPE_PATS = (
    re.compile(r'<meta[^>]+property=["\']og:type["\'][^>]*content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*property=["\']og:type["\']', re.I),
)

def _is_video_page(url, html):
    """11-18 A：影片頁判定（og:type 以 video 開頭，或網址路徑有 video／videos 這一段）。"""
    try:
        from urllib.parse import urlparse
        segs = [s.lower() for s in urlparse(url or '').path.split('/') if s]
        if 'video' in segs or 'videos' in segs:
            return True
    except Exception:
        pass
    head = (html or '')[:300_000]
    for pat in _OG_TYPE_PATS:
        m = pat.search(head)
        if m:
            return m.group(1).strip().lower().startswith('video')
    return False

def _fetch_article_text_raw(url, max_chars=1100, timeout=6):
    import urllib.error
    try:
        req = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
        try:
            r = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            _FETCH_STATE['last_reason'] = f'http_{e.code}'
            return None
        with r:
            raw = r.read(CLEAN_READ_BYTES if CLEAN_BOILERPLATE else 300_000)
        html = raw.decode('utf-8', errors='ignore')
        _ss_record_page(html, url, r.geturl() if hasattr(r, 'geturl') else '')   # 12-01：頁面發布日（來源新鮮度閘門）
        # 11-18 A：影片頁只有影片簡介（11-18 Fox Business 兩段簡介共 435 字被當全文，漏過 desc_only，
        # 分析寫出原文沒有的推論）。結構性判準：og:type 為 video* 或網址路徑含 /video(s)/ 段，一律視為抓不到內文
        if _is_video_page(url, html):
            _FETCH_STATE['last_reason'] = 'video_page'
            return None
        if CLEAN_BOILERPLATE:
            return extract_clean_text(html, max_chars)
        html = re.sub(r'<(script|style|noscript|nav|footer|header)[^>]*>.*?</\1>', ' ', html, flags=re.S|re.I)
        paras = re.findall(r'<p[^>]*>(.*?)</p>', html, flags=re.S|re.I)
        parts, total = [], 0
        for p in paras:
            t = re.sub(r'<[^>]+>', '', p)
            t = re.sub(r'\s+', ' ', t).strip()
            if len(t) > 40:  # 跳過導覽列/版權宣告等短句雜訊
                parts.append(t)
                total += len(t)
            if total >= max_chars:
                break
        text = ' '.join(parts)[:max_chars]
        return text if len(text) > 80 else None
    except Exception:
        _FETCH_STATE['last_reason'] = 'error'
        return None

# ── A1：樣板段落過濾（CLEAN_BOILERPLATE）──
# 2026-10-13 實例：舊擷取把 The Verge 頁首「Posts from this topic will be added…」
# 等追蹤按鈕文字、TechCrunch 活動廣告當成內文塞滿 1100 字，真正內文幾乎沒進素材，
# 模型只好自己補規格。判準一律結構性（同頁重複、連結密度、非句子），只有
# 訂閱/cookie/活動報名這類各站通用的片語用字串比對；不寫死任何特定網站。
CLEAN_READ_BYTES = 1_200_000   # 新式網頁 <head> 內嵌腳本常超過 300KB，舊上限會讀不到內文
CLEAN_MIN_CHARS = 300          # 文章範圍內過濾後少於此字數，改用整頁段落並補 og:description
_P_TAG_PAT = re.compile(r'<p(?:\s[^>]*)?>(.*?)</p>', flags=re.S | re.I)   # 舊版 <p[^>]*> 會誤吃 <path>/<picture>
_A_TAG_PAT = re.compile(r'<a\b[^>]*>(.*?)</a>', flags=re.S | re.I)
_BOILER_PHRASE_PAT = re.compile(
    r'subscribe|newsletter|sign up|sign in|log in|cookie|privacy policy|terms of (?:service|use)|'
    r'all rights reserved|advertisement|email digest|homepage feed|follow (?:topics|authors|us)|'
    r'register now|book (?:your|an?) |get (?:your|a) (?:pass|ticket)|tickets? (?:are|now)|'
    r'early[- ]bird|% off|save \$|limited time|exhibit table|sponsored',
    re.I)
_SENTENCE_END_PAT = re.compile(r'[.!?。！？]["”’)]?(?:\s|$)')

def _html_unescape(t):
    import html as _h
    return _h.unescape(t)

def _para_text(inner):
    t = re.sub(r'<[^>]+>', '', inner)
    t = _html_unescape(t)
    return re.sub(r'\s+', ' ', t).strip()

def _clean_paragraphs(html_fragment):
    """回傳過濾後段落清單。過濾：同頁重複段落（全部移除）、連結文字佔比>50%、
    不像句子（無句尾標點且少於 12 個字詞）、含通用訂閱/cookie/活動廣告片語。"""
    raw = []
    for inner in _P_TAG_PAT.findall(html_fragment):
        t = _para_text(inner)
        if len(t) <= 40:
            continue
        link_txt = ''.join(_para_text(a) for a in _A_TAG_PAT.findall(inner))
        raw.append((t, len(link_txt) / max(len(t), 1)))
    counts = {}
    for t, _ in raw:
        k = t.lower()
        counts[k] = counts.get(k, 0) + 1
    out, seen = [], set()
    for t, link_ratio in raw:
        k = t.lower()
        if counts[k] > 1 or k in seen:
            continue
        seen.add(k)
        if link_ratio > 0.5:
            continue
        if not _SENTENCE_END_PAT.search(t + ' ') and len(t.split()) < 12:
            continue
        if _BOILER_PHRASE_PAT.search(t):
            continue
        out.append(t)
    return out

def _og_description(html):
    m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:description|description)["\'][^>]*>', html, flags=re.I)
    if not m:
        return ''
    c = re.search(r'content=["\']([^"\']*)["\']', m.group(0), flags=re.I)
    return re.sub(r'\s+', ' ', _html_unescape(c.group(1))).strip() if c else ''

def extract_clean_text(html, max_chars=1100):
    """CLEAN_BOILERPLATE 版擷取：先取 <article> 內過濾後段落，不足 CLEAN_MIN_CHARS
    改用整頁過濾後段落；仍不足則把 og:description 放最前面補足。"""
    og = _og_description(html)
    html = re.sub(r'<(script|style|noscript|nav|footer|header|aside|form|figcaption|button|svg)\b[^>]*>.*?</\1>',
                  ' ', html, flags=re.S | re.I)
    paras = []
    arts = re.findall(r'<article\b[^>]*>(.*?)</article>', html, flags=re.S | re.I)
    if arts:
        paras = _clean_paragraphs(' '.join(arts))
    if sum(len(p) for p in paras) < CLEAN_MIN_CHARS:
        paras = _clean_paragraphs(html)
    if og and sum(len(p) for p in paras) < CLEAN_MIN_CHARS and not any(og[:60] in p for p in paras):
        paras = [og] + paras
    parts, total = [], 0
    for p in paras:
        parts.append(p)
        total += len(p)
        if total >= max_chars:
            break
    text = ' '.join(parts)[:max_chars]
    return text if len(text) > 80 else None

def _entry_title(s):
    """素材條目的原文標題（去 [label]／[HEADLINE_ONLY] 標記、去內文與網址）。"""
    t = re.sub(r'^(?:\[[^\]]+\]\s*)+', '', s)
    return t.split(' — ', 1)[0].split(' | SOURCE_URL:', 1)[0].strip()

# 11-25：條目換成全文時 RSS 描述會被丟掉，但描述也是同一來源的原文（常含導言）。
# 換之前先記下 {正規化網址: 描述}，_fa_index_materials 把它接在全文素材後面供各閘門比對（不進主 prompt）。
_RSS_DESC = {}

def _remember_rss_desc(entry, *urls):
    try:
        d = _entry_desc(entry)
        if d:
            for u in urls:
                if u:
                    _RSS_DESC.setdefault(_norm_url(u), d)
    except Exception:
        pass

def _entry_desc(s):
    """摘要條目（標題 — 描述 | SOURCE_URL:…）的描述部分；全文條目回傳空字串。"""
    if _FULLTEXT_ENTRY_PAT.search(s):
        return ''
    rest = s.split(' — ', 1)[1] if ' — ' in s else ''
    return rest.split(' | SOURCE_URL:', 1)[0].strip()

def mark_headline_only(entry):
    """在 [label] 之後插入 [HEADLINE_ONLY] 標記（已標過不重複）；無 label 時放最前面。"""
    if HEADLINE_ONLY_TAG in entry:
        return entry
    m = re.match(r'\[[^\]]+\]\s*', entry)
    if m:
        return entry[:m.end()] + HEADLINE_ONLY_TAG + ' ' + entry[m.end():]
    return HEADLINE_ONLY_TAG + ' ' + entry

# 11-30：素材的發布日（台北日期）與 Google News <source url> 網域，以正規化網址為 key 旁路記錄，
#    不寫進素材字串（主 prompt 不變）；替代來源日期比對、GN 未解碼時的權威性判斷用。
_PUB_DATES = {}
_GN_SRC_HOST = {}

def _record_meta(url, pub=None, src_host='', path=''):
    """記錄素材發布日與 GN 來源網域；任何錯誤吞掉。path：來源路徑（rss／gnews／ddg，來源新鮮度閘門記錄用）。"""
    try:
        if not url:
            return
        key = _norm_url(url)
        if path:
            _SRC_PATH.setdefault(key, path)
        if pub is not None:
            if isinstance(pub, datetime):
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
                pub = pub.astimezone(TW).date()
            _PUB_DATES[key] = pub
        if src_host:
            _GN_SRC_HOST[key] = src_host
    except Exception:
        pass

def _replace_source_url(entry, new_url):
    try:
        m0 = re.search(r'SOURCE_URL:(\S+)', entry)
        if m0:
            k0 = _norm_url(m0.group(1))
            if k0 in _PUB_DATES:
                _PUB_DATES.setdefault(_norm_url(new_url), _PUB_DATES[k0])
    except Exception:
        pass
    return re.sub(r'SOURCE_URL:\S+', lambda _m: 'SOURCE_URL:' + new_url, entry, count=1)

# ── 12-01 來源新鮮度閘門（STALE_SOURCE_DAYS）──
# 12-01 KPJ Healthcare 卡：DDG 主題搜尋（fetch_ddg 沒有日期過濾，timelimit='w' 也不可靠）帶進 6/16 股東會舊聞，
# 頁面 article:published_time 寫 16/06/2026 但管線從不讀頁面日期，卡片照常上線。
# 規則：卡片來源發布日距執行日（台北）超過 STALE_SOURCE_DAYS 天 → 不可用。替代來源（補深／權威性換源）
# 日期過舊或未知一律拒絕；原始來源過舊移除卡片（分類空了補佔位卡），日期未知沿用現行（只記錄）。
# 發布日優先序：頁面 meta（article:published_time 等）→ JSON-LD datePublished → 網址內日期 → RSS／GN／DDG 日期 → <time datetime>。
# 回復：環境變數 STALE_SOURCE_DAYS=0 關閉。
STALE_SOURCE_DAYS = _env_int('STALE_SOURCE_DAYS', 14)
STALE_SAMPLE_MAX = 8
STALE_GATE_FETCH_MAX = 12        # 閘門時對「日期未知」的原始來源補抓頁面判定日期的上限（不呼叫 Groq）
_PAGE_DATES = {}                 # 正規化網址 → (date, 'meta'／'jsonld'／'time')
_SRC_PATH = {}                   # 正規化網址 → 'rss'／'gnews'／'ddg'／'alt_*'
_PAGE_FETCHED = set()           # 已抓過頁面（不論有無日期）的正規化網址，閘門不重抓
_FEED_DATE_ALIAS = {}            # GN 解碼後網址 → GN pubDate（enrich 換全文時 _PUB_DATES 不會帶過去，這裡另記，不影響替代來源日期比對）

_SS_META_KEYS = ('article:published_time', 'og:article:published_time', 'og:published_time', 'published_time',
                 'datepublished', 'article.published', 'publishdate', 'publish-date', 'publish_date', 'pubdate',
                 'parsely-pub-date', 'sailthru.date', 'dc.date.issued', 'dcterms.created', 'dc.date',
                 'cxenseparse:recs:publishtime', 'article_date_original', 'original-publish-date')
_SS_META_TAG = re.compile(r'<meta\b[^>]*>', re.I)
_SS_ATTR = re.compile(r'([\w:.\-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.S)
_SS_JSONLD = re.compile(r'"datePublished"\s*:\s*"([^"]{6,40})"')
_SS_TIME_TAG = re.compile(r'<time\b[^>]*\bdatetime\s*=\s*["\']([^"\']{6,40})["\']', re.I)
_SS_MONTHS = {m: i + 1 for i, m in enumerate(('jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                               'jul', 'aug', 'sep', 'oct', 'nov', 'dec'))}

def _ss_valid(y, mo, dy):
    """合理日期（近 6 年、不晚於執行日 +1 天）才採用；否則 None。"""
    from datetime import date
    try:
        d = date(int(y), int(mo), int(dy))
    except (ValueError, TypeError):
        return None
    today = NOW.date()
    if d.year < today.year - 6 or (d - today).days > 1:
        return None
    return d

def _ss_parse_date(s):
    """頁面／feed 日期字串 → date；支援 ISO、RFC 2822、日/月/年（僅不歧義時）、Month D, YYYY、D Month YYYY、YYYYMMDD。"""
    if not s:
        return None
    s = str(s).strip()
    m = re.match(r'((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})', s)
    if m:
        # ISO 帶時區：換算成台北日期；不帶時區直接取日期
        if re.search(r'T\d', s):
            try:
                dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
                if dt.tzinfo is not None:
                    dt = dt.astimezone(TW)
                return _ss_valid(dt.year, dt.month, dt.day)
            except Exception:
                pass
        return _ss_valid(m.group(1), m.group(2), m.group(3))
    m = re.match(r'(\d{1,2})[/.](\d{1,2})[/.]((?:19|20)\d{2})', s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12 >= b:
            return _ss_valid(m.group(3), b, a)
        if b > 12 >= a:
            return _ss_valid(m.group(3), a, b)
        return None   # 01/02/2026 這類日月歧義：視為未知，不猜
    m = re.match(r'((?:19|20)\d{2})[/.](\d{1,2})[/.](\d{1,2})', s)
    if m:
        return _ss_valid(m.group(1), m.group(2), m.group(3))
    m = re.match(r'((?:19|20)\d{2})(\d{2})(\d{2})(?:\D|$)', s)
    if m:
        return _ss_valid(m.group(1), m.group(2), m.group(3))
    m = re.search(r'\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b', s)
    if m and m.group(1)[:3].lower() in _SS_MONTHS:
        return _ss_valid(m.group(3), _SS_MONTHS[m.group(1)[:3].lower()], m.group(2))
    m = re.search(r'\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+((?:19|20)\d{2})\b', s)
    if m and m.group(2)[:3].lower() in _SS_MONTHS:
        return _ss_valid(m.group(3), _SS_MONTHS[m.group(2)[:3].lower()], m.group(1))
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone(TW)
        return _ss_valid(dt.year, dt.month, dt.day)
    except Exception:
        return None

def extract_page_pub_date(html):
    """頁面 HTML → (date, how)；how＝'meta'／'jsonld'／'time'。找不到回 (None, '')。只看前 400KB。"""
    head = (html or '')[:400_000]
    try:
        found = {}
        for tag in _SS_META_TAG.findall(head):
            attrs = {}
            for k, v1, v2 in _SS_ATTR.findall(tag):
                attrs[k.lower()] = v1 if v1 else v2
            key = (attrs.get('property') or attrs.get('name') or attrs.get('itemprop') or '').strip().lower()
            if key in _SS_META_KEYS and key not in found:
                d = _ss_parse_date(attrs.get('content') or attrs.get('datetime') or '')
                if d:
                    found[key] = d
        for k in _SS_META_KEYS:
            if k in found:
                return found[k], 'meta'
        # 12-01 審查：頁面可能有多個 JSON-LD（相關文章、影片物件），取最新的 datePublished，
        # 避免抓到別篇舊文日期而誤刪（寧可漏擋不誤刪）
        _jd = [d for d in (_ss_parse_date(x) for x in _SS_JSONLD.findall(head)) if d]
        if _jd:
            return max(_jd), 'jsonld'
        m = _SS_TIME_TAG.search(head)
        if m:
            d = _ss_parse_date(m.group(1))
            if d:
                return d, 'time'
    except Exception:
        pass
    return None, ''

def url_pub_date(url):
    """網址內日期：/2026/11/30/、2026-11-30、a20261130（8 碼）、/2026/11/（只有年月取月底，保守）。"""
    from datetime import date
    import calendar
    try:
        from urllib.parse import urlparse
        p = urlparse(url or '')
        path = p.path + ('?' + p.query if p.query else '')
    except Exception:
        return None
    m = re.search(r'(?<!\d)((?:19|20)\d{2})[/\-_](\d{1,2})[/\-_](\d{1,2})(?!\d)', path)
    if m:
        d = _ss_valid(m.group(1), m.group(2), m.group(3))
        if d:
            return d
    m = re.search(r'(?<!\d)((?:19|20)\d{2})(\d{2})(\d{2})(?!\d)', path)
    if m and int(m.group(1)) >= NOW.year - 5:
        d = _ss_valid(m.group(1), m.group(2), m.group(3))
        if d:
            return d
    m = re.search(r'/((?:19|20)\d{2})/(\d{1,2})/', path)
    if m:
        try:
            y, mo = int(m.group(1)), int(m.group(2))
            last = calendar.monthrange(y, mo)[1]
            d = _ss_valid(y, mo, last)
            if d is None and 1 <= mo <= 12 and y == NOW.year:
                d = _ss_valid(y, mo, NOW.day if mo == NOW.month else 1)
            return d
        except Exception:
            return None
    return None

def _ss_record_page(html, *urls):
    """_fetch_article_text_raw 抓到頁面時順手記下頁面發布日（任何錯誤吞掉）。"""
    try:
        for u in urls:
            if u:
                _PAGE_FETCHED.add(_norm_url(u))
        d, how = extract_page_pub_date(html)
        if d:
            for u in urls:
                if u:
                    _PAGE_DATES[_norm_url(u)] = (d, how)
    except Exception:
        pass

def source_pub_date(url, feed_date=None):
    """來源發布日 (date, how)。優先序：頁面 meta／JSON-LD → 網址日期 → feed 日期（RSS／GN／DDG，或傳入的 feed_date）
    → 頁面 <time>。全部拿不到回 (None, '')。"""
    if not url:
        return None, ''
    k = _norm_url(url)
    page = _PAGE_DATES.get(k)
    if page and page[1] in ('meta', 'jsonld'):
        return page
    ud = url_pub_date(url)
    if ud:
        return ud, 'url'
    fd = feed_date or _PUB_DATES.get(k) or _FEED_DATE_ALIAS.get(k)
    if fd:
        return fd, 'feed'
    if page:
        return page
    return None, ''

def source_is_stale(d):
    """發布日距執行日（台北）超過 STALE_SOURCE_DAYS 天；閘門關閉或日期未知回 False。"""
    if STALE_SOURCE_DAYS <= 0 or d is None:
        return False
    return (NOW.date() - d).days > STALE_SOURCE_DAYS

def _ss_stats():
    return RUN_STATS.setdefault('stale_source', {
        'days': STALE_SOURCE_DAYS, 'checked': 0, 'removed': 0, 'unknown_original': 0, 'fetched_for_date': 0,
        'alt_rejected_stale': 0, 'alt_rejected_unknown': 0, 'by_how': {},
        'samples': [], 'unknown_samples': [], 'body_old_date': 0, 'body_old_samples': []})

def _ss_sample(key, title, url, d, how, path, note=''):
    try:
        st = _ss_stats()
        lst = st.setdefault(key, [])
        if len(lst) < STALE_SAMPLE_MAX:
            lst.append({'title': (title or '')[:200], 'host': _host_of(url), 'date': d.isoformat() if d else '',
                        'how': how, 'path': path or '?', 'note': (note or '')[:200]})
    except Exception:
        pass

def stale_alt_reject(cand_url, real_url, title, state, stage):
    """替代來源新鮮度：日期過舊或未知 → True（拒絕，嚴格）；閘門關閉回 False。"""
    if STALE_SOURCE_DAYS <= 0:
        return False
    try:
        feed = (state.get('cand_dates') or {}).get(_norm_url(cand_url)) if cand_url else None
        d, how = source_pub_date(real_url, feed)
        path = 'alt_' + (stage or '?')
        st = _ss_stats()
        if d is None:
            st['alt_rejected_unknown'] += 1
            _ss_sample('samples', title, real_url, None, '', path, '替代來源日期未知，拒絕')
            return True
        if source_is_stale(d):
            st['alt_rejected_stale'] += 1
            _ss_sample('samples', title, real_url, d, how, path, '替代來源過舊，拒絕')
            return True
        _SRC_PATH.setdefault(_norm_url(real_url), path)
        return False
    except Exception as e:
        print(f"  ⚠ 替代來源新鮮度判定失敗（視為日期未知，拒絕）：{e}")
        return True

def _ss_body_old_dates(text):
    """內文寫出的明確過去日期（X月Y日／Month D），距執行日超過 STALE_SOURCE_DAYS 天者；只做記錄。"""
    from datetime import date
    out = []
    today = NOW.date()
    t = (text or '').translate(_NG_FW)
    hits = [(m.group(1), int(m.group(2)), int(m.group(3)), m.group(0)) for m in _FD_ZH_DATE.finditer(t)]
    for m in _FD_EN_DATE.finditer(text or ''):
        try:
            hits.append((m.group(3), _FA_MONTHS.index(m.group(1)[:3].lower()) + 1, int(m.group(2)), m.group(0)))
        except ValueError:
            pass
    for y, mo, dy, raw in hits:
        try:
            d = date(int(y) if y else today.year, mo, dy)
        except ValueError:
            continue
        if not y and d > today:
            continue   # 沒寫年份且晚於今天：可能指明年或去年，不判
        if (today - d).days > STALE_SOURCE_DAYS:
            out.append(raw.strip())
    return out

def stale_source_gate(data, news_by_cat=None):
    """卡片來源發布日距執行日超過 STALE_SOURCE_DAYS 天 → 移除（分類空了補佔位卡）。
    日期未知：補抓頁面（上限 STALE_GATE_FETCH_MAX，Google News 未解碼網址不抓）；仍未知沿用現行（保留、記錄）。
    內文寫出的過去日期只記錄不刪。"""
    if STALE_SOURCE_DAYS <= 0:
        RUN_STATS['stale_source'] = {'days': 0, 'disabled': True}
        return None
    st = _ss_stats()
    fetch_left = STALE_GATE_FETCH_MAX
    for sec in ('hw', 'corp', 'app'):
        removals = []
        for item in data.get(sec, []) or []:
            if not isinstance(item, dict) or _is_placeholder(item):
                continue
            try:
                title = item.get('title') or ''
                url = item.get('source') if isinstance(item.get('source'), str) else ''
                url = (url or '').strip() or (_ORIG_SOURCES.get(id(item)) or '').strip()
                if not re.match(r'https?://', url, re.I):
                    continue
                st['checked'] += 1
                path = _SRC_PATH.get(_norm_url(url), '')
                d, how = source_pub_date(url)
                if (d is None or how in ('feed', 'time')) and _norm_url(url) not in _PAGE_FETCHED \
                        and fetch_left > 0 and not is_gnews_url(url):
                    # 頁面日期最可信（DDG 日期常是相對時間換算），沒抓過頁面就補抓一次
                    fetch_left -= 1
                    st['fetched_for_date'] += 1
                    try:
                        _fetch_article_text_raw(url, 200, 6)
                    except Exception:
                        pass
                    d, how = source_pub_date(url)
                bodies = ' '.join(x for x in (item.get('body'), item.get('impact'), item.get('insight'))
                                  if isinstance(x, str))
                olds = _ss_body_old_dates(bodies)
                if olds:
                    st['body_old_date'] += 1
                    _ss_sample('body_old_samples', title, url, d, how, path, '內文過去日期：' + '、'.join(olds[:3]))
                if d is None:
                    st['unknown_original'] += 1
                    _ss_sample('unknown_samples', title, url, None, '', path)
                    continue
                st['by_how'][how] = st['by_how'].get(how, 0) + 1
                if source_is_stale(d):
                    removals.append(item)
                    st['removed'] += 1
                    age = (NOW.date() - d).days
                    reason = f"來源發布日 {d.isoformat()}（{how}）距執行日 {DATE_STR} 已 {age} 天：{_host_of(url)}"
                    _gate_reason_set('stale_source_gate', title, reason)
                    _ss_sample('samples', title, url, d, how, path or 'original', '原始來源過舊，移除')
                    print(f"  🗓 來源新鮮度閘門[{sec}] 移除：{title[:30]}｜{reason[:80]}")
            except Exception as e:
                print(f"  ⚠ 來源新鮮度閘門單張處理失敗（略過該張）：{e}")
        if removals:
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
    return st

def _would_send_entries(entries, cat):
    """試算這一桶目前會送進 LLM 的條目（依送出順序）：三分類都走 _fit_news_context 裝箱（11-17 corp 也改 pack）。
    用分類原始預算（make_prompt 之後可能再縮減，屬超集合）。"""
    budget = _category_char_budget(cat)
    out = []
    _fit_news_context('\n\n'.join(entries), cat, budget, sent_out=out)
    return out

def enrich_with_full_text(buckets, max_fetch=12):
    """三分類輪流分配全文抓取名額（round-robin：hw桶第1篇→corp桶第1篇→app桶第1篇→hw桶第2篇…），
    取代舊版「單一素材池、先到先贏」（hw 類新聞源強勢佔滿、app 類永遠擠不進）。
    只對高信號候選（有 SOURCE_URL 且命中 HIGH_SIGNAL_PAT）抓取真實內文取代薄摘要；
    同一 URL 若重複出現於多桶（一篇文章可同時進多桶），只實際抓取一次並快取結果，
    避免重複網路請求。成功抓到內文的條目移到該桶最前面，確保後續預算截斷時
    優先保留高密度素材（沿用舊版行為；hw/app 的全文佔比上限見 _fit_news_context）。
    11-16：Google News 連結先解碼成原網址再抓（gnews_decode_limited），成功即把 SOURCE_URL
    換成原網址；抓回的文字須通過 text_matches_title。全文失敗（解碼失敗、原站 401/403、
    內文無效）的候選，以及 RSS 描述只有標題的摘要候選，素材行標 [HEADLINE_ONLY]。"""
    cats = ['hw', 'corp', 'app']
    lists = {c: list(buckets.get(c, [])) for c in cats}
    eligible = {c: [i for i, s in enumerate(lists[c])
                    if 'SOURCE_URL:' in s and HIGH_SIGNAL_PAT.search(s)] for c in cats}
    cursor = {c: 0 for c in cats}
    enriched_idx = {c: set() for c in cats}
    failed_idx = {c: set() for c in cats}
    cache = {}
    teasers = {}   # 12-08：{原網址: (預告句, 理由)}
    url_map = {}
    decode_state = {'attempted': 0, 'ok': 0, 'failed': 0, 'rate_limited': False,
                    'skipped': 0, 'skipped_cap': 0, 'backoff_count': 0, 'backoff_wait_sec': 0}
    fail_reasons = {}
    fetched = 0
    attempted = {c: set() for c in cats}

    def _process(c, i):
        """對 lists[c][i] 解碼（Google News）＋抓全文；成功換成全文格式。回傳是否抓到全文。"""
        attempted[c].add(i)
        s = lists[c][i]
        m = re.search(r'SOURCE_URL:(\S+)', s)
        url = m.group(1) if m else None
        if url not in cache:
            fetch_url = url
            reason = ''
            if url and is_gnews_url(url):
                dec = gnews_decode_limited(url, decode_state)
                if dec:
                    url_map[url] = dec
                    fetch_url = dec
                else:
                    fetch_url = None
                    reason = 'decode_failed'
            text = None
            if fetch_url:
                text = fetch_article_text(fetch_url, title=_entry_title(s))
                if not text:
                    reason = _FETCH_STATE.get('last_reason') or 'invalid_text'
                    if reason == 'paywall_teaser' and PAYWALL_TEASER_GATE:
                        teasers[url] = (_FETCH_STATE.get('last_teaser') or '',
                                        _FETCH_STATE.get('last_teaser_why') or '')
                        try:
                            st = _tt_stats()
                            st['paywall_teaser_downgraded'] += 1
                            if len(st['paywall_items']) < 20:
                                st['paywall_items'].append({'url': fetch_url, 'title': _entry_title(s)[:80],
                                                            'why': teasers[url][1], 'teaser_len': len(teasers[url][0])})
                        except Exception as e:
                            print(f"  ⚠ 預告句統計失敗（不影響資料生成）：{e}")
            cache[url] = text
            if not text:
                fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
        text = cache[url]
        new_url = url_map.get(url, url)
        if not text and url in teasers:
            # 12-08 PAYWALL_TEASER_GATE：預告句不算全文；比 RSS 描述長才換成描述（素材因此是 desc_only）
            try:
                teaser, why = teasers[url]
                st = _tt_stats()
                if teaser and len(teaser) > len(_entry_desc(s)):
                    _remember_rss_desc(s, url, new_url)   # 原 RSS 描述仍接在素材後面供閘門比對
                    _TEASER_URLS.update({_norm_url(url), _norm_url(new_url)})
                    head = s.split(' — ', 1)[0].split(' | SOURCE_URL:', 1)[0]
                    lists[c][i] = f"{head} — {teaser} | SOURCE_URL:{new_url}"
                    st['teaser_as_desc'] = st.get('teaser_as_desc', 0) + 1
            except Exception as e:
                print(f"  ⚠ 預告句改描述失敗（沿用 RSS 描述）：{e}")
        try:   # 12-08：RSS 描述殘詞記在 GN 網址下，解碼後網址也掛一份（卡片 source 用解碼後網址）
            if new_url != url and _norm_url(url) in _TRUNC_STUBS:
                _TRUNC_STUBS.setdefault(_norm_url(new_url), _TRUNC_STUBS[_norm_url(url)])
        except Exception:
            pass
        try:   # 12-01：GN 解碼後網址沿用 GN pubDate（只給來源新鮮度閘門用，不寫 _PUB_DATES）
            if new_url != url and _norm_url(url) in _PUB_DATES:
                _FEED_DATE_ALIAS.setdefault(_norm_url(new_url), _PUB_DATES[_norm_url(url)])
                _SRC_PATH.setdefault(_norm_url(new_url), _SRC_PATH.get(_norm_url(url), 'gnews'))
        except Exception:
            pass
        if text:
            head = s.split(' — ', 1)[0].split(' | SOURCE_URL:', 1)[0]
            _remember_rss_desc(s, url, new_url)
            # SOURCE_URL 緊接標題之後，不放在長內文最後面——內文拉長到 1100 字後，
            # LLM 常常讀到文末前就已經寫完 JSON，導致 source 欄位留空或抓錯
            lists[c][i] = f"{head} | SOURCE_URL:{new_url} — {text}"
            enriched_idx[c].add(i)
            return True
        failed_idx[c].add(i)
        return False

    # 11-16 C：先處理「實際會送進 LLM」的 Google News 候選（依送出順序、三分類輪流），
    # 解碼上限、間隔、429 熔斷仍由 gnews_decode_limited 控制；成功的全文計入 max_fetch
    sent_gn = {c: [] for c in cats}
    for c in cats:
        try:
            for e in _would_send_entries(lists[c], c):
                i = lists[c].index(e)
                mm = re.search(r'SOURCE_URL:(\S+)', e)
                if mm and is_gnews_url(mm.group(1)) and i not in sent_gn[c]:
                    sent_gn[c].append(i)
        except Exception as e:
            print(f"  ⚠ 送出候選試算失敗（{c}，略過優先解碼）：{e}")
    gn_order = []
    for k in range(max([len(v) for v in sent_gn.values()] + [0])):
        for c in cats:
            if k < len(sent_gn[c]):
                gn_order.append((c, sent_gn[c][k]))
    for c, i in gn_order:
        if fetched >= max_fetch:
            break
        if decode_state.get('rate_limited') or decode_state.get('attempted', 0) >= GNEWS_DECODE_MAX:
            break
        if _process(c, i):
            fetched += 1

    active = True
    while fetched < max_fetch and active:
        active = False
        for c in cats:
            if fetched >= max_fetch:
                break
            elist = eligible[c]
            if cursor[c] >= len(elist):
                continue
            active = True
            i = elist[cursor[c]]
            cursor[c] += 1
            if i in attempted[c]:
                continue
            if _process(c, i):
                fetched += 1
    ho = {'fetch_failed': 0, 'thin_summary': 0, 'fetch_failed_desc_kept': 0}
    for c in cats:
        for i, s in enumerate(lists[c]):
            if i in enriched_idx[c]:
                continue
            m = re.search(r'SOURCE_URL:(\S+)', s)
            if m and m.group(1) in url_map:
                s = _replace_source_url(s, url_map[m.group(1)])
            # 11-16 審查：全文抓取失敗但 RSS 描述本身有足夠新資訊（非 Google News「標題＋媒體名」）時不標，
            # 描述照常當素材；只有描述不足才標 HEADLINE_ONLY
            if summary_is_headline_only(_entry_title(s), _entry_desc(s)):
                s = mark_headline_only(s)
                if i in failed_idx[c]:
                    ho['fetch_failed'] += 1
                else:
                    ho['thin_summary'] += 1
            elif i in failed_idx[c]:
                ho['fetch_failed_desc_kept'] += 1
            lists[c][i] = s
    for c in cats:
        front = [lists[c][i] for i in range(len(lists[c])) if i in enriched_idx[c]]
        rest  = [lists[c][i] for i in range(len(lists[c])) if i not in enriched_idx[c]]
        lists[c] = front + rest
    if fetched:
        print(f"  → 已抓取 {fetched} 篇完整內文取代薄摘要（三分類輪流分配，非先到先贏）")
    rl_note = '（連續 429 已停止）' if decode_state['rate_limited'] else ''
    if decode_state.get('backoff_count'):
        rl_note += f"（429 退避 {decode_state['backoff_count']} 次、共等 {decode_state['backoff_wait_sec']} 秒）"
    print(f"  → Google News 解碼：嘗試 {decode_state['attempted']}、成功 {decode_state['ok']}{rl_note}；"
          f"標記 HEADLINE_ONLY：全文失敗 {ho['fetch_failed']} 條、描述只有標題 {ho['thin_summary']} 條")
    try:
        RUN_STATS['enriched'] = fetched
        RUN_STATS['gnews_decode'] = {k: v for k, v in decode_state.items() if not k.startswith('_')}
        RUN_STATS['headline_only'] = dict(ho, fail_reasons=fail_reasons)
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（enrich_with_full_text，不影響資料生成）：{e}")
    return lists

def _title_tokens(text):
    """混合 tokenizer：CJK bigram + 英文單詞（len>2），解決中文無空格的詞切分問題"""
    cjk = re.sub(r'[^一-鿿]', '', text)
    bigrams = set(cjk[i:i+2] for i in range(len(cjk) - 1))
    eng = set(w for w in re.sub(r'[^\w]', ' ', text).lower().split()
              if len(w) > 2 and not re.search(r'[一-鿿]', w))
    return bigrams | eng

def _norm_url(url):
    """URL 最小正規化：去尾端斜線、去 utm_* query 參數"""
    url = (url or '').strip()
    if '?' in url:
        base, _, query = url.partition('?')
        kept = [p for p in query.split('&') if p and not p.lower().startswith('utm_')]
        url = base + ('?' + '&'.join(kept) if kept else '')
    return url.rstrip('/')

_SOURCE_URL_PAT = re.compile(r'SOURCE_URL:(\S+)')

def filter_recent(snippets, recent_titles, recent_urls=None):
    """過濾與近日已報道標題高度重疊、或來源網址與近日完全相同的新聞摘要
    （code-level 去重，不依賴 LLM 指令；使用者拍板：同一篇文章只分析一次）"""
    if not recent_titles and not recent_urls:
        return snippets
    recent_norm = [_title_tokens(rt) for rt in (recent_titles or [])]
    recent_urls = recent_urls or set()
    filtered, dropped_t, dropped_u = [], 0, 0
    for s in snippets:
        # URL 完全比對（正規化後）：同一篇文章不管標題怎麼改寫都會被丟棄
        m = _SOURCE_URL_PAT.search(s)
        if m and _norm_url(m.group(1)) in recent_urls:
            dropped_u += 1
            continue
        dash = s.find(' — ')
        bracket = s.find(']')
        title_part = s[bracket+1:dash if dash > 0 else bracket+80].strip()
        tokens = _title_tokens(title_part)
        # ≥3 個 bigram/英文詞重疊才視為重複（CJK bigram 比單詞更精準）
        is_dup = any(len(tokens & rn) >= 3 for rn in recent_norm) if tokens else False
        if is_dup:
            dropped_t += 1
        else:
            filtered.append(s)
    if dropped_t or dropped_u:
        print(f"  → 預過濾舊新聞 {dropped_t} 條（標題重疊）+ {dropped_u} 條（來源網址相同）")
    return filtered


def fetch_news(recent_titles=None, recent_urls=None):
    """回傳 {'hw':str,'corp':str,'app':str} 三分類各自的新聞素材文字（一分類一次 LLM 呼叫架構）。
    每篇文章先分流到 hw/corp/app 桶（可同時進多桶），全文抓取名額三分類輪流分配，
    取代舊版「單一素材池、先到先贏、3500 字硬砍」造成 app 類永遠擠不進的結構性瓶頸。"""
    print("  → RSS feeds...")
    rss = fetch_rss()
    print(f"  → RSS 取得 {len(rss)} 條")
    print("  → DuckDuckGo...")
    ddg = fetch_ddg()
    print(f"  → DDG 取得 {len(ddg)} 條")
    all_news = rss + ddg
    # Deduplicate by title（去掉 [label] 前綴再比對，同一文章因 section 不同不視為兩條）
    seen, unique = set(), []
    for s in all_news:
        body = re.sub(r'^\[[^\]]+\]\s*', '', s)
        key = re.sub(r'[^\w\s]', '', body[:80]).lower().strip()
        if key not in seen:
            seen.add(key)
            unique.append(s)
    print(f"  → 去重後 {len(unique)} 條")
    # code-level 預過濾：移除與近三日標題高度重疊、或來源網址相同的摘要
    if recent_titles or recent_urls:
        unique = filter_recent(unique, recent_titles, recent_urls)
        print(f"  → 預過濾後剩 {len(unique)} 條")
    try:
        RUN_STATS['after_dedup'] = len(unique)
        for _s in unique:
            _funnel_add('candidates', _snippet_source_key(_s))
        RUN_STATS['ddg'] = len(ddg)  # 11-24：feeds 只計 RSS，前端漏斗「掃描」須加上 DDG，否則會小於去重後篇數
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（fetch_news/after_dedup，不影響資料生成）：{e}")
    # 分類分流：一篇文章可同時進多桶，三桶都沒命中的進素材最少的桶
    buckets = route_snippets(unique)
    # 對高信號候選抓取完整內文取代薄摘要，三分類輪流分配名額（不再先到先贏）
    try:
        buckets = enrich_with_full_text(buckets, max_fetch=12)
    except Exception as e:
        # 11-16：全文抓取／GN 解碼任何例外都退回 RSS 摘要，不中斷管線
        print(f"  ⚠ 全文抓取失敗，改用 RSS 摘要（不影響資料生成）：{e}")
    return {cat: "\n\n".join(buckets[cat]) for cat in ['hw', 'corp', 'app']}


def get_recent_titles(history, days=3, max_titles=30):
    """取得近 N 天所有標題（含 noise）用於跨日去重；排除今日自身。
    同一篇文章只分析一次，冷熱以第一次判定為準，noise 也需列入 NO-REPEAT
    避免已判 noise 的新聞隔天原樣重現後被重新判成 core/opp。"""
    titles = []
    count = 0
    for entry in history:
        if entry.get('date') == DATE_STR:
            continue  # 跳過今日，防止自我封鎖
        if count >= days:
            break
        count += 1
        for section in ['hw', 'corp', 'app']:
            for item in entry.get(section, []):
                t = item.get('title', '').strip()
                if t:
                    titles.append(t)
    return titles[:max_titles]

def get_recent_urls(history, days=3):
    """取得近 N 天所有條目的來源網址（含 noise、正規化後）用於 URL 完全比對去重；排除今日自身"""
    urls = set()
    count = 0
    for entry in history:
        if entry.get('date') == DATE_STR:
            continue  # 跳過今日，防止自我封鎖
        if count >= days:
            break
        count += 1
        for section in ['hw', 'corp', 'app']:
            for item in entry.get(section, []):
                u = _norm_url(item.get('source', ''))
                if u:
                    urls.add(u)
        for oh in entry.get('other_headlines') or []:   # 12-07 B：其他標題清單的網址也不重複
            u = _norm_url(oh.get('source', '')) if isinstance(oh, dict) else ''
            if u:
                urls.add(u)
    return urls

def get_recent_items(history, days=3, max_items=30):
    """取得近 N 天非佔位卡條目的 title+body（排除今日自身），供語意層跨日
    去重／新鮮度判斷用。get_recent_titles 只給標題，字面改寫就比不出來，
    這裡多帶 body 讓 LLM 判斷『是否為同一真實世界事件』而非比對字面。"""
    items = []
    count = 0
    for entry in history:
        if entry.get('date') == DATE_STR:
            continue  # 跳過今日，防止自我封鎖
        if count >= days:
            break
        count += 1
        for section in ['hw', 'corp', 'app']:
            for item in entry.get(section, []):
                if _is_placeholder(item):
                    continue
                title = item.get('title', '').strip()
                if not title:
                    continue
                items.append({'title': title, 'body': item.get('body', '')[:200]})
    return items[:max_items]

def load_notes():
    """讀取每日筆記：優先用當日 Gist 快照 notes_backup.json，退回舊 notes.json"""
    for path in ('data/notes_backup.json', 'data/notes.json'):
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                return json.load(f)
    return {}

def snapshot_notes_backup():
    """每日快照：從 Gist 抓 notes.json 寫入 data/notes_backup.json（config 缺失則靜默跳過）"""
    if DRY_RUN:
        print("  → DRY_RUN：不寫 data/notes_backup.json")
        return
    cfg_path = 'data/notes_config.json'
    if not os.path.exists(cfg_path):
        return
    try:
        with open(cfg_path, encoding='utf-8') as f:
            gist_id = json.load(f).get('gist_id')
        if not gist_id:
            return
        url = f"https://gist.githubusercontent.com/resolutetinging/{gist_id}/raw/notes.json"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as r:
            content = r.read().decode('utf-8')
        json.loads(content)  # 確認 JSON 合法再落地
        os.makedirs('data', exist_ok=True)
        with open('data/notes_backup.json', 'w', encoding='utf-8') as f:
            f.write(content)
        print("  → 筆記快照已更新 data/notes_backup.json")
    except Exception as e:
        print(f"  → 筆記快照失敗（略過）：{e}")

# ══════════════════════════════════════════════════════════════════
#  2. PROMPT
# ══════════════════════════════════════════════════════════════════
CATEGORY_DESC = {
    'hw':   "hw: AI infrastructure supply chain signals — capacity commitments (CoWoS/HBM/OSAT/fab), strategic supplier decisions, export controls that shift production geography; prioritize financial/strategic signals over technical specifications; NOT GPU architecture analysis, chip benchmark comparisons, or speculative roadmap commentary",
    'corp': "corp (巨頭角力 — 80/20 選材原則): roughly 80% of items should be moves by globally dominant incumbents (AWS/Amazon, Microsoft/Azure, Google/Alphabet, Meta, Apple, NVIDIA, OpenAI, Anthropic, Oracle, xAI, Tesla, Alibaba, Tencent, ByteDance, Samsung, TSMC, Broadcom, AMD, Intel, SoftBank, CoreWeave) — CSP CapEx, major enterprise AI contracts, vertical-sector deployments, acquisitions, mega-round financing, model commercialization milestones that show where AI is being adopted at scale; the remaining roughly 20% may cover emerging/challenger companies whose moves could realistically shift market share away from those incumbents; a small regional data-center story with no major player involved, under 100MW, or a project that was rejected/abandoned should be rated noise (or simply not selected) unless it carries clear strategic significance; NOT stock prices; LAYER COVERAGE: when the material allows, pick at least one item from each layer — (a) supply chain (foundry, memory, packaging, components, shortages, supplier deals), (b) CapEx & infrastructure (data centers, power, compute/cloud contracts, capex guidance), (c) policy & regulation (export controls, tariffs, antitrust, government actions); never force a layer without concrete material; startup funding rounds with no dominant player involved are lowest priority",
    'app':  "app: real-world AI application advances — deployed products and services across any industry (healthcare, finance, manufacturing, legal, creative, education, logistics), measurable commercial traction, new business models enabled by AI; prefer concrete launched products over research-stage announcements",
}

# 一分類一次呼叫架構下，weekly_summary 拆成三段，各分類只負責自己那一行，
# main 流程合併三次呼叫結果時用 \n 接回原本的多行格式；
# 「下週看點」放在 corp（CSP/CapEx 視角最貼近總體展望）、
# 「用戶洞察」放在 app（三次呼叫中順序最後，象徵彙整收尾）。
# 11-16：weekly_rule 舊版要求「每點一行」與這裡 hw「一句」互相矛盾，HW 段出現字面「\n」。
# 統一：HW／APP 各一句；CORP 一句＋下週看點一句（用戶洞察行只在有筆記時附加於 app）。
CATEGORY_WEEKLY_TEMPLATE = {
    'hw':   'HW：[半導體本週最重要的一句摘要]',
    'corp': 'CORP：[CSP/CapEx本週一句摘要]\\n下週看點：[下週最值得追蹤的一個指標或事件，一句]',
    'app':  'APP：[新興AI本週一句摘要]',
}
CATEGORY_WEEKLY_RULE = {
    'hw':   'exactly ONE line: "HW：" followed by exactly one sentence ending with 。 — no line breaks, no second sentence',
    'corp': 'exactly TWO lines separated by a single \\n: line 1 "CORP：" + one sentence ending with 。; '
            'line 2 "下週看點：" + one sentence ending with 。 — no other lines',
    'app':  'exactly ONE line: "APP：" followed by exactly one sentence ending with 。 — no line breaks, no second sentence',
}
WEEKLY_RULE_NOTES_SUFFIX = ('; because user notes are provided, add exactly one more line after a single \\n: '
                            '"用戶洞察：" + one sentence ending with 。')

# ── 原文忠實規則（11-16）：稽核發現有原文仍寫錯的 8 則都屬下列型態；分類主呼叫、補深重寫、
# LLM 查核關卡共用同一段文字，避免三處規則漂移。
def person_name_rule_text():
    pairs = ', '.join(f"{en}→{zh}" for en, zh in PERSON_NAME_ZH.items())
    return ("- PERSON NAMES: keep each person's name in the source's English spelling; only this fixed table may be "
            "written in Chinese: " + pairs + "; never translate or transliterate any other name")

# 11-16 精簡版：分類主呼叫的 corp prompt 實測已達 5.8K tokens，規則以最短措辭加入，避免逼近 TPM 8K
SOURCE_FIDELITY_RULES = (
    "- SOURCE FIDELITY (facts): each of these must come from the same source entry, else leave it out — "
    "a person's title and employer; the period (single quarter vs. nine-month/YTD cumulative vs. full year; "
    "actual vs. forecast, and the forecast year); the metric (revenue vs. operating profit vs. adjusted operating "
    "profit vs. net income; projection vs. reported); qualifiers (up to→最多, at least→至少, about→約; never write "
    "超過 for up to); attribution (a headline's or author's words are never a person's quote); scope (global vs. "
    "one country, multi-year plan vs. one deadline)\n"
    # 11-17 C：首日稽核（某模型的 prompt processing 約三天寫成整個 GPU 上線約三天、cannot maintain 寫成將失去）
    "- SOURCE FIDELITY (scope/strength/attribution): never widen scope (one part, step or model never becomes "
    "the whole system/product/company/industry); keep modal strength (cannot maintain→無法維持 not 將失去; may/could→可能 not will); "
    "keep that attribution when the source gives a person's or company's claim or words to a specific audience "
    "(據 X 表示／X 向投資人表示)\n"
)

def system_fidelity_text():
    """system 訊息用的原文忠實鐵律（繁中精簡版），與 SOURCE_FIDELITY_RULES 同一精神。"""
    return (
        "【原文忠實】職稱與所屬機構、時間範圍、指標種類、限定語、發言歸屬、地理與對象範圍都必須出自同一則原文，"
        "原文沒寫就不寫。法案／交易的進度（提案或已通過）、金額口徑（交易總值或部分股權）照原文，"
        "Congressman 是聯邦眾議員（原文有 State 限定才寫州議員）。人名保留英文原文，只有對照表內可寫中文。[HEADLINE_ONLY] 素材只能一句改寫標題，最高 opp。"
    )

HEADLINE_ONLY_RULES = (
    "- [HEADLINE_ONLY] ENTRIES have no article text, only a headline: an item from one gets a ONE-sentence body that "
    "only restates the headline (no titles, background, numbers, dates, model numbers, causes it lacks), "
    "impact/insight add no new number or named fact, and rating is at most opp\n"
)

# 11-17 B：只有 RSS 描述的素材（「標題 — 描述 | SOURCE_URL:…」，網址後沒有內文）；程式另以 desc_only 決定性清理
DESC_ONLY_RULES = (
    "- ENTRIES WITH NO TEXT AFTER SOURCE_URL (description only, not [HEADLINE_ONLY]): body at most 2 sentences "
    "using only facts in that description (no added scope, region, comparison or trend), rating at most opp\n"
)

BASE_NEWS_CHAR_BUDGET = 3500
MAX_NEWS_CHAR_BUDGET = 8000
REFERENCE_BUCKET_SIZE = 30  # hw/app 常態bucket大小

def _category_char_budget(category):
    """依當日該分類bucket大小動態調整送進LLM的新聞文字上限，取代原本三類
    統一3500字的寫法。2026-09-14查證：corp類候選常態暴增到94-143條（hw/app
    穩定22-37條），但enrich_with_full_text把最多12篇全文（每篇最多1100字）
    優先塞到news_context最前面，corp只要輪到3-4篇全文就已吃光3500字，其餘
    90幾條候選連LLM都看不到就被截斷丟棄——連續多天冷天的根因在此，跟去重
    邏輯無關。上限8000字是為了不超出Groq免費額度6000 TPM/分鐘（見main()
    註解），實際completion很少用滿max_tokens，仍有安全餘裕。"""
    bucket_sizes = RUN_STATS.get('buckets', {})
    size = bucket_sizes.get(category, REFERENCE_BUCKET_SIZE)
    budget = int(BASE_NEWS_CHAR_BUDGET * (size / REFERENCE_BUCKET_SIZE))
    # 11-09：hw/app 預算改固定 6000 字（舊：3500×bucket/30，實際 3500–4400；corp 公式與 8000 上限不變）。
    # 實測 11-09 本機抓到的真實 bucket：全文條目每條約 1300 字（標題＋網址＋1100 字內文），
    # 摘要條目平均約 390–440 字（Google News 網址很長）。舊預算 3500–4400 字時
    # hw 只看得到前 2–3 條（全是全文），其餘 30 幾條候選全被截掉，LLM 只能回 1 則或佔位卡
    # （10-27 起 llm_items hw/app 幾乎天天＝1）。6000 字搭配 _fit_news_context 的全文縮短
    # 與佔比上限，hw 可看到約 10–12 條不同候選。token 試算：hw/app 6000 字新聞約 1400–1900
    # tokens，整個請求仍小於 corp（8000 字）每天都成功的請求量。不隨 bucket 放大到 8000：
    # hw/app bucket 常態 22–45 條，6000 字已能放進 10–15 條，固定值讓 TPM 最壞情況可預估。
    if category in ('hw', 'app'):
        return HW_APP_NEWS_CHAR_BUDGET
    return max(BASE_NEWS_CHAR_BUDGET, min(MAX_NEWS_CHAR_BUDGET, budget))

HW_APP_NEWS_CHAR_BUDGET = 6000
# hw/app 素材分配（11-09）：全文條目在 prompt 內只放前 600 字內文（約 100 個英文詞，
# 通常就是導言段＋第一個具體數字段），且全文條目合計不超過預算的一半，
# 另一半留給摘要候選；否則 3–4 篇全文就吃光預算、LLM 永遠只看到 3 個事件。
# 只影響「送進 prompt 的那份文字」：fact_audit／補深用的 news_by_cat 仍是完整全文。
PROMPT_FULLTEXT_CHARS = 600
PROMPT_FULLTEXT_SHARE = 0.5
# corp（11-17）：舊 slice 模式下 3 則全文（每則約 1300 字）就吃光 4871 字預算，109 則候選只送 6 則、
# LLM 回 noise。改走 pack：全文內文同樣只放前 600 字，佔比上限見下（依 1116 三份試跑素材離線重算）。
CORP_PROMPT_FULLTEXT_CHARS = 600
CORP_PROMPT_FULLTEXT_SHARE = 0.3
# corp 全文保底（11-19）：佔比上限綁在「被 TPM 估算壓縮後的預算」上，預算縮到 4113 字時
# 上限只剩 1233 字，一則縮短後的全文（標題＋網址＋600 字內文）約 800 字，7 則全文只送得進 1 則，
# 其餘 6 則延後到摘要之後、摘要已把預算填滿 → 11-19 corp 全文 7→1、多數卡只剩描述。
# 全文是唯一能寫出非 desc_only／headline_only 卡的素材，故保底：佔比上限至少容納前
# CORP_PROMPT_FULLTEXT_MIN 則全文，但不超過預算 CORP_PROMPT_FULLTEXT_MAX_SHARE（留 ≥40% 給摘要候選，
# 維持 11-17 擴大送出候選數的目的）。只改裝箱順序，不改總預算，TPM 估算不受影響。
CORP_PROMPT_FULLTEXT_MIN = 3
CORP_PROMPT_FULLTEXT_MAX_SHARE = 0.6
_FULLTEXT_ENTRY_PAT = re.compile(r'SOURCE_URL:\S+ — ')  # 與 _fa_index_materials 同一判準

def _trim_fulltext_entry(entry, max_chars=PROMPT_FULLTEXT_CHARS):
    """全文條目（標題 | SOURCE_URL:… — 內文）只保留前 max_chars 字內文；
    盡量切在句尾（. 。! ?），找不到句尾才硬切並加 …。標題與網址原樣保留。"""
    m = _FULLTEXT_ENTRY_PAT.search(entry)
    if not m:
        return entry
    head, text = entry[:m.end()], entry[m.end():]
    if len(text) <= max_chars:
        return entry
    cut = text[:max_chars]
    ends = [cut.rfind(p) for p in ('. ', '。', '! ', '? ')]
    pos = max(ends)
    if pos >= max_chars * 0.5:
        cut = cut[:pos + 1]
    else:
        cut = cut.rstrip() + '…'
    return head + cut

def _fulltext_params(category):
    """(全文條目內文上限, 全文合計佔預算比例)。11-17：corp 改用 pack 裝箱，參數見 CORP_PROMPT_FULLTEXT_*。"""
    if category in ('hw', 'app'):
        return PROMPT_FULLTEXT_CHARS, PROMPT_FULLTEXT_SHARE
    return CORP_PROMPT_FULLTEXT_CHARS, CORP_PROMPT_FULLTEXT_SHARE

def _fit_news_context(news_context, category, budget, sent_out=None):
    """把分類素材裝進 budget 字內，回傳 (送進 prompt 的文字, 統計 dict)。
    三分類都以「條」為單位裝箱、不從中間切斷條目；全文條目縮短到該分類的全文上限
    （hw/app PROMPT_FULLTEXT_CHARS、corp CORP_PROMPT_FULLTEXT_CHARS）且合計 ≤ budget×佔比，
    超出佔比的全文條目延後到摘要之後、有空間才放。
    11-17：corp 舊行為 news_context[:budget] 讓 3 則 1100 字全文吃光預算（109 則候選只送 6 則），改走同一套裝箱。
    sent_out：可選 list；給了就把實際送出的「原始條目」依序 append 進去（補抓排除、優先解碼試算用）。"""
    entries = [e for e in (news_context or '').split('\n\n') if e.strip()]
    full_total = sum(1 for e in entries if _FULLTEXT_ENTRY_PAT.search(e))
    full_chars, full_share = _fulltext_params(category)
    full_cap = int(budget * full_share)
    if category == 'corp':
        # 11-19 全文保底（見 CORP_PROMPT_FULLTEXT_MIN 註解）
        _first = [_trim_fulltext_entry(e, full_chars) for e in entries if _FULLTEXT_ENTRY_PAT.search(e)]
        _need = sum(len(t) for t in _first[:CORP_PROMPT_FULLTEXT_MIN])
        full_cap = max(full_cap, min(_need, int(budget * CORP_PROMPT_FULLTEXT_MAX_SHARE)))
    chosen, deferred = [], []
    chosen_orig = []
    total, full_used = 0, 0

    def _fits(e):
        return total + len(e) + (2 if chosen else 0) <= budget

    for e in entries:
        if _FULLTEXT_ENTRY_PAT.search(e):
            t = _trim_fulltext_entry(e, full_chars)
            if full_used + len(t) <= full_cap and _fits(t):
                total += len(t) + (2 if chosen else 0)
                full_used += len(t)
                chosen.append((t, True))
                chosen_orig.append(e)
            else:
                deferred.append((t, e))
    for e in entries:
        if _FULLTEXT_ENTRY_PAT.search(e):
            continue
        if _fits(e):
            total += len(e) + (2 if chosen else 0)
            chosen.append((e, False))
            chosen_orig.append(e)
    for t, e in deferred:
        if _fits(t):
            total += len(t) + (2 if chosen else 0)
            chosen.append((t, True))
            chosen_orig.append(e)
    if sent_out is not None:
        sent_out.extend(chosen_orig)
    text = '\n\n'.join(e for e, _ in chosen)
    stats = {'mode': 'pack', 'budget': budget, 'candidates': len(entries),
             'full_text_total': full_total,
             'full_text_sent': sum(1 for _, f in chosen if f),
             'sent': len(chosen), 'partial_cut': 0,
             'chars_sent': len(text), 'dropped': len(entries) - len(chosen)}
    return text, stats

RETRY_MIN_CANDIDATES = 20   # 補抓：該區候選總數下限
RETRY_MIN_REMAINING = 5     # 補抓：第一批之後剩餘候選下限
RETRY_CATEGORIES = ('hw', 'app')


def _has_real_news(items):
    """與前端「真實新聞」一致：有非空 source 且不是佔位卡。"""
    return any((it.get('source') or '').strip() and not _is_placeholder(it)
               for it in (items or []) if isinstance(it, dict))


def retry_bucket_if_empty(cat, result, news_context, recent_titles, avoid_items=None):
    """hw/app 第一次 LLM 無真實新聞且還有未看過的候選時，用下一批再問一次（最多 1 次）。
    回傳 (採用的 result, retry 統計 dict)。任何失敗都保留第一次 result，不拋例外。"""
    st = {'tried': False, 'sent': 0, 'items': 0, 'used': False, 'error': ''}
    if cat not in RETRY_CATEGORIES:
        return result, st
    saved = None
    try:
        if _has_real_news((result or {}).get(cat)):
            return result, st
        entries = [e for e in (news_context or '').split('\n\n') if e.strip()]
        if len(entries) < RETRY_MIN_CANDIDATES:
            return result, st
        first_sent = []
        saved = copy.deepcopy(RUN_STATS.get('news_context', {}).get(cat))
        _fit_news_context(news_context, cat, (RUN_STATS.get('main_call_estimate') or {}).get(cat, {}).get('news_char_budget')
                          or _category_char_budget(cat), sent_out=first_sent)
        sent_set = set(first_sent)
        remaining = [e for e in entries if e not in sent_set]
        if len(remaining) < RETRY_MIN_REMAINING:
            return result, st
        st['tried'] = True
        print(f"  → {cat} 第一批無真實新聞，剩 {len(remaining)} 條未看過，補抓第二批（等 65 秒避開 TPM）...")
        time.sleep(65)
        second_sent = []
        prompt = make_prompt(news_context, cat, recent_titles, avoid_items=avoid_items,
                             exclude_entries=first_sent, sent_out=second_sent)
        st['sent'] = len(second_sent)
        r2 = call_groq(prompt)
        st['items'] = len((r2 or {}).get(cat) or [])
        if _has_real_news((r2 or {}).get(cat)):
            st['used'] = True
            print(f"  → {cat} 補抓成功，採用第二批結果（{st['items']} 則）")
            return r2, st
        print(f"  → {cat} 補抓仍無真實新聞，保留第一次結果")
        return result, st
    except Exception as e:
        st['error'] = str(e)[:200]
        print(f"  ⚠ {cat} 補抓失敗，保留第一次結果（不影響 pipeline）：{e}")
        return result, st
    finally:
        # make_prompt 會覆寫 RUN_STATS['news_context'][cat]；還原成第一批的統計，既有欄位不變
        try:
            if saved is not None:
                RUN_STATS.setdefault('news_context', {})[cat] = saved
        except Exception:
            pass


def build_cross_bucket_block(avoid_items):
    """把同次執行中先產生的分類條目（標題+來源網址）組成追加段落；無條目回傳空字串。"""
    lines = []
    for it in (avoid_items or []):
        title = (it.get('title') or '').strip()[:CROSS_BUCKET_TITLE_CHARS]
        if not title or _is_placeholder(it):
            continue
        src = (it.get('source') or '').strip()
        lines.append("- " + title + (" (" + src + ")" if src else ""))
        if len(lines) >= CROSS_BUCKET_MAX_ITEMS:
            break
    if not lines:
        return ""
    return ("\nALREADY COVERED TODAY IN ANOTHER CATEGORY (hardware): if a candidate news item reports "
            "the same event (same company, same product, same announcement) as any report below, do NOT "
            "output it; a different event is still allowed even from the same company:\n" + "\n".join(lines))

# ── A2：STRICT_SOURCE_PROMPT ──
# 以「對 baseline prompt 做逐字替換」實作，關閉時 prompt 一個字都不動。
# 取捨：舊版「每句必含數字/日期/具名實體」＋「body ≥60 字」會逼素材只有一兩個事實的
# 新聞補寫規格與日期（10-13 Maia 300 TOPS／7 奈米、HomeView 7 吋）。最低字數降到 40，
# 對齊程式閘門 _body_is_low_quality（<40 字才判低品質），不會因此多降評；
# 「至少 1 個具體事實」保留，但必須是原文出現過的。
STRICT_PROMPT_REPLACEMENTS = [
    ("every sentence must contain at least one specific number, date, or named entity from the source AND must state a fact NOT already stated in a previous sentence. HARD MINIMUM BAR: the total body must be at least 60 Traditional Chinese characters long AND must contain at least 1 distinct concrete fact (pick one: specific numbers/quantities, technical specs, monetary amounts, timelines/dates, or place names/locations) PLUS at least 1 clearly named entity (a specific company, institution, or product name)",
     "every sentence must state a fact that appears in the source text AND that was NOT already stated in a previous sentence (a sentence does not need its own number or date). MINIMUM BAR: the total body should be at least 40 Traditional Chinese characters long AND must contain at least 1 concrete fact that appears in the source text (a number/quantity, spec, monetary amount, date/timeline, place, or a named company/institution/product doing something specific)"),
    ("If the source material genuinely cannot support 60 characters with 1 concrete fact and 1 named entity, do NOT pad",
     "If the source material genuinely cannot support 40 characters with 1 source-backed concrete fact, do NOT pad"),
    ("the 60-character / named-entity / concrete-fact bar below still applies",
     "the 40-character / source-backed-fact bar below still applies"),
    ("- body MINIMUM BAR (hard requirement): body must total at least 60 characters AND include at least 1 concrete fact (numbers/quantities, specs, monetary amounts, timelines/dates, or place names) PLUS at least 1 named entity (a specific company, institution, or product name)",
     "- body MINIMUM BAR (hard requirement): body must total at least 40 characters AND include at least 1 concrete fact that appears in the source text (numbers/quantities, specs, monetary amounts, timelines/dates, place names, or a named company/institution/product doing something specific)"),
    ("rather than stretching it to 60 characters with filler",
     "rather than stretching it to 40 characters with filler"),
    ("- HALLUCINATION IS FORBIDDEN:",
     "- SOURCE FIDELITY (numbers, dates, specs): every number, date, spec, model number, process node, screen size, launch/availability timing, and price in title/body/impact/insight MUST appear in the source text of that same news entry — if the source does not state it, leave it out; never fill in a plausible-sounding spec, date, or price from general knowledge or from other news entries\n"
     "- SOURCE FIDELITY (tense): if the source reports something as upcoming, planned, reported, or unconfirmed (wording such as will, plans to, is expected to, reportedly, according to, sources say, may, could, rumored, or a question headline), write it in zh-TW with 預計／據報導／傳出 — never as something that has already happened or been officially announced; keep the attribution (e.g. 據 Bloomberg 報導) when the source gives one\n"
     "- HALLUCINATION IS FORBIDDEN:"),
]

def apply_strict_source_prompt(prompt):
    """把 STRICT_PROMPT_REPLACEMENTS 套到 baseline prompt；找不到的片段只印警告不中斷
    （baseline 措辭若日後被改，代表這裡要同步更新）。"""
    for old, new in STRICT_PROMPT_REPLACEMENTS:
        if old in prompt:
            prompt = prompt.replace(old, new, 1)
        else:
            print(f"  ⚠ STRICT_SOURCE_PROMPT 找不到要替換的片段（略過）：{old[:50]}")
    return prompt

# 11-16：分類主呼叫 TPM 控制。1116 試跑 corp prompt 5748＋completion 1360＝7108 tokens，逼近 TPM 8K。
# 估算「system＋prompt＋預期 completion」超過 MAIN_CALL_TOKEN_TARGET 時，按差額縮減新聞字數重組 prompt（最多 4 次）。
MAIN_CALL_TOKEN_TARGET = 6800
MAIN_MIN_NEWS_CHARS = 3000
# 校準依據（11-16 兩次真 Groq 試跑）：實際 prompt_tokens ÷ estimate_tokens(system＋prompt)
#   1116a：hw 0.872、corp 0.826、app 0.841；1116b：hw 0.836、corp 0.822、app 0.845 → 平均 0.840
# 預期 completion：各分類近 7 天正式排程＋兩次試跑共 9 筆實測的中位數（hw 1168、corp 1266、app 914）
# 安全餘裕 300：目標是「估算 ≈ 實際＋300」。1116b 以此公式回算：hw 6524（實際 6196）、
#   corp 6639（實際 5718，當天 completion 只有 761）、app 5435（實際 4719）
MAIN_TOKEN_CALIBRATION = 0.84
# 11-19：MAIN_CALL_TOKEN_TARGET／校準值不動（11-19 正式排程實測 corp 6869、app 6800 tokens，
#   app 實際 prompt 比估算高約 20%（Google News 長網址多），沒有放寬依據）。改從固定規則省 token：
#   system＋user 固定部分估算 4470→4025（11-15 為 3774；11-16～18 新增的規則段原樣保留），
#   刪的只是重複敘述與舉例（見 main_system_message docstring；user RULES 刪 body LENGTH IS VARIABLE 整條、
#   body FORBIDDEN 與 ONE STORY PER CARD 重複的子句、GENERIC REASONING 與 body 說明重複的結尾、
#   impact 規則改為只寫 ITEM 格式沒有的上下游／替代方案要求、source 規則併入 SOURCE_URL LOCATION）。
#   以 11-19 規模重算 corp 新聞預算約 4400→6000 字，再加 corp 全文保底（CORP_PROMPT_FULLTEXT_MIN）。
MAIN_EXPECTED_COMPLETION = {'hw': 1170, 'corp': 1270, 'app': 910}
MAIN_TOKEN_SAFETY = 300

# 12-07 D 主旨先行：每卡先填 gist（事實欄位＋原文引用句），再依 gist 寫 title/body/impact/insight。
#    引用句必須逐字抄自素材（程式比對）；dir／deg 只准下列值（程式依此檢查標題用詞、impact／chain 方向）。
GIST_DIRS = ('up', 'down', 'mixed', 'neutral')
GIST_DEGREES = ('全面', '部分', '有限', '不確定')
GIST_ITEM_SCHEMA = ('"gist":{"main":"zh-TW one sentence: who did what","main_q":"verbatim sentence copied from the source",'
                    '"who":"affected party (company/product/sector)","dir":"up|down|mixed|neutral",'
                    '"deg":"全面|部分|有限|不確定","deg_q":"verbatim source sentence showing the scope",'
                    '"cause":"zh-TW: why the event affects who","cause_q":"verbatim source sentence stating the cause, or empty"}')
GIST_RULES = (
    "- GIST FIRST: fill gist BEFORE title/body/impact. main_q/deg_q/cause_q are copied verbatim from that entry's "
    "source text (max 25 words each; never paraphrase, never translate); cause_q is \"\" when the source does not state why. "
    "dir = direction of the effect on who (mixed = 波動/有增有減); deg = scope (全面 only when the source says all/entirely). "
    "Then: title wording must not exceed deg (unless deg is 全面, never use 衝擊/重挫/暴跌/停擺/全面/癱瘓/斷供/重創); "
    "every arrow about who in impact must match dir (mixed → write 波動, no ↑/↓; neutral → no arrow); "
    "if cause_q is empty, every impact sentence must be hedged (可能/若/或將)\n"
)

def _main_expected_cards(prompt):
    """主生成預期卡數：prompt 內素材條數（SOURCE_URL:http），夾在 1–4（ITEM COUNT 規則上限 4）。"""
    n = len(re.findall(r'SOURCE_URL:https?://', prompt or ''))
    return max(1, min(4, n))

def _main_expected_completion(category, prompt=None):
    """12-07 D：GIST_FIRST 時每卡多回 gist，預期 completion 加 GIST_TOKENS_PER_CARD × 預期卡數（關閉時與舊值相同）。"""
    base = MAIN_EXPECTED_COMPLETION.get(category, 1270)
    if not GIST_FIRST:
        return base
    return base + GIST_TOKENS_PER_CARD * (_main_expected_cards(prompt) if prompt is not None else 3)

def make_prompt(news_context, category, recent_titles=None, avoid_items=None,
                exclude_entries=None, sent_out=None):
    budget = _category_char_budget(category)
    sys_tok = estimate_tokens(main_system_message())
    prompt, est, est_prompt = None, 0, 0
    for _ in range(4):
        tmp_sent = [] if sent_out is not None else None
        prompt = _make_prompt_once(news_context, category, recent_titles, avoid_items,
                                   exclude_entries, tmp_sent, char_budget=budget)
        est_prompt = int((sys_tok + estimate_tokens(prompt)) * MAIN_TOKEN_CALIBRATION)
        est = est_prompt + _main_expected_completion(category, prompt) + MAIN_TOKEN_SAFETY
        if est <= MAIN_CALL_TOKEN_TARGET or budget <= MAIN_MIN_NEWS_CHARS:
            break
        cut = int((est - MAIN_CALL_TOKEN_TARGET) / MAIN_TOKEN_CALIBRATION * 3.5) + 100
        budget = max(MAIN_MIN_NEWS_CHARS, budget - cut)
    if sent_out is not None and tmp_sent is not None:
        sent_out.extend(tmp_sent)
    try:
        RUN_STATS.setdefault('main_call_estimate', {})[category] = {
            'news_char_budget': budget, 'est_prompt_tokens': est_prompt,
            'est_completion_tokens': _main_expected_completion(category, prompt),
            'safety': MAIN_TOKEN_SAFETY, 'est_total_tokens': est, 'target': MAIN_CALL_TOKEN_TARGET}
    except Exception:
        pass
    return prompt

def _make_prompt_once(news_context, category, recent_titles=None, avoid_items=None,
                      exclude_entries=None, sent_out=None, char_budget=None):
    notes = load_notes() if IS_SUNDAY else {}
    notes_text = "; ".join(f"{d}:{n}" for d, n in sorted(notes.items()) if n.strip()) if notes else ""
    weekly_line = CATEGORY_WEEKLY_TEMPLATE[category]
    if category == 'app' and notes_text:
        weekly_line += '\\n用戶洞察：[根據用戶筆記的核心洞察]'
    weekly_val = f'"{weekly_line}"' if IS_SUNDAY else 'null'
    no_repeat_str = ("NO-REPEAT (STRICT): these topics were covered in recent days — do NOT generate any item about the same story or event even with a different headline; only include if there is a significant new development with wholly new facts not present before: " + "; ".join(recent_titles)) if recent_titles else ""
    notes_ctx = ("User notes context: " + notes_text[:200]) if notes_text else ""
    char_budget = char_budget or _category_char_budget(category)
    if exclude_entries:
        # 補抓用：排除第一批已送出的條目，其餘維持原排序
        _ex = set(exclude_entries)
        news_context = '\n\n'.join(e for e in (news_context or '').split('\n\n')
                                   if e.strip() and e not in _ex)
    try:
        news_short, ctx_stats = _fit_news_context(news_context, category, char_budget, sent_out=sent_out)
    except Exception as e:
        # 裝箱邏輯出錯時退回舊行為（直接截斷），不讓統計／裝箱拖垮生成
        print(f"  ⚠ 素材裝箱失敗，退回直接截斷（不影響資料生成）：{e}")
        news_short, ctx_stats = news_context[:char_budget], None
    try:
        RUN_STATS.setdefault('news_char_budget', {})[category] = char_budget
        if ctx_stats is not None:
            RUN_STATS.setdefault('news_context', {})[category] = ctx_stats
            print(f"  → {category} 送進 LLM：{ctx_stats['sent']}/{ctx_stats['candidates']} 條候選"
                  f"（全文 {ctx_stats['full_text_sent']}/{ctx_stats['full_text_total']}），"
                  f"{ctx_stats['chars_sent']}/{char_budget} 字，截掉 {ctx_stats['dropped']} 條")
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（news_char_budget，不影響資料生成）：{e}")
    weekly_rule = (
        (CATEGORY_WEEKLY_RULE[category]
         + (WEEKLY_RULE_NOTES_SUFFIX if (category == 'app' and notes_text) else '')
         + '; every number in it must appear in today\'s NEWS above; write a line break as a single \\n '
         'escape inside the JSON string (never a double-escaped \\\\n)')
        if IS_SUNDAY else
        'MUST be null — today is NOT Sunday; outputting any non-null value is an error'
    )
    category_desc = CATEGORY_DESC[category]
    cross_block = build_cross_bucket_block(avoid_items) if (CROSS_BUCKET_AVOID and category == 'corp') else ""
    # 12-07 D：GIST_FIRST 關閉時兩段皆為空字串，prompt 與舊版逐字相同
    gist_item = (GIST_ITEM_SCHEMA + ',') if GIST_FIRST else ''
    gist_rules = GIST_RULES if GIST_FIRST else ''
    desc_rules = DESC_ONLY_RULES

    prompt = f"""You are an AI supply chain analyst. Analyze the news below and output pure JSON (start directly with {{).

NEWS:
{news_short}

TARGET CATEGORY (generate items for THIS category only):
- {category_desc}

OUTPUT FORMAT:
{{"date":"{DATE_STR}","is_sunday":{str(IS_SUNDAY).lower()},"{category}":[ITEMS],"glossary_new":[{{"term":"","full":"","def":"2-3 sentences","why":"why it matters","category":"semiconductor|ai_technique|hardware|role"}}],"weekly_summary":{weekly_val}}}

Each ITEM: {{{gist_item}"title":"Traditional Chinese title","layer":"sublayer","body":"1 to 3 sentences, ALL about the SAME single news event. Write ONLY as many sentences as the source material actually supports with a distinct fact — every sentence must contain at least one specific number, date, or named entity from the source AND must state a fact NOT already stated in a previous sentence. HARD MINIMUM BAR: the total body must be at least 60 Traditional Chinese characters long AND must contain at least 1 distinct concrete fact (pick one: specific numbers/quantities, technical specs, monetary amounts, timelines/dates, or place names/locations) PLUS at least 1 clearly named entity (a specific company, institution, or product name) — a sentence with neither a concrete fact nor a named entity (pure vague restatement of the headline) is NOT acceptable and must not be treated as done. A single honest, fact-dense sentence is ALWAYS better than 3 sentences where sentences 2-3 restate sentence 1 in different words or add generic unsourced reasoning (e.g. speculation about competitors, job creation, timelines like 'will launch soon', or vague ambition/expansion framing) — that kind of padding gets the whole item rejected as noise, so never do it. If the source material genuinely cannot support 60 characters with 1 concrete fact and 1 named entity, do NOT pad with generic reasoning to reach the length — rate the item noise instead.","impact":"2-3 sentences in zh-TW tracing the upstream/downstream ripple effects on the SUPPLY CHAIN. Structure: (1) direct effect on the closest supply chain tier (e.g. TSMC capacity, HBM ASP, OSAT utilization); (2) second-order effect on the next tier; (3) if applicable, end-market or competitor implication. Every claim must be traceable to the news source — do NOT just rephrase the body. NEVER say '可能會影響X' without stating the direction (↑/↓) and mechanism. NEVER mention stock prices.","rating":"core|opp|noise","insight":"1-sentence investor takeaway","source_label":"source name","source":"use SOURCE_URL value or empty string"}}

RULES:
- ITEM COUNT: if the NEWS above contains 2 or more distinct, concrete events that fit the TARGET CATEGORY, output 2-4 items (one item per distinct event, most material first); output exactly 1 real item only when there is exactly one such event; NEVER pad the count by splitting one event into several items, by repeating an event, or by inventing anything — every item must still obey all source-fidelity rules below
- if no relevant news → 1 noise item only, and that item's title/body must PLAINLY say so (e.g. title:"今日無相關新聞", body:"今日該分類無足夠具體新聞素材可供分析。") — do NOT invent a vague-sounding pseudo-headline like "AI 應用進步" or "產業趨勢觀察" with circular reasoning; a fake generic title is worse than admitting there is no news
- RATING PHILOSOPHY (materiality over phrasing strictness): weigh real-world significance over how strictly the wording matches a checklist — a story that is clearly a big deal should not be rated noise just because its phrasing is informal. CORE examples: a major or challenger company reducing supplier dependency via a self-developed chip (e.g. DeepSeek developing its own AI chip to cut reliance on Nvidia) -> core; a billion-dollar-scale financing round or acquisition (e.g. SambaNova closing an approximately 1.1 billion USD Series F) -> core; a 100MW-plus data-center build or firm commitment -> core or opp. NOISE examples: a small regional project that was abandoned or rejected (e.g. a 29MW project dropped in a Montana county, a Texas county rejecting a bitcoin-mining data center) -> noise; an intent-only announcement with no concrete scale or timeline -> noise. When a story clearly matches a CORE example, write the body around whichever facts ARE available (named entity plus amount/spec) rather than defaulting to noise merely because the wording is informal — the 60-character / named-entity / concrete-fact bar below still applies, but do not let phrasing strictness override obvious real-world materiality
- ONE STORY PER CARD (critical): each item covers exactly one news event or announcement; if the source contains 2 unrelated stories, create 2 separate items; NEVER mix multiple unrelated events into one body — doing so is a format error
- body MINIMUM BAR (hard requirement): body must total at least 60 characters AND include at least 1 concrete fact (numbers/quantities, specs, monetary amounts, timelines/dates, or place names) PLUS at least 1 named entity (a specific company, institution, or product name) — e.g. "X簽署合約，金額N美元" DOES pass this bar (X = named entity, N美元 = concrete fact); a body with neither a concrete fact nor a named entity fails this bar; if the source truly supports neither, rate the item noise rather than stretching it to 60 characters with filler
- body FORBIDDEN: never write "這是X的重要趨勢" / "這將推動X發展" / "可能會帶來新的機會" — these add no facts
- body GENERIC REASONING FORBIDDEN: if you only have ONE concrete fact from the source, do NOT pad the remaining sentences with generic economic-impact reasoning that could apply to any company ("將迫使競爭對手提高服務質量和降低價格", "預計將創造大量的就業機會", "投資者應該關注...的發展", "對使用者/企業產生競爭壓力") — these are template filler, not facts; sentence 2 and 3 MUST cite a different concrete detail from the source text (another number, date, named entity, or quote)
- SOURCE REQUIREMENT: every core or opp item MUST have a SOURCE_URL from the news; if no SOURCE_URL exists for a story, you MUST rate it noise — never assign core/opp to unsourced items
- SOURCE_URL LOCATION: for each news entry, "SOURCE_URL:" appears right after the headline, BEFORE the long article text that follows — do not skip past it; before writing each item's "source" field, look back at the SOURCE_URL that immediately followed that entry's headline and copy it exactly (never fabricate URLs); leaving "source" empty for a story that actually has a SOURCE_URL is a mistake, not a valid choice
- HALLUCINATION IS FORBIDDEN: do not combine unrelated companies or technologies; every company-technology pairing must come directly from the news text
- FORBIDDEN ADOPTION CLAIM: NEVER write that a major platform company (Google/Microsoft/Amazon/Meta/Apple/Nvidia) "has adopted", "is using", or "already uses" technology from a smaller/startup company unless the source article EXPLICITLY names that platform company as a confirmed customer, partner, or evaluator — inference-based adoption claims are hallucinations and will be rejected
- FORBIDDEN CAPACITY TEMPLATE: NEVER write production/manufacturing capacity figures ("每月X個單位的產能", "月產X萬晶圓", "產能達每月X") for software, IP licensing, or startup companies that do not operate physical fabs — this phrasing belongs only to foundry/memory manufacturers (TSMC, Samsung, SK Hynix, Micron, OSAT); applying it to non-fab entities is a hallucination regardless of what numbers appear in other articles
- FORBIDDEN GROWTH FORECAST: NEVER invent a specific revenue-growth percentage or forecast ("該公司預計在20XX年底前將其X業務收入增加N%") unless that exact number appears verbatim in the source text — a company's real news being reported does NOT license you to guess a plausible-sounding percentage
- impact: besides the rules in the ITEM format above, name the upstream suppliers, downstream customers, and competing alternatives affected, each with direction (↑/↓) and mechanism
- glossary_new: required, 1-3 terms from today's news that readers may not know
{SOURCE_FIDELITY_RULES}{person_name_rule_text()}
{HEADLINE_ONLY_RULES}{desc_rules}{gist_rules}- All titles, body, impact, insight in Traditional Chinese (zh-TW)
- weekly_summary: {weekly_rule}
{no_repeat_str}
{notes_ctx}{cross_block}"""
    return apply_strict_source_prompt(prompt) if STRICT_SOURCE_PROMPT else prompt

# ══════════════════════════════════════════════════════════════════
#  3. GROQ API + CHAIN QUALITY FIX
# ══════════════════════════════════════════════════════════════════
# ── Groq 呼叫間隔（11-09）：生成後的 validate_body／fix_chains／validate_impact／
# dedup_and_freshness_check 原本緊接著 app 主呼叫或補深重寫背靠背送出，同一個 60 秒窗
# 內最多 5 個請求疊加（試算見 11-09 修正報告）。改成每個生成後 LLM 請求都距離上一個
# Groq 請求結束 ≥ GROQ_WINDOW_GAP 秒；主迴圈與補深原本的固定 65 秒照舊。
GROQ_WINDOW_GAP = 65
_GROQ_STATE = {'last_end': 0.0, 'last_usage': None}

def _groq_mark(resp=None):
    """記錄一次 Groq 請求結束時間與 usage；任何錯誤都吞掉（統計不可影響主流程）。"""
    try:
        _GROQ_STATE['last_end'] = time.time()
        u = getattr(resp, 'usage', None) if resp is not None else None
        try:
            tt = getattr(u, 'total_tokens', None) if u is not None else None
            if isinstance(tt, (int, float)):
                RUN_STATS['llm_tokens_total'] = RUN_STATS.get('llm_tokens_total', 0) + int(tt)
        except Exception:
            pass
        _GROQ_STATE['last_usage'] = ({'prompt_tokens': getattr(u, 'prompt_tokens', None),
                                      'completion_tokens': getattr(u, 'completion_tokens', None),
                                      'total_tokens': getattr(u, 'total_tokens', None)}
                                     if u is not None else None)
    except Exception as e:
        print(f"  ⚠ Groq 呼叫紀錄失敗（不影響資料生成）：{e}")

def _groq_wait_window():
    """距離上一個 Groq 請求結束未滿 GROQ_WINDOW_GAP 秒就補睡到滿；本次執行還沒呼叫過就不等。"""
    try:
        last = _GROQ_STATE.get('last_end') or 0.0
        if last <= 0:
            return
        wait = GROQ_WINDOW_GAP - (time.time() - last)
        if wait > 0:
            print(f"  → 避開 TPM 限流，距上一個 Groq 請求未滿 {GROQ_WINDOW_GAP} 秒，休息 {wait:.0f} 秒...")
            time.sleep(wait)
    except Exception as e:
        print(f"  ⚠ Groq 間隔計算失敗（略過等待）：{e}")

_GENERIC_LABELS = {
    '受益','受損','受壓','獲益','利好','利空','影響','波及','受害',
    '上漲','下跌','提升','下降','增加','減少','擴大','縮小'
}

def _is_bad_chain(item):
    chain = item.get('chain', [])
    if len(chain) < 2:
        return True
    for node in chain:
        label = re.sub(r'[↑↓⚠️\s]+$', '', node.get('label', '')).strip()
        if label in _GENERIC_LABELS or len(label) <= 2:
            return True
    return False

def _will_be_scrubbed(item):
    """headline_only／desc_only 卡最後會被 scrub_* 清空 impact／insight／chain，補分析的 Groq 呼叫可略過（11-17 省 TPM）。"""
    return bool(isinstance(item, dict) and (item.get('headline_only') or item.get('desc_only')))

def _note_scrub_skip(step, n):
    try:
        RUN_STATS.setdefault('scrub_skipped', {})[step] = n
    except Exception:
        pass

def fix_chains(data):
    bad_all = [(sec, item) for sec in ['hw','corp','app']
               for item in data.get(sec,[]) if _is_bad_chain(item)]
    bad = [(sec, item) for sec, item in bad_all if not _will_be_scrubbed(item)]
    _note_scrub_skip('fix_chains', len(bad_all) - len(bad))
    if not bad:
        print("  → chain 品質檢核通過"); return

    print(f"  → {len(bad)} 條 chain 不合格，重新生成…")
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    # id 用 bad 列表的索引，回填時以 id 對應而非標題字串比對，
    # 避免 LLM 在輸出中改寫標題導致回填時靜默漏掉該筆
    items_json = json.dumps(
        [{"id":i,"title":item["title"],"body":item.get("body","")[:1500]}
         for i,(sec,item) in enumerate(bad)], ensure_ascii=False)

    prompt = (
        "以下新聞的 chain 使用了「受益↑」「受損↓」等泛稱或節點不足2個，請重新生成。\n"
        "要求：每條 chain 2–4 個節點；label 必須含具體公司名/產品+方向詞，"
        "例如「TSMC CoWoS 產能↑」「SK Hynix ASP↑」「Azure GPU 交期↓」「AMD 市占↓」；"
        "嚴禁使用「受益」「受損」「受壓」等泛稱。\n"
        f"條目：{items_json}\n"
        '輸出純JSON陣列（直接從[開始，id 必須原樣照抄輸入的 id，不得省略或改寫）：'
        '[{"id":0,"chain":[{"label":"具體公司+方向","type":"up"}]}]'
    )
    try:
        _groq_wait_window()
        resp = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            reasoning_effort="low",
            messages=[
                {"role":"system","content":"只輸出純JSON陣列，不加任何說明或markdown。"},
                {"role":"user","content":prompt}
            ],
            temperature=0.3, max_tokens=800,
        )
        _groq_mark(resp)
        raw = resp.choices[0].message.content.strip()
        if raw.startswith('```'):
            raw = raw.split('\n',1)[-1].rsplit('```',1)[0].strip()
        raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
        fixes = json.loads(raw)
        sent_n, got_n = len(bad), len(fixes)
        if sent_n != got_n:
            print(f"  ⚠ 送出 {sent_n} 筆，LLM 回傳 {got_n} 筆，數量不符，僅回填可對應的 id，不整批失敗")
        fixed = 0
        for fix in fixes:
            idx = fix.get('id')
            if not isinstance(idx, int) or idx < 0 or idx >= len(bad):
                print(f"  ⚠ 跳過無效/未知 id：{fix.get('id')!r}")
                continue
            if not fix.get('chain'):
                continue
            _, item = bad[idx]
            item['chain'] = fix['chain']
            fixed += 1
            print(f"  ✓ {item['title'][:45]}")
        if fixed < sent_n:
            print(f"  ⚠ 仍有 {sent_n - fixed} 條未成功回填 chain")
        print(f"  → 共修正 {fixed} 條")
    except Exception as e:
        print(f"  → chain 修正失敗：{e}")

def _vi_removed_sentences(old, new):
    """12-07 二審：validate_impact 判定模式下，old 的哪些句子在 new 裡「被刪掉」。
    兩邊用同一套切句與正規化；old 句與 new 任一句 token 重疊率 ≥ 0.5（CJK bigram＋英文詞）視為換說法保留，不算刪除。"""
    split = lambda t: [x.strip() for x in re.split(r'(?<=[。！？；])', t or '') if x.strip()]
    new_s = split(new)
    new_n = re.sub(r'\s+', '', new or '')
    new_tok = [_title_tokens(x) for x in new_s]
    gone = []
    for x in split(old):
        if re.sub(r'\s+', '', x) in new_n:
            continue
        a = _title_tokens(x)
        if a and any(b and len(a & b) / min(len(a), len(b)) >= 0.5 for b in new_tok):
            continue
        gone.append(x)
    return gone

def validate_impact(data):
    """二次 API 驗證：impact 每句是否有 body/title 的明確因果依據，無依據則改寫或刪除"""
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    items = [
        {"sec": sec, "title": item["title"],
         "body": item.get("body", "")[:400],
         "impact": item.get("impact", "")}
        for sec in ['hw', 'corp', 'app']
        for item in data.get(sec, [])
        if item.get("impact") and item.get("rating") in ("core", "opp") and not _will_be_scrubbed(item)
    ]
    _note_scrub_skip('validate_impact', sum(
        1 for sec in ['hw', 'corp', 'app'] for item in data.get(sec, [])
        if item.get("impact") and item.get("rating") in ("core", "opp") and _will_be_scrubbed(item)))
    if not items:
        print("  → impact 驗證：無需處理"); return

    items_json = json.dumps(items, ensure_ascii=False)
    prompt = (
        "以下每條新聞包含 title、body、impact。"
        "請逐句審查 impact：若某句提及的公司或效果在 body/title 中沒有明確的因果依據（僅因常識推測而非原文支撐），"
        "請刪除該句或改寫為只保留有依據的部分。"
        "不得因為『投資增加→晶片需求↑→TSMC訂單↑』這類多步推論而引入 body 未提及的公司。"
        "若 impact 整體無因果依據，改為空字串。\n"
        "【主角矛盾規則】若某公司已在 title 或 body 中被明確列為投資方、受益方、或主要行動者，"
        "則 impact 中禁止將該公司列為「競爭對手」或「受損方」——這是邏輯矛盾，必須刪除或改寫該句。"
        "例如：title 提到「三星和SK Hynix投資…」，impact 就不得寫「競爭對手如SK Hynix…」。\n"
        f"條目：{items_json}\n"
        '輸出純JSON陣列（直接從[開始）：[{"title":"原標題","impact":"修正後impact或空字串"}]'
    )
    try:
        _groq_wait_window()
        resp = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": "只輸出純JSON陣列，不加任何說明或markdown。全程繁體中文：合併（非合並）、合約（非合同）、晶片（非芯片）、記憶體（非内存）、硬體（非硬件）、軟體（非軟件）、影片（非視頻）、程式（非程序，例如「應用程式」不可寫「應用程序」）、智慧（非智能，例如「人工智慧」不可寫「人工智能」）、範圍（非范圍）、電腦（非計算機）、網路（非網絡）、品質（非質量，例如「服務品質」不可寫「服務質量」）、資訊（非信息，例如「地理資訊」不可寫「地理信息」）。禁止出現任何非繁體中文、非英文專有名詞的字詞（如越南文、日文、韓文等語言片語混入句子）。公司名稱一律用原文品牌名（Google、Apple、Meta、Microsoft、Amazon、Qualcomm等），不可翻譯成中文（禁止「谷歌」「蘋果」「高通」等譯名）；台灣上市公司既有中文全名（如台積電、日月光）不受影響。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1, max_tokens=1200,
        )
        _groq_mark(resp)
        raw = resp.choices[0].message.content.strip()
        if raw.startswith('```'):
            raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
        raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
        fixes = json.loads(raw)
        fixed = 0
        for fix in fixes:
            for sec in ['hw', 'corp', 'app']:
                for item in data.get(sec, []):
                    if item['title'] == fix['title'] and 'impact' in fix:
                        old = item.get('impact', '')
                        new = fix['impact']
                        if new != old and _reporting():
                            # 12-07 A：判定模式——LLM 修正版只用來找出「被刪掉」的句子（換說法的句子不算），記違規不回寫；
                            # 修正版存起來，舊就地模式退路直接套用（不再呼叫 Groq）
                            item['_vi_new'] = new if isinstance(new, str) else ''
                            if not (new or '').strip():
                                _viol(item, 'validate_impact', 'impact', old, 'impact 整體缺 title／body 因果依據')
                            else:
                                for g in _vi_removed_sentences(old, new):
                                    _viol(item, 'validate_impact', 'impact', g, 'impact 此句缺 title／body 因果依據')
                            fixed += 1
                        elif new != old:
                            item['impact'] = new
                            fixed += 1
                            print(f"  ✓ impact 修正：{item['title'][:40]}")
        if fixed == 0:
            print("  → impact 因果驗證通過")
        else:
            print(f"  → 共修正 {fixed} 筆 impact")
    except Exception as e:
        print(f"  → impact 驗證失敗：{e}")

# 2026-08-24 新增：語意層跨日去重 + 新鮮度判斷。動機——8/22 案例：
# 「OpenAI 零資料保留承諾」8/21 已用 TechCrunch 來源報導過一次，8/22 換
# The Register 來源、換標題角度（服務名稱→效果描述）重報一次，remove_
# repeated_stories() 的標題 bigram 重疊率只有 18%（門檻 50%），完全沒
# 攔下來；同一天「阿里雲加速使用自研晶片」則是財報電話會議引用既有數據
# 的背景陳述，_body_is_low_quality 只查「有沒有具體數字/具名實體」，
# 查得到就放行，抓不到「是不是新決策」這種語意層次。兩者都不是字面
# pattern 能攔的問題，改用 LLM 語意判斷取代/補強字面比對。
def dedup_and_freshness_check(data, recent_items):
    """單一次 LLM 呼叫同時做兩件事（省 TPM，比照 validate_impact 的做法）：
    1. 語意去重：目前條目是否與近三日條目描述同一真實世界事件/決策/宣布
       （即使來源、標題、角度不同）——是則整筆移除（比照 remove_repeated_
       stories 的「同一事件只分析一次」規則）。
    2. 新鮮度判斷：目前 core 條目的 body 是否只是重述既有/持續中狀態、
       背景說明，沒有本次陳述時間點的新決策/新動作——是則降級為 opp
       （比照 downgrade_shallow_impact 的「降評不刪除」模式）。
    只對 core/opp 條目跑（noise 佔位卡不需要）；items 或 recent_items
    任一為空就跳過，失敗不影響主流程。"""
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    current = [
        {"sec": sec, "title": item["title"], "body": item.get("body", "")[:400]}
        for sec in ['hw', 'corp', 'app']
        for item in data.get(sec, [])
        if item.get('rating') in ('core', 'opp') and not _is_placeholder(item)
    ]
    if not current or not recent_items:
        print("  → 語意去重/新鮮度檢核：無需處理"); return

    prompt = (
        "以下是「目前條目」與「近三日已報導條目」，每條包含 title、body。\n"
        "任務1（語意重複）：找出「目前條目」中，是否有任何一筆與「近三日已報導條目」"
        "描述的是同一個真實世界事件、決策、或宣布——即使來源、標題措辭、切入角度不同"
        "（例如一篇聚焦服務名稱、另一篇聚焦效果描述，但講的是同一次宣布），仍算同一事件。"
        "純粹同公司同領域但不同事件不算重複。\n"
        "任務2（新鮮度）：對「目前條目」中 rating 為 core 的每一筆，判斷 body 描述的是"
        "『本次陳述時間點的新決策/新動作/新宣布』，還是『單純重述既有或持續中的狀態、"
        "背景說明，沒有新決策內容』（例如財報電話會議引用過去已發生的數據或既有政策）。"
        "後者才算 stale_background。\n"
        f"目前條目：{json.dumps(current, ensure_ascii=False)}\n"
        f"近三日已報導條目：{json.dumps(recent_items, ensure_ascii=False)}\n"
        '輸出純JSON（直接從{開始）：{"duplicates":[{"title":"目前條目中重複的title",'
        '"matched_title":"近三日條目中對應到同一事件的那篇title","reason":"一句話說明為何判定同一事件"}],'
        '"stale_background":[{"title":"目前條目中屬於背景陳述的core title","reason":"一句話說明為何是背景陳述"}]}'
    )
    try:
        _groq_wait_window()
        resp = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": "只輸出純JSON物件，不加任何說明或markdown。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1, max_tokens=1000,
        )
        _groq_mark(resp)
        raw = resp.choices[0].message.content.strip()
        if raw.startswith('```'):
            raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
        raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
        result = json.loads(raw)

        def _normalize_entries(raw_list):
            """把 LLM 回傳的 duplicates/stale_background 陣列正規化：
            元素可能是新schema的dict（含title/matched_title/reason），也可能是
            舊schema的純字串（向下相容）。回傳 {title: {matched_title, reason}}。"""
            out = {}
            for entry in (raw_list or []):
                if isinstance(entry, dict):
                    title = entry.get('title')
                    if not title:
                        continue
                    out[title] = {
                        'matched_title': entry.get('matched_title'),
                        'reason': entry.get('reason') or '(LLM未提供理由)',
                    }
                elif isinstance(entry, str):
                    out[entry] = {'matched_title': None, 'reason': '(LLM未提供理由)'}
            return out

        dup_info = _normalize_entries(result.get('duplicates'))
        stale_info = _normalize_entries(result.get('stale_background'))
        dup_titles = set(dup_info.keys())
        stale_titles = set(stale_info.keys())
        audit = []

        removed = 0
        for section in ['hw', 'corp', 'app']:
            if section not in data:
                continue
            kept = []
            for item in data.get(section, []):
                if not _is_placeholder(item) and item.get('title') in dup_titles:
                    removed += 1
                    print(f"  ✂ 語意重複移除：{item['title'][:60]}")
                    info = dup_info.get(item['title'], {})
                    audit.append({
                        'title': item['title'],
                        'section': section,
                        'action': 'removed',
                        'matched_title': info.get('matched_title'),
                        'reason': info.get('reason'),
                    })
                    continue
                kept.append(item)
            if not kept and data.get(section):
                kept.append(make_placeholder_item(section))
                print(f"  ＋ {section} 分類語意去重後全空，補標準佔位卡")
            data[section] = kept

        downgraded = 0
        for section in ['hw', 'corp', 'app']:
            for item in data.get(section, []):
                if item.get('rating') == 'core' and item.get('title') in stale_titles:
                    item['rating'] = 'opp'
                    downgraded += 1
                    print(f"  ↓ 背景陳述降評→opp：{item['title'][:60]}")
                    info = stale_info.get(item['title'], {})
                    audit.append({
                        'title': item['title'],
                        'section': section,
                        'action': 'downgraded',
                        'matched_title': info.get('matched_title'),
                        'reason': info.get('reason'),
                    })

        RUN_STATS['dedup_audit'] = audit

        if not removed and not downgraded:
            print("  → 語意去重/新鮮度檢核通過")
    except Exception as e:
        print(f"  → 語意去重/新鮮度檢核失敗：{e}")

def main_system_message():
    """分類主呼叫的 system 訊息（11-16 抽出成函式，make_prompt 估算 token 時共用）。
    11-19 精簡（只刪重複敘述與舉例，每條規則語意都保留）：用語對照表刪掉「例如…不可寫成…」舉例、
    語言鐵律刪中越混雜舉例、noise 鐵律刪與 user prompt 重複的假標題舉例、【body 句數】整段與
    user prompt 的 body 規則（Each ITEM body 說明＋body MINIMUM BAR／GENERIC REASONING）完全重複故刪。"""
    return (
        "你是AI供應鏈分析師。只輸出純JSON，不加說明。全程繁體中文：晶片（非芯片）、記憶體（非内存）、"
        "當機（非宕機）、合併（非合並）、合約（非合同）、硬體（非硬件）、軟體（非軟件）、影片（非視頻）、"
        "程式（非程序）、智慧（非智能）、範圍（非范圍）、電腦（非計算機）、網路（非網絡）、品質（非質量）、"
        "資訊（非信息）。"
        "【語言鐵律】title/body/impact/insight 全部欄位只准繁體中文（含允許保留原文的英文專有名詞、公司名、產品名），"
        "絕對禁止出現任何其他語言的字詞或片語——包括但不限於越南文、日文、韓文、泰文、西班牙文——連接詞、助詞、單字都不例外。"
        "若不確定某詞彙屬於哪種語言，一律改寫成純繁體中文表達，不要照抄原文語言。"
        "【公司名稱】一律用原文品牌名（Google、Apple、Meta、Microsoft、Amazon、Qualcomm等），"
        "不可翻譯成中文（禁止「谷歌」「蘋果」「高通」等譯名）；台灣上市公司既有中文全名（如台積電、日月光）不受影響。"
        "【noise 鐵律】某分區若已有任何 core 或 opp 條目，該分區嚴禁再加 noise 條目。"
        "noise 條目的 title 必須是『本日無相關[分區名稱]新聞』，不得使用任何具體或看似具體的新聞標題。"
        + system_fidelity_text()
    )

def call_groq(prompt):
    from groq import APIStatusError as GroqAPIStatusError
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    sys_msg = main_system_message()
    models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    response = None
    for model in models:
        try:
            response = client.chat.completions.create(
                model=model,
                reasoning_effort="low",
                messages=[
                    {"role":"system","content":sys_msg},
                    {"role":"user","content":prompt}
                ],
                temperature=0.3,
                max_tokens=4000,
            )
            _groq_mark(response)
            if model != models[0]:
                print(f"  → 使用備用模型 {model}")
            break
        except GroqAPIStatusError as e:
            _groq_mark(None)
            if e.status_code == 413 and model != models[-1]:
                print(f"  → {model} 超出 TPM，切換備用模型…")
                continue
            raise
    raw = response.choices[0].message.content.strip()
    if raw.startswith('```'):
        raw = raw.split('\n',1)[-1].rsplit('```',1)[0].strip()
    finish_reason = response.choices[0].finish_reason
    if finish_reason == 'length':
        raise ValueError(f"Groq response truncated (finish_reason=length, {len(raw)} chars). Increase max_tokens.")
    # 移除 JSON 字串值內不合法的控制字元（保留 \t \n \r）
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
    return json.loads(raw)

# ══════════════════════════════════════════════════════════════════
#  4. URL VALIDATION
# ══════════════════════════════════════════════════════════════════
def check_url(url, timeout=6):
    """驗證 URL 是否存在；HEAD 被拒（403/405）時改用 GET 確認"""
    if not url or not url.startswith('http'):
        return False
    headers = {'User-Agent': 'Mozilla/5.0'}
    for method in ('HEAD', 'GET'):
        try:
            req = urllib.request.Request(url, method=method, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status < 400
        except urllib.error.HTTPError as e:
            _CHECK_URL_STATE['last_code'] = e.code
            if method == 'HEAD' and e.code in (403, 405):
                continue  # HEAD 被拒，試 GET
            return False
        except Exception:
            _CHECK_URL_STATE['last_code'] = None
            return False
    return False

_CHECK_URL_STATE = {'last_code': None}
# 11-16：1116 試跑 FT、Tech in Asia 等站對機器人回 401/403，validate_sources 把來源清空、
# downgrade_unsourced 再降 noise，畫面出現「真實標題的 noise 卡、來源—」。網址若原封不動出現在
# 當天素材（來自 RSS 或 Google News 解碼），代表是真實文章，只是擋爬蟲 → 保留來源。
BOT_BLOCK_CODES = (401, 403, 429, 451)
_MATERIAL_URLS = set()

def validate_sources(data):
    """驗證所有 NewsItem 的 source URL；失效者清空 source/source_label。
    例外：網址在當天素材中（_MATERIAL_URLS）且失敗原因是 401/403/429/451（擋爬蟲）時保留。"""
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            url = item.get('source', '')
            if not url or not isinstance(url, str):
                continue
            _CHECK_URL_STATE['last_code'] = None
            if check_url(url):
                print(f"  ✓ {url[:60]}")
            elif _CHECK_URL_STATE.get('last_code') in BOT_BLOCK_CODES and _norm_url(url) in _MATERIAL_URLS:
                print(f"  ✓ 擋爬蟲（HTTP {_CHECK_URL_STATE['last_code']}）但網址出自當天素材，保留：{url[:60]}")
            else:
                print(f"  ✗ 無效 URL，已清空：{url[:60]}")
                item['source'] = ''
                item['source_label'] = '—'

# 日期幻覺：body 聲稱發表/發布年份比當前年份早 2 年以上 → 舊論文/舊事件混入，降評
_STALE_YEAR_THRESHOLD = NOW.year - 1  # e.g. 2026 → 禁止 2024 以前的「發表於」年份
_STALE_DATE_PAT = re.compile(
    r'(?:發表於|發布於|公布於|於)\s*(20\d{2})\s*年',
    re.IGNORECASE
)

FORBIDDEN_PATS = [
    # 只攔「根據報導，」這種無具名來源的空泛歸因；「根據 Tobias Mann 的報導」
    # 「根據MarketScale的報導」等具名記者/媒體屬正常新聞寫法，不得誤殺
    # （2026-07-13 診斷：舊 pattern 根據.{0,25}報導 連具名歸因一起翻殺 core 卡）
    re.compile(r'根據報導[，,。]'),
    re.compile(r'已.{0,4}被多家.{0,15}公司採用.{0,10}包括'),
    re.compile(r'預計在20\d\d年底前將達到每月'),
    re.compile(r'正在助力.{0,20}的發展'),
    re.compile(r'將繼續增加'),
    re.compile(r'例如.{0,8}客戶將可以使用'),
    # 跨條目模板句（換湯不換藥）
    re.compile(r'業界第一個全堆棧安全系統'),
    re.compile(r'提供高性能和低延遲的.{0,10}解決方案'),
    re.compile(r'截至20\d\d年\d+月.{0,20}已經與超過\d+家公司合作'),
    re.compile(r'將在未來繼續推出更多的.{0,20}產品'),
    re.compile(r'表明了其在.{0,20}的重視'),
    # impact 欄位模板偵測
    re.compile(r'的供應鏈影響是正面的'),
    re.compile(r'它可以增加.{1,20}的.{1,20}能力和市場份額'),
    # 放寬：「需求」二字改為可有可無，「的」在「正面(的)影響」中改為可有可無
    re.compile(r'對下游的.{1,30}(?:需求)?產生正面的?影響'),
    re.compile(r'競爭對手.{1,30}難以跟上.{1,20}的技術進步'),
    # 「可能會對…產生重大(的)影響」骨架（零資訊萬用句，任何新聞都套得上）
    re.compile(r'可能會對.{1,30}產生重大的?影響'),
    # 空洞能力描述套話（無具體新聞事件）
    re.compile(r'人工智慧(?:可以|能夠|將可以).{0,20}(?:提高|改善|增強|優化).{0,20}(?:性能|效率|可靠性|安全性)'),
    re.compile(r'AI(?:可以|能夠|將可以).{0,20}(?:提高|改善|增強|優化).{0,20}(?:性能|效率|可靠性|安全性)'),
    # 廣泛採用預測套話（無具體公司/數字）
    re.compile(r'預計在20\d\d年.{0,10}前.{0,10}(?:被廣泛|大規模)(?:採用|应用|应用)'),
    re.compile(r'(?:廣泛|大規模)採用.{0,20}預計在20\d\d'),
    # 「等公司已經開始使用/採用 AI 技術」幻覺採用聲明
    re.compile(r'等(?:公司|企業).{0,10}已(?:經|).{0,10}(?:開始使用|採用|导入|導入).{0,20}(?:人工智慧|AI|技術)'),
    re.compile(r'(?:已|開始).{0,5}(?:廣泛|大量).{0,10}(?:使用|採用|部署).{0,10}(?:人工智慧|AI)技術'),
    # 通用經濟影響套話（任何公司新聞都套得上，非具體事實）
    re.compile(r'提高.{0,4}(?:服務)?(?:質量|品質).{0,4}和降低.{0,4}(?:服務)?價格'),
    re.compile(r'創造大量的?就業機會'),
    re.compile(r'投資者應該關注.{0,20}(?:市場的)?發展'),
    re.compile(r'產生競爭壓力.{0,10}迫使'),
    # 幻覺成長率套話（「X業務正在快速增長，該公司預計在20XX年底前收入增加N%」，數字通常無來源）
    re.compile(r'業務.{0,4}正在(?:快速)?增長.{0,15}(?:預計|预计).{0,15}(?:在)?20\d\d年.{0,4}底?前.{0,20}(?:收入|營收).{0,4}增加\d+%'),
    # insight/「注意方向」萬用競爭對手負面影響套話（任何公司都套得上，非具體推論）
    re.compile(r'對其競爭對手的.{0,15}(?:業務)?產生(?:負面)?影響'),
    re.compile(r'可能會(?:增加|提升).{0,15}業務收入.{0,10}並且可能會對'),
]

def _contains_stale_date(text: str) -> bool:
    """body 中「發表於 20XX 年」的 XX 早於去年 → 日期幻覺"""
    for m in _STALE_DATE_PAT.finditer(text):
        if int(m.group(1)) < _STALE_YEAR_THRESHOLD:
            return True
    return False

def _drop_matching_sentences(text, pats):
    """把 text 中命中任一 pat 的句子刪除，保留其餘句子。
    回傳 (清理後文字, 是否有刪除)。用 (?<=[。！？]) 保留句尾標點切句，
    比照 fix_protagonist_as_competitor 的切句寫法。無句尾標點時整段視為一句。"""
    if not text:
        return text, False
    sentences = re.split(r'(?<=[。！？])', text)
    kept = []
    dropped = False
    for sent in sentences:
        if sent and any(pat.search(sent) for pat in pats):
            dropped = True
            continue
        kept.append(sent)
    return ''.join(kept).strip(), dropped

def downgrade_forbidden_phrases(data):
    """body/insight 含禁句 → 只刪除命中的句子、保留卡片（套話是生成端習慣，不代表新聞為假）；
    刪句後 body 若過短/低品質才降級（→opp，非 noise）。日期幻覺 → 降 opp。
    impact 含模板 → 清除 impact（無論 rating）。"""
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            body = item.get('body', '')
            impact = item.get('impact') or ''
            insight = item.get('insight') or ''
            if item.get('rating') != 'noise':
                # 日期幻覺：body 聲稱 2 年前的「發表於」年份 → 降 opp（不再整卡 noise）
                if _contains_stale_date(body):
                    print(f"  ↓ 日期幻覺→opp：{item.get('title','')[:50]}")
                    item['rating'] = 'opp'
                elif _reporting():
                    # 12-07 A：判定模式——命中禁句的句子只記違規，交整卡重寫
                    for f_, txt_ in (('body', body), ('insight', insight)):
                        for sent in re.split(r'(?<=[。！？])', txt_ or ''):
                            if sent.strip() and any(pat.search(sent) for pat in FORBIDDEN_PATS):
                                _viol(item, 'forbidden_phrases', f_, sent.strip(), '命中禁句（套話）')
                else:
                    # 禁句：只刪除命中的句子，保留卡片
                    new_body, body_dropped = _drop_matching_sentences(body, FORBIDDEN_PATS)
                    if body_dropped:
                        item['body'] = new_body
                        print(f"  ✂ 禁句刪句（保留卡片）：{item.get('title','')[:50]}")
                    # insight（注意方向）只有1句（LLM prompt規定），跟body不同——body刪掉1句
                    # 套話還有其他句子撐住，insight刪掉那1句就整欄變空字串，前端會判定「沒有insight」
                    # 而整塊不顯示，信件模板卻沒做同樣判斷，兩邊顯示不一致，使用者才會看到內容缺失。
                    # 修法：只有在刪句後insight還有剩才套用，刪空就保留原句——寧可套話也不要真空
                    new_insight, insight_dropped = _drop_matching_sentences(insight, FORBIDDEN_PATS)
                    if insight_dropped and new_insight.strip():
                        item['insight'] = new_insight
                        print(f"  ✂ insight 禁句刪句：{item.get('title','')[:50]}")
                    elif insight_dropped:
                        print(f"  ⚠ insight 禁句刪句後會變空，保留原句：{item.get('title','')[:50]}")
                    # 刪句後 body 若變得過短/低品質，才走降級（→opp，非 noise）
                    if (body_dropped or insight_dropped) and _body_is_low_quality(item.get('body', '')):
                        print(f"  ↓ 禁句刪句後 body 過短→opp：{item.get('title','')[:50]}")
                        item['rating'] = 'opp'
            if impact:
                for pat in FORBIDDEN_PATS:
                    if pat.search(impact) and _reporting():
                        _viol(item, 'forbidden_phrases', 'impact', impact, 'impact 命中模板句')
                        break
                    if pat.search(impact):
                        print(f"  ✕ 模板 impact 清除：{item.get('title','')[:50]}")
                        item['impact'] = None
                        break

def fix_protagonist_as_competitor(data):
    """主角矛盾修正：title/body 中明確列為投資方或受益方的公司，不得在 impact 中被稱為競爭對手。
    偵測到矛盾時清除 impact 中包含該公司的那句話（以句號切割逐句判斷）。"""
    COMPETITOR_PATS = re.compile(r'競爭對手|對手如|對手包括|競爭者如|競爭者包括')
    MAJOR_COS = ['三星','samsung','sk hynix','海力士','hynix','micron','美光',
                 'nvidia','tsmc','台積電','intel','amd','arm','qualcomm','高通',
                 'microsoft','google','meta','amazon','apple','openai','anthropic']
    count = 0
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            impact = item.get('impact') or ''
            if not impact or not COMPETITOR_PATS.search(impact):
                continue
            title_body = (item.get('title','') + ' ' + item.get('body','')).lower()
            sentences = re.split(r'(?<=[。！？])', impact)
            new_sentences = []
            changed = False
            for sent in sentences:
                if not COMPETITOR_PATS.search(sent):
                    new_sentences.append(sent)
                    continue
                # 找 impact 這句裡的公司名
                conflict = False
                for co in MAJOR_COS:
                    if co in sent.lower() and co in title_body:
                        # 這間公司在 title/body 是主角，卻在 impact 被當競爭對手
                        conflict = True
                        print(f"  ✕ 主角矛盾移除：'{sent.strip()[:60]}' ({co} 是主角)")
                        break
                if not conflict:
                    new_sentences.append(sent)
                elif _reporting():
                    # 12-07 A：判定模式只記違規
                    _viol(item, 'protagonist_as_competitor', 'impact', sent.strip(), '主角被寫成競爭對手／受損方')
                    new_sentences.append(sent)
                else:
                    changed = True
                    count += 1
            if changed:
                item['impact'] = ''.join(new_sentences).strip() or None
    if count == 0:
        print("  → 主角矛盾檢核通過")
    else:
        print(f"  → 共修正 {count} 筆主角矛盾 impact")

def strip_noise_impact(data):
    """所有 noise 條目的 impact 欄位設為 None，避免模板框出現在前端"""
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            if item.get('rating') == 'noise' and item.get('impact'):
                item['impact'] = None

def remove_cross_item_url_duplicates(data):
    """跨分類同一來源網址（正規化後）完全相同 → 只保留一張，其餘整筆移除
    （使用者拍板：重複內容完全不再出現，不只是降評，比照 remove_repeated_stories）。
    保留優先序：rating 較高者優先（core > opp > noise）；同 rating 時，
    若某張在 hw 分類且 title+body 命中 HW_MUST_CONTAIN 則 hw 優先，
    否則保留先出現者（依走訪順序 hw→corp→app，同分類內依原順序，判準明確不留裁量）。
    僅處理「同 URL」完全重複；body 相似但 URL 不同者維持
    downgrade_cross_item_duplicates 的降評行為，不整筆移除，避免誤殺不同事件。
    移除後若分類全空，補標準佔位卡（沿用 make_placeholder_item）。"""
    RATING_ORDER = {'core': 2, 'opp': 1, 'noise': 0}
    groups = {}
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            u = _norm_url(item.get('source', ''))
            if u:
                groups.setdefault(u, []).append((section, item))

    keep_id = {}
    for u, entries in groups.items():
        if len(entries) < 2:
            continue
        best = entries[0]
        best_score = None
        for entry in entries:
            section, item = entry
            rating_score = RATING_ORDER.get(item.get('rating'), 0)
            combined = item.get('title', '') + item.get('body', '')
            hw_fit = 1 if (section == 'hw' and HW_MUST_CONTAIN.search(combined)) else 0
            score = (rating_score, hw_fit)
            if best_score is None or score > best_score:
                best_score = score
                best = entry
        keep_id[u] = id(best[1])

    removed_count = 0
    for section in ['hw', 'corp', 'app']:
        items = data.get(section, [])
        kept = []
        for item in items:
            u = _norm_url(item.get('source', ''))
            if u and u in keep_id and id(item) != keep_id[u]:
                print(f"  ✂ 跨分類同網址重複移除：[{section}] {item.get('title','')[:50]}")
                removed_count += 1
                continue
            kept.append(item)
        if not kept and items:
            kept.append(make_placeholder_item(section))
            print(f"  ＋ {section} 分類移除後全空，補標準佔位卡")
        data[section] = kept
    if removed_count == 0:
        print("  → 跨分類同網址重複檢核通過")

def downgrade_cross_item_duplicates(data):
    """跨條目 body+insight bigram 相似度 > 55% → 後者降評→noise"""
    all_items = []
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            all_items.append(item)

    for i in range(len(all_items)):
        if all_items[i].get('rating') == 'noise':
            continue
        text_i = all_items[i].get('body', '') + (all_items[i].get('insight') or '')
        bi_i = _cjk_bigrams(text_i)
        for j in range(i + 1, len(all_items)):
            if all_items[j].get('rating') == 'noise':
                continue
            text_j = all_items[j].get('body', '') + (all_items[j].get('insight') or '')
            bi_j = _cjk_bigrams(text_j)
            if bi_i and bi_j and len(bi_i) > 5 and len(bi_j) > 5:
                overlap = len(bi_i & bi_j) / min(len(bi_i), len(bi_j))
                if overlap > 0.55:
                    print(f"  ↓ 跨條目重複降評→opp：{all_items[j].get('title','')[:50]} (overlap {overlap:.0%})")
                    all_items[j]['rating'] = 'opp'

PLACEHOLDER_SECTION_NAMES = {'hw': '晶片', 'corp': '巨頭', 'app': '應用'}

def make_placeholder_item(section):
    """程式生成標準佔位卡，結構仿照 LLM 版「今日無相關…新聞」noise 卡"""
    name = PLACEHOLDER_SECTION_NAMES.get(section, '')
    return {
        "title": f"今日無相關{name}新聞",
        "layer": "",
        "body": f"今日無相關{name}新聞。",
        "impact": "",
        "rating": "noise",
        "insight": "",
        "source_label": "",
        "source": "",
    }

def _is_placeholder(item):
    """無來源網址且標題為「今日無…」「本日無…」句式的 noise 佔位卡"""
    title = item.get('title', '')
    return (not (item.get('source') or '').strip()
            and ('今日無' in title or '本日無' in title))

def remove_repeated_stories(data, recent_titles):
    """生成後 title-level 去重：LLM 改寫標題繞過 NO-REPEAT 指令時的最後一道 guard。
    用 CJK bigram + 英文詞混合 token 比對（修正中文無空格全盲問題），
    重疊率 ≥50% → 直接自當日資料移除（使用者拍板：
    同一篇文章只分析一次，重複的完全不再出現）。分類被移除到全空時補標準佔位卡。
    絕對重疊門檻動態化：短標題（雙方 token 數較小者 <6）overlap≥3 時重疊率
    輕易衝到 75% 而結構性偏鬆，故短標題要求 overlap≥4；token 數 ≥6 維持原本 overlap≥3。
    另外，標題正規化後完全相同（去空白/大小寫）一律視為重複，避免短標題因 token
    數過少而永遠無法達到 overlap≥4 的邊界情況漏放重複稿。"""
    if not recent_titles:
        return
    recent_norm = [_title_tokens(rt) for rt in recent_titles]
    recent_exact = {re.sub(r'\s+', '', rt).lower() for rt in recent_titles if rt}
    for section in ['hw', 'corp', 'app']:
        if section not in data:
            continue
        kept = []
        for item in data.get(section, []):
            if _is_placeholder(item):
                kept.append(item)  # 佔位卡天天同句式，不參與跨日比對
                continue
            title = item.get('title', '')
            title_exact = re.sub(r'\s+', '', title).lower()
            t_tokens = _title_tokens(title)
            is_dup = False
            if title_exact and title_exact in recent_exact:
                is_dup = True
            elif t_tokens:
                for rn in recent_norm:
                    if not rn:
                        continue
                    overlap = len(t_tokens & rn)
                    min_len = min(len(t_tokens), len(rn))
                    if min_len == 0:
                        continue
                    required_overlap = 4 if min_len < 6 else 3
                    if overlap >= required_overlap and overlap / min_len >= 0.5:
                        is_dup = True
                        break
            if is_dup:
                print(f"  ✂ 跨日重複移除：{title[:60]}")
            else:
                kept.append(item)
        if not kept and data.get(section):
            kept.append(make_placeholder_item(section))
            print(f"  ＋ {section} 分類移除後全空，補標準佔位卡")
        data[section] = kept

def drop_stale_placeholders(data):
    """佔位卡攔截：分類內已有至少一張有來源網址的真實卡片時，
    移除該分類所有無來源網址的 noise 佔位卡（防 LLM 佔位卡與真實卡並存）"""
    for section in ['hw', 'corp', 'app']:
        items = data.get(section, [])
        if not any((it.get('source') or '').strip() for it in items):
            continue  # 無真實卡，佔位卡保留
        kept = [it for it in items
                if not (it.get('rating') == 'noise'
                        and not (it.get('source') or '').strip())]
        removed = len(items) - len(kept)
        if removed:
            print(f"  ✂ {section} 移除 {removed} 張與真實卡並存的無來源 noise 佔位卡")
            data[section] = kept


# 確定性幻覺 pattern：兩類最常見的 Llama 幻覺結構（模組層級，供 downgrade_hallucination_patterns
# 與 validate_body 的二次佐證共用，避免同一份判準複製兩份導致日後改一邊漏一邊）
HALLUCINATION_PATTERNS = [
    # 跨公司採用幻覺：「已被 Google/Microsoft/… 採用」
    (r'已(?:被|經).{0,25}(?:Google|Microsoft|Amazon|Meta|Apple|Nvidia|AMD).{0,25}採用',
     '跨公司採用幻覺'),
    (r'(?:Google|Microsoft|Amazon|Meta|Apple|Nvidia|AMD).{0,25}已(?:採用|導入|使用)',
     '跨公司採用幻覺'),
    # 產能模板幻覺：「每月X個單位/晶圓的產能」套用在非晶圓廠公司上
    (r'每月\d[\d,]*\s*(?:個|萬|千)\s*(?:單位|晶圓)',
     '非晶圓廠產能模板幻覺'),
]

def downgrade_hallucination_patterns(data):
    """pattern-based 幻覺攔截：兩類最常見的 Llama 幻覺結構"""
    count = 0
    for sec in ['hw', 'corp', 'app']:
        for item in data.get(sec, []):
            if item.get('rating') not in ('core', 'opp'):
                continue
            body = item.get('body', '')
            for pat, reason in HALLUCINATION_PATTERNS:
                if re.search(pat, body):
                    item['rating'] = 'noise'
                    count += 1
                    print(f"  ↓ 幻覺pattern→noise：{item['title'][:50]}（{reason}）")
                    break
    if count == 0:
        print("  → 幻覺 pattern 檢核通過")
    else:
        print(f"  → 共攔截 {count} 筆")


# HW 區段不屬半導體/GPU/HBM/CoWoS/封裝/晶圓廠相關 → 降噪（自舊副本 v2.x 移植）
HW_MUST_CONTAIN = re.compile(
    r'TSMC|台積|CoWoS|HBM|OSAT|封裝|晶圓|半導體|GPU|ASIC|AI.?chip|Nvidia|AMD|晶片|'
    r'HBM|Micron|SK.?Hynix|三星|Samsung|chiplet|wafer|fab|foundry|N\d[nN]|先進封裝|'
    r'資料中心|data.?center|datacenter|電力|算力|GW|MW|AI.?infrastructure|基礎設施',
    re.IGNORECASE
)
def downgrade_hw_offtopic(data):
    """hw 區若 title+body 不含半導體/封裝/HBM/GPU 關鍵字 → noise"""
    for item in data.get('hw', []):
        if item.get('rating') == 'noise':
            continue
        combined = item.get('title','') + item.get('body','')
        if not HW_MUST_CONTAIN.search(combined):
            print(f"  ↓ HW 跑偏降評→opp：{item.get('title','')[:60]}")
            item['rating'] = 'opp'

# body 幻覺偵測：無來源預測數字（未來+%）且無財報錨點 → noise（自舊副本 v2.x 移植）
HALLUC_PAT = re.compile(r'(預計|估計|預期|將在未來).{0,15}(增加|成長|上升|達到).{0,8}\d+%')
ANCHOR_PAT = re.compile(r'(財報|報告|Q[1-4]|法說|Earnings|季報|年報|白皮書|聲明|宣布)')
def downgrade_hallucinated(data):
    """body 含無來源預測數字（未來+%）且無財報錨點 → noise"""
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            if item.get('rating') == 'noise':
                continue
            body = item.get('body', '')
            if HALLUC_PAT.search(body) and not ANCHOR_PAT.search(body):
                print(f"  ↓ 幻覺預測降評→noise：{item.get('title','')[:60]}")
                item['rating'] = 'noise'

def _has_deterministic_hallucination_signal(body: str) -> bool:
    """重跑 HALLUCINATION_PATTERNS／HALLUC_PAT+ANCHOR_PAT 這兩組確定性 pattern，
    供 validate_body 二次佐證用——LLM 單方面說「摘要裡找不到對應」不足以砍掉有來源
    URL 的核心新聞（摘要被截斷是常態，找不到≠捏造），需同時命中確定性紅旗才降評。"""
    if not body:
        return False
    for pat, _reason in HALLUCINATION_PATTERNS:
        if re.search(pat, body):
            return True
    if HALLUC_PAT.search(body) and not ANCHOR_PAT.search(body):
        return True
    return False


def validate_body(data, news_by_cat):
    """LLM 二次驗證：body 聲明是否能在原始 RSS 摘要中找到支撐。
    ⚠ 2026-07-13 修正：入參從合併字串改為 {'hw':str,'corp':str,'app':str} 分類字典。
    舊版把三桶合併後才截 [:2500]，corp/app 素材幾乎必落在截點之外——LLM 驗證時
    實際上只看得到 hw 的摘要，corp/app 的 core 卡在其眼中「摘要中找不到對應文字」
    而被系統性誤判幻覺翻 noise（7/10 僅 hw 倖存、7/11-7/13 全滅的主因之一）。
    改為：只擷取「有 core/opp 待驗條目」的分類，各分類均分 3000 字預算，
    保證每個受驗分類的素材都出現在 LLM 眼前。"""
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    items = [
        {"sec": sec, "title": item["title"], "body": item.get("body", "")}
        for sec in ['hw', 'corp', 'app']
        for item in data.get(sec, [])
        if item.get("rating") in ("core", "opp")
    ]
    if not items:
        print("  → body 聲明驗證：無 core/opp 條目"); return

    cats_present = [c for c in ['hw', 'corp', 'app'] if any(it['sec'] == c for it in items)]
    per_cat_budget = 3000 // max(len(cats_present), 1)
    news_short = "\n\n".join(
        f"【{c} 分類摘要】\n{(news_by_cat.get(c) or '')[:per_cat_budget]}"
        for c in cats_present
    )
    items_json = json.dumps(items, ensure_ascii=False)
    prompt = (
        "以下是今日 RSS 新聞摘要（原始來源）：\n"
        f"---\n{news_short}\n---\n\n"
        "以下是根據這些摘要生成的新聞條目。請逐一檢查每條的 body，"
        "只針對下列兩種「最明確的捏造型態」判斷，其餘一律放行（避免誤殺紮實內容）：\n"
        "1. body 中是否聲稱 Google/Microsoft/Amazon/Meta/Apple 等大公司「已採用/已使用」某技術，"
        "但摘要中完全未提及該公司作為客戶或夥伴（跨公司採用聲稱）？→ downgrade=true\n"
        "2. body 中是否出現「每月X個單位/晶圓的產能」或明顯捏造的產能/財務數字，"
        "且摘要中未出現此數字、或該公司並非晶圓廠？→ downgrade=true\n"
        "重要：只要 body 有具體事實但摘要（已被截斷）中找不到逐字對應，"
        "不算幻覺，一律 downgrade=false——摘要是節錄，內容比摘要更詳細屬正常。\n"
        f"條目：{items_json}\n"
        '只輸出純JSON陣列：[{"title":"原標題","downgrade":true或false}]'
    )
    try:
        _groq_wait_window()
        resp = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            reasoning_effort="low",
            messages=[
                {"role": "system", "content": "只輸出純JSON陣列，不加說明或markdown。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1, max_tokens=500,
        )
        _groq_mark(resp)
        raw = resp.choices[0].message.content.strip()
        if raw.startswith('```'):
            raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
        raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
        fixes = json.loads(raw)
        count = 0
        for fix in fixes:
            if fix.get('downgrade'):
                for sec in ['hw', 'corp', 'app']:
                    for item in data.get(sec, []):
                        if item['title'] == fix['title']:
                            # LLM 單方面說捏造不夠：摘要被截斷是常態，找不到逐字對應
                            # ≠捏造。需同時命中確定性幻覺 pattern 才真的降評，否則只記錄
                            # LLM 的懷疑、保留原評級（07-23 core 0 則事件的修法）。
                            if _has_deterministic_hallucination_signal(item.get('body', '')):
                                item['rating'] = 'opp'
                                count += 1
                                print(f"  ↓ body聲明疑似捏造→opp：{item['title'][:50]}")
                            else:
                                print(f"  ⚠ LLM懷疑捏造但無確定性佐證，保留原評級：{item['title'][:50]}")
        if count == 0:
            print("  → body 聲明驗證通過")
        else:
            print(f"  → 共降評 {count} 筆")
    except Exception as e:
        print(f"  → body 驗證失敗（略過）：{e}")


def downgrade_unsourced(data):
    """沒有 source URL 但評為 core/opp 的條目降級為 noise，防止幻覺混入"""
    count = 0
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            if item.get('rating') in ('core', 'opp') and not item.get('source', '').strip():
                item['rating'] = 'noise'
                count += 1
    if count:
        print(f"  → {count} 筆無來源條目已降級為 noise")

def _cjk_bigrams(text):
    cjk = [c for c in text if '一' <= c <= '鿿']
    return {(cjk[i], cjk[i+1]) for i in range(len(cjk)-1)}

def _cjk_prefix(text, n=5):
    return ''.join(c for c in text if '一' <= c <= '鿿')[:n]

# 具名事實偵測：兩個連續大寫開頭英文單字（如 Google Cloud / Intesa Sanpaolo）
# 或命中精簡常見科技新聞地名清單 → 視為具備具名地名/機構的具體事實
# （對齊 make_prompt RULES：1 個具體事實(含地名) + 1 個具名主體即達標，
#  不應只認阿拉伯數字，避免合格內容被 _body_is_low_quality 誤殺）
# ⚠ 2026-07-08 補強：排除英文常見冠詞/代名詞開頭（The/This/That/A/An/Our/Their/Its等）
# 起首的兩字組——這類是句子語法產物（如 "The Company"／"The Google Team"），
# 不代表真的具名實體，若不排除會讓空泛英文句子誤判為「已有具體事實」而放行。
# ⚠ 2026-07-13 修正：開頭錨點 \b 改為 (?<![A-Za-z])——Python unicode regex 下
# CJK 字元也算 \w，「根據Shoppe Black的報導」這種中文緊貼英文專有名詞的寫法
# \b 不成立導致完全匹配失敗（連 07-08 動機案例「由Intesa Sanpaolo遷移」都漏抓），
# 造成 7/11-7/13 合格 core 卡被 _body_is_low_quality 連環誤殺。
# 另補 CamelCase 單字品牌名（OpenAI/ChatGPT/MarketScale/DeepSeek），
# 這類實體只有一個「單字」，舊的「兩個連續大寫詞」判準永遠抓不到。
NAMED_ENTITY_PAT = re.compile(
    r'(?<![A-Za-z])(?!(?:The|This|That|These|Those|A|An|Our|Their|Its|His|Her|My|Your)\s)'
    r'[A-Z][a-zA-Z]+\s+[A-Z][a-zA-Z]+|'
    r'(?<![A-Za-z])[A-Z][a-z]+[A-Z][a-zA-Z]*|'
    r'都靈|米蘭|東京|首爾|矽谷|新加坡|深圳|北京|上海|香港|台北|倫敦|紐約|柏林|巴黎|'
    r'阿姆斯特丹|杜拜|雪梨|多倫多|奧斯汀|班加羅爾|不丹|'
    r'Turin|Milan|Tokyo|Seoul|Silicon Valley|Beijing|Shenzhen|Shanghai|Hong Kong|'
    r'Taipei|London|New York|Berlin|Amsterdam|Dubai|Singapore|Sydney|Toronto|'
    r'Austin|Bangalore|Bhutan'
)

# 具體數字判準（%, $, 億, 倍, 具體數量；含中文數字如「四個」「第一」）——
# 抽成共用常數，供 _body_is_low_quality 與 _impact_is_shallow 共用同一套
# 「重疊率+具體性」判準，不另開一套邏輯（2026-08-03）。
NUMBER_PAT = re.compile(
    r'\d|%|億|兆|倍|萬|百億|千億|[一二三四五六七八九十兩]+[個家款次項座台支波批輪席人年月日]|第[一二三四五六七八九十]'
)

def _body_is_low_quality(body: str) -> bool:
    """True = body 不達標（重複句 or 無具體數字/具名地名機構 or 過短無分析）"""
    if not body or len(body) < 40:
        return True
    sentences = [s.strip() for s in re.split(r'[。！？]', body) if len(s.strip()) > 8]
    for i in range(len(sentences)):
        for j in range(i + 1, len(sentences)):
            # 字元集重疊率 > 65%（原有）
            s1, s2 = set(sentences[i]), set(sentences[j])
            if len(s1 & s2) / max(len(s1), len(s2), 1) > 0.65:
                return True
            # CJK bigram 重疊率 > 55%（相同主題換句話說；07-23 前為 0.45，
            # 「同主題不同事實」如營收句vs利潤句常在 45-50% 踩線誤殺，故放寬）
            b1, b2 = _cjk_bigrams(sentences[i]), _cjk_bigrams(sentences[j])
            if b1 and b2 and len(b1 & b2) / max(len(b1), len(b2), 1) > 0.55:
                return True
    # 2+ 句共用相同前 5 個中文字 → 主語重複
    prefixes = [_cjk_prefix(s) for s in sentences if len(_cjk_prefix(s)) >= 5]
    if len(prefixes) != len(set(prefixes)):
        return True
    # core/opp body 必須含數字（%, $, 億, 倍, 具體數量；含中文數字如「四個」「第一」）
    # 或具名地名/機構（NAMED_ENTITY_PAT）——兩者擇一即達標，對齊 make_prompt RULES
    if not NUMBER_PAT.search(body) and not NAMED_ENTITY_PAT.search(body):
        return True
    return False

# 2026-08-03 新增：impact 品質關卡。動機——Oracle/Gemini 案例（body 講
# 「為客戶提供了更多的AI選擇」，impact 只把「選擇」換句話說成「能力」「選擇」
# 重講一次）被評為 core，但 impact 沒有任何供應鏈影響分析的新資訊，導致
# 「冷」判定（前端 coreCount）失真——看起來不冷，實際上沒有分析價值。
# 判準沿用 _body_is_low_quality 同一套「重疊率+具體性」思路，但分母改用
# impact 自身的 bigram 數（而非 _body_is_low_quality 句對句用的對稱 max
# 分母）：impact 通常遠短於 body，若用對稱分母，重疊會被 body 的長度稀釋
# 到抓不到（Oracle 案例對稱比僅 0.14，但 impact 有 24% 的內容字面重複自
# body，用單向 containment 分母才抓得到）。門檻 0.20 是拿
# data/history.json 全量 core/opp 回測校準出來的，見
# scripts/README 或 dev log；不是憑感覺調的。
IMPACT_OVERLAP_THRESHOLD = 0.20

def _impact_is_shallow(body: str, impact: str) -> bool:
    """True = impact 只是 body 的換句話說，沒有獨立供應鏈影響分析價值。
    條件：(a) impact 與 body 的 CJK bigram 單向包含率（重疊 bigram數 /
    impact 自身 bigram 數）> IMPACT_OVERLAP_THRESHOLD，且 (b) impact 本身
    沒有補充具體數字（NUMBER_PAT）也沒有具名實體/地名（NAMED_ENTITY_PAT）
    ——兩者都缺，代表 impact 沒有跳脫 body 既有內容，純屬重講一次。"""
    if not impact or len(impact) < 10:
        return False
    b1, b2 = _cjk_bigrams(body), _cjk_bigrams(impact)
    if not b2:
        return False
    containment = len(b1 & b2) / len(b2)
    if containment <= IMPACT_OVERLAP_THRESHOLD:
        return False
    if NUMBER_PAT.search(impact) or NAMED_ENTITY_PAT.search(impact):
        return False
    return True

def downgrade_shallow_impact(data):
    """impact 只是 body 換句話說（無獨立分析價值）的 core 條目降級為 opp。
    比照 downgrade_low_quality 的降級模式：只降評級，不刪除、不清空 impact，
    讓「冷」判定的 coreCount 反映真實分析價值。"""
    count = 0
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            if item.get('rating') == 'core' and _impact_is_shallow(item.get('body', ''), item.get('impact', '')):
                item['rating'] = 'opp'
                count += 1
    if count:
        print(f"  → {count} 筆 impact 只是 body 換句話說（無獨立分析）已降級為 opp")
    else:
        print("  → impact 品質檢核通過")

def downgrade_low_quality(data):
    """body 重複或無具體數字的 core/opp 條目降級為 noise"""
    count = 0
    for section in ['hw', 'corp', 'app']:
        for item in data.get(section, []):
            if item.get('rating') == 'core' and _body_is_low_quality(item.get('body', '')):
                item['rating'] = 'opp'
                count += 1
    if count:
        print(f"  → {count} 筆低品質 body（重複句/無數字）已降級為 opp")
    else:
        print("  → body 品質檢核通過")

# ══════════════════════════════════════════════════════════════════
#  4b. FACT AUDIT（方案 B，FACT_CHECK_MODE）
#  卡片 body/insight 的數字＋單位、年份、日期、型號，逐一到該卡 source 網址
#  對應的素材原文（news_by_cat 裡同一條，含標題）找出處。找不到＝疑似補寫；
#  格式換算做不到（例如原文數字在但量級寫法不同）＝無法判定，不算違規。
#  白名單：今天日期、今年年份、本月月份、素材標題（標題本來就在素材內）；近 7 天日期列無法判定。
#  log 模式只寫 RUN_STATS['fact_audit']，絕不改卡片與評級。
# ══════════════════════════════════════════════════════════════════
_FA_NUM_WORDS = {
    'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
    'eight': 8, 'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'fifteen': 15,
    'twenty': 20, 'thirty': 30, 'forty': 40, 'fifty': 50, 'hundred': 100,
    'dozen': 12, 'half': 0.5, 'single': 1, 'double': 2, 'triple': 3,
}
_FA_EN_SCALE = {'thousand': 1e3, 'k': 1e3, 'million': 1e6, 'mn': 1e6, 'm': 1e6,
                'billion': 1e9, 'bn': 1e9, 'b': 1e9, 'trillion': 1e12, 'tn': 1e12, 't': 1e12}
_FA_ZH_SCALE = {'千': 1e3, '萬': 1e4, '億': 1e8, '兆': 1e12}
_FA_MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
_FA_WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
# 卡片單位 → 原文可能寫法（小寫、比對時忽略空白與連字號）
_FA_UNITS = [
    (r'%|％|個百分點', ['%', 'percent', 'per cent', 'percentage point', 'pct']),
    (r'TOPS', ['tops']),
    (r'[TPE]?FLOPS', ['flops', 'tflops', 'pflops', 'eflops']),
    (r'奈米|nm', ['nm', 'nanometer', 'nanometre', 'nano']),
    (r'英吋|吋|英寸|寸', ['inch', 'in.', '"', '”', "''"]),
    (r'[KMGTP]B', None),     # None：原文寫同一個英文單位
    (r'[kMG]W|瓦', ['w', 'watt', 'kw', 'mw', 'gw', 'kilowatt', 'megawatt', 'gigawatt']),
    (r'[GM]Hz', None),
    (r'倍', ['x', 'times', 'fold', '×']),
    (r'核心', ['core', 'cores']),
    (r'GPU|顆GPU|張GPU', ['gpu', 'gpus']),
]
_FA_UNIT_PAT = '|'.join('(?:' + u + ')' for u, _ in _FA_UNITS)
_FA_CURRENCY = r'美元|美金|元|台幣|新台幣|歐元|日圓|日元|英鎊|人民幣|韓元|港元'
_FA_HEDGE_SRC = re.compile(r'\b(will|plans? to|planning to|is expected to|are expected to|expected to|reportedly|'
                           r'according to|rumou?red|sources? (?:say|said)|may|could|might|set to|poised to)\b', re.I)
_FA_ASSERTIVE_BODY = re.compile(r'正式(?:發表|推出|發布|發佈|宣布|宣佈|上市)|已(?:經)?(?:推出|發表|發布|上市|開賣|量產)|已於')
_FA_HEDGE_BODY = re.compile(r'預計|預期|據.{0,12}報導|傳出|傳聞|消息人士|計畫|計劃|擬|可能|有望|將')

def _fa_norm_source(text):
    t = _html_unescape(text or '').lower()
    t = re.sub(r'(\d),(\d{3})', r'\1\2', t)
    t = re.sub(r'(\d),(\d{3})', r'\1\2', t)
    for w, n in _FA_NUM_WORDS.items():
        t = re.sub(r'\b' + w + r'\b', str(n), t)
    return t

def _fa_source_numbers(src):
    """原文每個數字出現：(數值, 量級換算後數值, 後接 40 字)。
    區間（$135-145 billion、10 to 20 million）共用單位：首數字也套用後面的量級。"""
    out = []
    for m in re.finditer(r'(?<![\w.])\$?(\d+(?:\.\d+)?)', src):
        v = float(m.group(1))
        tail = src[m.end():m.end() + 40]
        sm = re.match(r'\s*-?\s*(thousand|million|billion|trillion|bn|mn|tn|k|m|b|t)\b', tail)
        if not sm:
            sm = re.match(r'\s*(?:[-–—~～]|to|and)\s*\$?\d+(?:\.\d+)?\s*-?\s*'
                          r'(thousand|million|billion|trillion|bn|mn|tn)\b', tail)
        scaled = v * _FA_EN_SCALE[sm.group(1)] if sm else v
        out.append((v, scaled, tail))
    return out

def _fa_num_in(src_nums, v):
    return any(abs(sv - v) < 1e-9 for sv, _, _ in src_nums)

_FA_UNIT_WORDS = {'gb', 'mb', 'tb', 'kb', 'pb', 'nm', 'mm', 'cm', 'km', 'w', 'kw', 'mw', 'gw', 'hz', 'khz',
                  'mhz', 'ghz', 'v', 'mv', 'kv', 'ma', 'mah', 'wh', 'kwh', 'mwh', 'gbps', 'mbps',
                  'tops', 'flops', 'tflops', 'pflops', 'inch', 'x', 'k', 'm', 'b', 't', 'g'}

def _fa_unit_window(t):
    """數字後可找單位的範圍：預設 15 字；開頭是 of 放寬到 30 字（32,768 of AMD's "Zen 6" CPU cores）。
    引號內字串與「字母＋1~2 位數」型號（Zen 6）不算另一個數字；遇其他數字、逗號、分號、句點、
    and／or／with 即截斷（防 32 GB memory and 128 cores 誤配 32 核心）。"""
    t = t[:30 if t.startswith('of ') else 15]
    t = re.sub(r'"[^"]*"|“[^”]*”', ' ', t)
    t = re.sub(r'([a-z]+) \d{1,2}(?![\d.])',
               lambda m: m.group(0) if m.group(1) in _FA_UNIT_WORDS else m.group(1) + ' ', t)
    m = re.search(r'[\d,;]|\.(?:\s|$)|\b(?:and|or|with)\b', t)
    return t[:m.start()] if m else t

def _fa_unit_supported(src_nums, v, unit):
    alts = None
    for upat, ualts in _FA_UNITS:
        if re.fullmatch(upat, unit):
            alts = ualts if ualts is not None else [unit.lower()]
            break
    alts = alts or [unit.lower()]
    for sv, _, tail in src_nums:
        if abs(sv - v) > 1e-9:
            continue
        t = _fa_unit_window(re.sub(r'^[\s\-]+', '', tail))
        for a in alts:
            if len(re.sub(r'[^a-z]', '', a)) >= 3:
                # 長單位詞：數字後視窗內以單字邊界出現即可（視窗規則見 _fa_unit_window）
                if re.search(r'(?<![a-z0-9])' + re.escape(a) + r'(?:s|es)?(?![a-z])', t):
                    return True
            elif t.startswith(a):   # x、w、%、nm、in. 等短單位維持必須緊接
                return True
    return False

def _fa_date_supported(src, month, day):
    mon = _FA_MONTHS[month - 1]
    if re.search(r'\b' + mon + r'[a-z]*\.?\s+0?' + str(day) + r'\b', src):
        return True
    if re.search(r'(?<!\d)0?' + str(month) + r'[/.-]0?' + str(day) + r'(?!\d)', src):
        return True
    if re.search(r'\b' + str(day) + r'(?:st|nd|rd|th)?\s+(?:of\s+)?' + mon, src):
        return True
    # 相對日期：today/yesterday/tomorrow 與星期幾換算成實際日期（±7 天內）
    try:
        target = NOW.replace(month=month, day=day)
    except ValueError:
        return False
    delta = (target.date() - NOW.date()).days
    if 'today' in src and delta in (0, -1):
        return True
    if 'yesterday' in src and delta in (-1, -2):
        return True
    if 'tomorrow' in src and delta in (0, 1):
        return True
    if -7 <= delta <= 7 and re.search(r'\b' + _FA_WEEKDAYS[target.weekday()] + r'\b', src):
        return True
    return False

def _fa_norm_body(text):
    """卡片文字正規化：去千分位逗號、去數字與年月日之間的空白（疑似字串以此為準）。"""
    body = re.sub(r'(?<=\d),(?=\d{3})', '', text or '')
    return re.sub(r'(?<=\d)\s+(?=[年月日])|(?<=[年月])\s+(?=\d)', '', body)

def audit_text_facts(text, source_text):
    """回傳 (suspects, undetermined)：皆為 [{'token':原字串,'kind':類別}]。"""
    src = _fa_norm_source(source_text)
    src_compact = re.sub(r'[\s\-_]', '', src)
    src_nums = _fa_source_numbers(src)
    body = _fa_norm_body(text)
    taken = [False] * len(body)
    suspects, undetermined = [], []

    def claim(m):
        if any(taken[m.start():m.end()]):
            return False
        for i in range(m.start(), m.end()):
            taken[i] = True
        return True

    def flag(lst, m, kind):
        lst.append({'token': m.group(0).strip(), 'kind': kind})

    today_md = (NOW.month, NOW.day)
    # 1) 完整日期 M月D日 / M/D
    for m in re.finditer(r'(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})日|(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])', body):
        if not claim(m):
            continue
        mo, dy = (int(m.group(2)), int(m.group(3))) if m.group(2) else (int(m.group(4)), int(m.group(5)))
        if not (1 <= mo <= 12 and 1 <= dy <= 31):
            continue
        if (mo, dy) == today_md or _fa_date_supported(src, mo, dy):
            if m.group(1) and m.group(1) not in src and m.group(1) != str(NOW.year):
                flag(suspects, m, 'year')
            continue
        # 近 7 天內的日期多半是文章發布日（RSS 素材不帶發布日，模型從別處得知），
        # 對不上也無法判定是補寫，列無法判定不算違規
        try:
            back = (NOW.date() - NOW.replace(month=mo, day=dy).date()).days
        except ValueError:
            back = -1
        if 0 < back <= 7:
            flag(undetermined, m, 'recent_date')
            continue
        flag(suspects, m, 'date')
    # 2) 型號：英文字母開頭緊接數字（Maia 300、A18、GPT-5、H100、Q3）
    for m in re.finditer(r'(?<![A-Za-z0-9])([A-Za-z][A-Za-z]*)[ \-]?(\d+(?:\.\d+)?[A-Za-z0-9]*)(?![A-Za-z0-9])', body):
        word = m.group(1)
        if re.fullmatch(_FA_UNIT_PAT, word):
            continue
        if not claim(m):
            continue
        key = re.sub(r'[\s\-_]', '', m.group(0).lower())
        if key in src_compact:
            continue
        qm = re.fullmatch(r'q([1-4])', key)
        if qm and re.search(['first', 'second', 'third', 'fourth'][int(qm.group(1)) - 1] + r'[\s-]+quarter', src):
            continue
        flag(suspects, m, 'model')
    # 3) 金額/量級：數字＋兆億萬千 或 ＋幣別 或 ＋英文量級
    for m in re.finditer(r'(\d+(?:\.\d+)?)\s*(兆|億|萬|千)?\s*(billion|million|trillion)?\s*(' + _FA_CURRENCY + r')?', body):
        zh_u, en_u = m.group(2), m.group(3)
        if not (zh_u or en_u or m.group(4)):
            # 區間共用單位：「1350–1450 億」首數字沒有單位，借用區間末尾的量級
            rm = re.match(r'\s*(?:[-–—~～至到]|to)\s*\d+(?:\.\d+)?\s*(兆|億|萬|千|billion|million|trillion)', body[m.end():], re.I)
            if not rm:
                continue
            if rm.group(1) in _FA_ZH_SCALE:
                zh_u = rm.group(1)
            else:
                en_u = rm.group(1).lower()
        if not claim(m):
            continue
        v = float(m.group(1))
        scale = _FA_ZH_SCALE.get(zh_u or '', 1) * _FA_EN_SCALE.get((en_u or '').lower(), 1)
        target = v * scale
        if any(abs(sc - target) <= 0.015 * max(target, 1) for _, sc, _ in src_nums):
            continue
        if _fa_num_in(src_nums, v):
            flag(undetermined, m, 'amount')   # 數字在、量級對不上：可能是換算寫法差異
        else:
            flag(suspects, m, 'amount')
    # 4) 數字＋規格單位
    for m in re.finditer(r'(\d+(?:\.\d+)?)\s*(' + _FA_UNIT_PAT + r')', body):
        if not claim(m):
            continue
        if _fa_unit_supported(src_nums, float(m.group(1)), m.group(2)):
            continue
        flag(suspects, m, 'spec')
    # 5) 年份
    for m in re.finditer(r'(?<!\d)((?:19|20)\d{2})(?:\s*年)?(?!\d)', body):
        if not claim(m):
            continue
        if m.group(1) in src or m.group(1) == str(NOW.year):
            continue
        flag(suspects, m, 'year')
    # 6) 月份（無日）：本月或原文有月名即可
    for m in re.finditer(r'(?<!\d)(\d{1,2})月(?!\d)', body):
        if not claim(m):
            continue
        mo = int(m.group(1))
        if not 1 <= mo <= 12 or mo == NOW.month or re.search(r'\b' + _FA_MONTHS[mo - 1], src):
            continue
        flag(suspects, m, 'month')
    # 7) 其餘數字（≥10 或含小數；個位數多為「兩家」這類計數，略過）
    for m in re.finditer(r'(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])', body):
        if not claim(m):
            continue
        v = float(m.group(1))
        if v < 10 and '.' not in m.group(1):
            continue
        if _fa_num_in(src_nums, v):
            continue
        flag(suspects, m, 'number')
    return suspects, undetermined

def _fa_index_materials(news_by_cat):
    """{正規化網址: {'text': 標題+內文, 'title': 標題, 'full': 是否為抓到全文的素材}}"""
    idx = {}
    for cat in ('hw', 'corp', 'app'):
        for entry in (news_by_cat.get(cat) or '').split('\n\n'):
            m = re.search(r'SOURCE_URL:(\S+)', entry)
            if not m:
                continue
            full = bool(re.search(r'SOURCE_URL:\S+ — ', entry))
            # 11-16：去掉開頭所有 [label]／[HEADLINE_ONLY] 標記；headline_only＝該素材只有標題
            headline_only = (HEADLINE_ONLY_TAG in entry) and not full
            # 11-17 審查：摘要條目沒有描述（或描述扣掉標題後為空）一律算只有標題，不算 desc_only
            if not full and not headline_only and _desc_residue_empty(_entry_title(entry), _entry_desc(entry)):
                headline_only = True
            text = re.sub(r'^(?:\[[^\]]+\]\s*)+', '', entry).replace(m.group(0), ' ')
            title = text.split(' — ', 1)[0].replace(' | ', ' ').strip()
            key = _norm_url(m.group(1))
            if key not in idx or (full and not idx[key]['full']) \
                    or (idx[key].get('headline_only') and not headline_only):
                # 11-17 B：desc_only＝素材不含全文、也不是只有標題（只有 RSS 描述）；desc 為描述原文
                desc = '' if (full or headline_only) else _entry_desc(entry)
                if full or key in _TEASER_URLS:
                    # 11-25：全文素材補回換成全文前的 RSS 描述（12-08：預告句換成的描述也補接）（素材＝標題＋描述＋全文）；描述已在全文裡就不重複
                    rd = _html_unescape(_RSS_DESC.get(key) or '').strip()
                    if rd and re.sub(r'\s+', ' ', rd[:80]).lower() not in re.sub(r'\s+', ' ', _html_unescape(text)).lower():
                        text = text + ' ｜RSS 描述：' + rd
                idx[key] = {'text': text, 'title': title, 'full': full, 'headline_only': headline_only,
                            'desc_only': not full and not headline_only, 'desc': desc}
    return idx

def _deepen_expanded():
    """11-30：DEEPEN_MAX_CARDS > 0 才啟用補深擴大；設 0 回到舊行為（最多 3 張、每卡 3 候選、全批 GN 3 組）。"""
    return DEEPEN_MAX_CARDS > 0

def _deepen_strict():
    """11-30：替代來源日期比對、換源標題檢查是否啟用（補深擴大或權威性檢查任一開啟）。
    兩者都關時維持舊行為。"""
    return _deepen_expanded() or SOURCE_AUTHORITY_GATE

def _rss_feed_hosts():
    """RSS_FEEDS 的網域集合（不含 Google News 搜尋 feed；feeds.* 子網域去掉前綴）。"""
    hosts = set()
    for _, u in RSS_FEEDS:
        h = _host_of(u)
        if not h or h == 'news.google.com':
            continue
        if h.startswith('feeds.'):
            h = h[len('feeds.'):]
        hosts.add(h)
    return hosts

def _source_authoritative(url):
    """11-30 B：來源網域是否可信（DEEPEN_ALT_ALLOWED_DOMAINS、OFFICIAL_SOURCE_DOMAINS、.gov、RSS_FEEDS 網域，含子網域）。
    Google News 轉址：有記錄到 RSS <source url> 網域就用它判斷，沒有回 None＝無法判定。"""
    if not url:
        return None
    if is_gnews_url(url):
        h = _GN_SRC_HOST.get(_norm_url(url))
        if not h:
            return None
        url = 'https://' + h
    if _alt_domain_allowed(url):
        return True
    h = _host_of(url)
    return bool(h) and any(h == d or h.endswith('.' + d) for d in _rss_feed_hosts())

def _deepen_remove_card(data, sec, item, reason):
    """11-30 B：移除卡片（分類空了補佔位卡），理由記進 gate_reasons（_run_gate 會寫入 gate_removed）。"""
    _gate_reason_set('deepen_thin_cards', item.get('title'), reason)
    data[sec] = [x for x in data.get(sec, []) if x is not item]
    if not data[sec]:
        data[sec] = [make_placeholder_item(sec)]

def _title_supported(title, text):
    """換源標題檢查：標題的數字與公司／專有名詞都要出現在新全文。"""
    if not (title or '').strip():
        return False
    try:
        return not numbers_unsupported(title, text) and not entities_unsupported(title, _eg_source_ctx(text))
    except Exception:
        return False

def deepen_thin_cards(data, news_by_cat):
    """C 補深：對「core/opp、有 http(s) 來源、但素材只有 RSS 短摘要」的卡片補抓全文並只重寫該卡。
    11-30 A：薄卡上限 DEEPEN_MAX_CARDS 張（設 0 回到舊上限 3 張）、core 優先；
    11-30 B：SOURCE_AUTHORITY_GATE 開啟時，來源網域不可信的卡（即使有全文）另佔 SOURCE_AUTHORITY_MAX_CARDS 名額
    找可信替代來源；找不到（或換源失敗）就移除該卡（寧可少不可錯），不重抓不可信原文重寫。
    薄卡失敗一律保留原卡並標 thin_source=True。任何錯誤都不中斷主流程。"""
    expanded = _deepen_expanded()
    strict = _deepen_strict()
    stats = {'candidates': 0, 'rewritten': 0, 'fetch_failed': 0, 'llm_failed': 0,
             'alt_tried': 0, 'alt_found': 0, 'alt_used': 0, 'alt_sources': []}
    if expanded:
        stats.update({'max_cards': DEEPEN_MAX_CARDS, 'thin_total': 0, 'over_limit': 0,
                      'gn_queries': 0, 'ddgs_queries': 0,
                      'alt_by_stage': {'materials': 0, 'gnews': 0, 'ddgs': 0}})
    if strict:
        stats.update({'alt_rejected_date': 0, 'alt_title_rejected': 0, 'alt_title_kept_old': 0})
    auth = None
    if SOURCE_AUTHORITY_GATE:
        auth = {'checked': 0, 'unknown_host': 0, 'low_authority': 0, 'replaced': 0, 'removed': 0,
                'removed_unsearched': 0, 'max_cards': SOURCE_AUTHORITY_MAX_CARDS, 'hosts': []}
    alt_state = {}  # 11-24：替代來源搜尋／解碼狀態（全批共用，查詢上限）
    try:
        RUN_STATS['deepen'] = stats
        if auth is not None:
            RUN_STATS['source_authority'] = auth
    except Exception:
        pass
    try:
        idx = _fa_index_materials(news_by_cat)
        thin_cands, auth_cands = [], []
        for sec in ('hw', 'corp', 'app'):
            for item in data.get(sec, []):
                if item.get('rating') not in ('core', 'opp') or _is_placeholder(item):
                    continue
                url = (item.get('source') or '').strip()
                if not re.match(r'https?://', url, re.I):
                    continue
                mat = idx.get(_norm_url(url))
                thin = not (mat is not None and mat.get('full'))
                low_auth = False
                if auth is not None:
                    ok = _source_authoritative(url)
                    if ok is None:
                        auth['unknown_host'] += 1
                    else:
                        auth['checked'] += 1
                        if not ok:
                            low_auth = True
                            auth['low_authority'] += 1
                            if len(auth['hosts']) < 20:
                                auth['hosts'].append(_host_of(url))
                if thin and not DEEPEN_THIN_CARDS:
                    thin = False  # 只開權威性檢查時，薄卡不補深
                c = (0 if item.get('rating') == 'core' else 1, sec, item, url,
                     (mat or {}).get('title'), thin, low_auth)
                if low_auth:
                    auth_cands.append(c)
                elif thin:
                    thin_cands.append(c)
        thin_cands.sort(key=lambda c: c[0])  # 穩定排序：core 優先，其餘維持原順序
        auth_cands.sort(key=lambda c: c[0])
        limit = DEEPEN_MAX_CARDS if expanded else 3
        over = thin_cands[limit:]
        auth_over = auth_cands[SOURCE_AUTHORITY_MAX_CARDS:]
        cands = auth_cands[:SOURCE_AUTHORITY_MAX_CARDS] + thin_cands[:limit]
        stats['candidates'] = len(cands)
        if expanded:
            stats['thin_total'] = len(thin_cands) + sum(1 for c in auth_cands if c[5])
            stats['over_limit'] = len(over)
        for c in auth_over:
            # 超出權威性名額、沒搜尋替代來源的不可信來源卡：同樣移除（寧可少不可錯）
            _deepen_remove_card(data, c[1], c[2], '來源網域不可信（超出權威性名額未搜尋）：' + _host_of(c[3]))
            auth['removed_unsearched'] += 1
        if not cands:
            print("  → 補深：無需補深的薄卡")
            return
        print(f"  → 補深：{len(cands)} 張卡片只有短摘要或來源不可信，補抓全文重寫…")
        for _, sec, item, url, mat_title, thin, low_auth in cands:
            text = None
            if not low_auth:
                try:
                    # 11-16：有原文標題就做內文有效性檢查（擋 Google 介紹頁、付費牆廣告）
                    text = fetch_article_text(url, max_chars=2500, title=mat_title, paywall_check=False)
                except Exception as e:
                    print(f"  ⚠ 補深抓取例外（保留原卡）：{e}")
                    text = None
            use_url, alt_label = url, None
            if low_auth or not text or len(text) < 300:
                if not low_auth:
                    stats['fetch_failed'] += 1
                alt = None
                if DEEPEN_ALT_SOURCE or low_auth:
                    # 11-24：原來源抓不到全文 → 找同一事件、抓得到全文的其他來源
                    # 11-30 B：來源不可信 → 直接找可信替代來源（不抓不可信原文）
                    stats['alt_tried'] += 1
                    alt = _deepen_find_alt(sec, item, url, mat_title, news_by_cat, data, alt_state)
                if alt:
                    use_url, text, alt_label = alt
                    stats['alt_found'] += 1
                    print(f"  → 補深：改用替代來源 {_host_of(use_url)}：{item.get('title','')[:40]}")
                elif low_auth:
                    auth['removed'] += 1
                    _deepen_remove_card(data, sec, item, '來源網域不可信且找不到可信替代來源：' + _host_of(url))
                    print(f"  → 來源權威性：{_host_of(url)} 不可信、無替代來源，移除：{item.get('title','')[:40]}")
                    continue
                else:
                    item['thin_source'] = True
                    print(f"  → 補深：全文抓取失敗，標記僅摘要：{item.get('title','')[:40]}")
                    continue
            try:
                time.sleep(65)  # 上一次 Groq 呼叫剛結束，避免 TPM 疊加；之後每次之間也等
                pitem = dict(item, source_label=alt_label) if alt_label else item  # 提示詞用替代來源名
                want_title = bool(strict and alt_label)
                new = call_groq(_make_deepen_prompt(pitem, use_url, text, want_title=want_title))
                body = (new.get('body') or '').strip() if isinstance(new, dict) else ''
                impact = new.get('impact', '') if isinstance(new, dict) else ''
                insight = (new.get('insight') or '').strip() if isinstance(new, dict) else ''
                chain = new.get('chain') if isinstance(new, dict) else None
                if (not isinstance(impact, str) or not insight or len(body) < 40
                        or not isinstance(chain, list) or len(chain) < 2
                        or not all(isinstance(n, dict) and isinstance(n.get('label'), str)
                                   and n['label'].strip()
                                   and n.get('type') in ('up', 'down', 'warn', 'neutral')
                                   for n in chain)):
                    raise ValueError('重寫結果欄位缺漏或 body 過短')
                new_title = None
                if want_title:
                    # 11-30：換源標題須出自新全文；新標題不過就沿用舊標題，舊標題也不在新全文就放棄換源
                    cand_t = (new.get('title') or '').strip() if isinstance(new.get('title'), str) else ''
                    if cand_t and _title_supported(cand_t, text):
                        new_title = cand_t
                    elif _title_supported(item.get('title') or '', text):
                        stats['alt_title_kept_old'] += 1
                    else:
                        stats['alt_title_rejected'] += 1
                        if low_auth:
                            auth['removed'] += 1
                            _deepen_remove_card(data, sec, item, '替代來源與標題不符，放棄換源；原來源不可信：' + _host_of(url))
                        elif thin:
                            item['thin_source'] = True
                        print(f"  → 補深：替代來源與標題的數字／實體不符，放棄換源：{item.get('title','')[:40]}")
                        continue
                if new_title:
                    item['title'] = new_title
                item['body'] = body
                if impact.strip():  # 重寫沒給 impact 時保留原內容，不洗成空字串
                    item['impact'] = impact.strip()
                item['insight'] = insight
                item['chain'] = chain
                if GIST_FIRST:
                    # 12-07 D：舊 gist 是依舊素材寫的，換成重寫回傳的 gist（沒回就清掉，gist_gate 會列缺漏交重寫）
                    if isinstance(new.get('gist'), dict):
                        item['gist'] = new['gist']
                    else:
                        item.pop('gist', None)
                item.pop('thin_source', None)
                item.pop('headline_only', None)   # 已用全文重寫，不再是只有標題的卡
                item.pop('desc_only', None)       # 11-17：同上，不再是只有描述的卡
                if alt_label:
                    # 11-24：素材與來源必須一致：卡片來源改成替代來源，查核／數字閘門以替代全文為準
                    orig_host = _host_of(url)
                    item['source'] = use_url
                    item['source_label'] = alt_label
                    _ORIG_SOURCES[id(item)] = use_url
                    stats['alt_used'] += 1
                    stats['alt_sources'].append({'orig_host': orig_host, 'alt_host': alt_label})
                    if low_auth:
                        auth['replaced'] += 1
                _swap_to_full_material(news_by_cat, sec, use_url, text)
                stats['rewritten'] += 1
                print(f"  ✓ 補深重寫：{item.get('title','')[:40]}")
            except Exception as e:
                stats['llm_failed'] += 1
                if low_auth:
                    # 有可信替代來源但重寫失敗：原卡仍掛不可信來源 → 移除
                    auth['removed'] += 1
                    _deepen_remove_card(data, sec, item, '替代來源重寫失敗；原來源不可信：' + _host_of(url))
                    print(f"  ⚠ 補深重寫失敗，原來源不可信，移除：{e}")
                    continue
                if thin:
                    item['thin_source'] = True
                print(f"  ⚠ 補深重寫失敗，保留原卡並標記僅摘要：{e}")
    except Exception as e:
        print(f"  ⚠ 補深流程失敗（不影響資料生成）：{e}")

def _host_of(url):
    """網址的主機名（小寫、去 www.）；解析失敗回空字串。"""
    try:
        from urllib.parse import urlparse
        h = (urlparse(url or '').hostname or '').lower()
        return h[4:] if h.startswith('www.') else h
    except Exception:
        return ''

def _alt_domain_allowed(url):
    """11-25：替代來源網域是否在 DEEPEN_ALT_ALLOWED_DOMAINS（含子網域）。
    11-30：OFFICIAL_SOURCE_DOMAINS 與 .gov 結尾網域也算。"""
    h = _host_of(url)
    if not h:
        return False
    if h.endswith('.gov'):
        return True
    return any(h == d or h.endswith('.' + d) for d in DEEPEN_ALT_ALLOWED_DOMAINS | OFFICIAL_SOURCE_DOMAINS)

def _alt_reject_domain(url, where):
    """記錄被白名單擋下的替代來源（run_stats.deepen.alt_rejected_domain，最多 20 筆）。"""
    try:
        lst = RUN_STATS.setdefault('deepen', {}).setdefault('alt_rejected_domain', [])
        h = _host_of(url) or (url or '')[:60]
        if len(lst) < 20 and not any(x.get('host') == h for x in lst):
            lst.append({'host': h, 'stage': where})
        print(f"  → 補深替代來源：{h} 不在可信網域白名單，跳過")
    except Exception:
        pass

# 11-24：替代來源「同一事件」比對用的停用詞與高頻詞（太常見，重疊不代表同事件）
_ALT_STOPWORDS = frozenset((
    'the for with new and from after says said over into its has will are was were that this than '
    'but not you your can may how why what who out off one two all any more most about amid '
    'as at by in is it of on or to up vs via per his her their they them been being also just'
).split())
_ALT_COMMON = frozenset((
    'nvidia ai chip chips data center centers cloud stock stocks billion million trillion '
    'report reports news market tech company companies deal plan plans year years week'
).split())

def _alt_tokens(title):
    """11-24：回傳 (去停用詞與高頻詞後的 token 集合, 其中的專有名詞或數字 token 集合)。
    專有名詞＝標題中非句首且首字大寫（或全大寫）的詞；數字＝含數字或 $ 的詞。"""
    words = re.findall(r"[A-Za-z0-9$][A-Za-z0-9$.'\-]*", title or '')
    toks, proper = set(), set()
    for idx, w in enumerate(words):
        lw = re.sub(r"'s$", '', w.lower()).strip("'.-")
        if len(lw) < 2 or lw in _ALT_STOPWORDS or lw in _ALT_COMMON:
            continue
        toks.add(lw)
        if re.search(r'[0-9$]', w) or (idx > 0 and w[0].isupper()):
            proper.add(lw)
    return toks, proper

def _alt_same_event(title_a, title_b):
    """11-24：替代來源專用的同事件判定（比 filter_recent 嚴格）：
    去停用詞與高頻詞後 token 重疊 >= 3，且至少 1 個共同的專有名詞或數字。"""
    if not title_a or not title_b:
        return False
    ta, pa = _alt_tokens(title_a)
    tb, pb = _alt_tokens(title_b)
    return len(ta & tb) >= 3 and bool(pa & pb)

# 12-02 補找替代來源用的公司名（小寫單詞；不含人名）→ 官網網域（空 tuple＝只用於比對，不開放官網）。
#    由來：12-02 Nvidia×Cerebras 卡有白名單報導與官網公告，卻因重疊不足 3 詞、官網不在白名單而被刪。
#    回復：環境變數 ALT_COMPANY_MATCH=0（比對與官網都回到舊行為）。
ALT_COMPANY_MATCH = _env_int('ALT_COMPANY_MATCH', 1) != 0
ALT_COMPANY_SITES = {
    'nvidia': (), 'amd': (), 'intel': (), 'tsmc': (), 'samsung': (), 'micron': (), 'broadcom': (),
    'qualcomm': (), 'openai': (), 'anthropic': (), 'microsoft': (), 'google': (), 'amazon': (), 'aws': (),
    'apple': (), 'oracle': (), 'meta': (), 'deepseek': (), 'xai': (), 'foxconn': (), 'hynix': (),
    'marvell': (), 'vertiv': (), 'supermicro': (), 'cisco': (), 'snowflake': (), 'dell': (), 'ibm': (),
    'cerebras': ('cerebras.ai',), 'coreweave': ('coreweave.com',), 'groq': ('groq.com',),
    'asml': ('asml.com',), 'sambanova': ('sambanova.ai',), 'mistral': ('mistral.ai',),
    'databricks': ('databricks.com',), 'nebius': (),
}
# 12-02 少見公司：一天通常只有一則相關新聞，與另一家公司同時出現即具辨識度
_ALT_COMPANY_RARE = frozenset(('cerebras', 'coreweave', 'sambanova', 'mistral', 'databricks', 'asml',
                               'marvell', 'vertiv', 'supermicro', 'snowflake'))
# 12-02 公司路徑的「內容詞」不採計的股價／泛用詞：兩篇只共有這些詞不足以判同一事件
_ALT_COMPANY_GENERIC = frozenset((
    'share shares surge surges jump jumps soar soars rise rises fall falls rally investors wall street ceo '
    'chief executive model models agent agents customers customer business demand revenue earnings '
    'talks latest today tuesday monday wednesday thursday friday big first next make makes get gets'
).split())

def _alt_companies(title):
    """標題中出現的已知公司名（小寫，不分位置）。"""
    return {w for w in re.findall(r"[a-z0-9]+", re.sub(r"['’]s\b", '', (title or '').lower()))
            if w in ALT_COMPANY_SITES}

def _alt_same_event_deepen(title_a, title_b):
    """12-02：補找替代來源專用。舊規則成立即成立；否則公司路徑（符合任一）：
    a. 舊規則的重疊 >= 3、含已知公司名（補上句首公司名不算專有名詞的漏洞），且共同內容詞 >= 2。
    b. 共同公司 >= 2 家且至少 1 家是少見公司（_ALT_COMPANY_RARE），且共同內容詞 >= 1。
    內容詞＝非公司、非停用詞、非高頻詞、非股價泛用詞。12-02 回測：巨頭對巨頭（OpenAI×Microsoft、
    AWS×Anthropic）同日常有多則不同新聞，b 若不限少見公司約半數誤判，故不放寬。"""
    if _alt_same_event(title_a, title_b):
        return True
    if not ALT_COMPANY_MATCH or not title_a or not title_b:
        return False
    shared = _alt_tokens(title_a)[0] & _alt_tokens(title_b)[0]
    comps = _alt_companies(title_a) & _alt_companies(title_b)
    content = {w for w in shared if w not in ALT_COMPANY_SITES and w not in _ALT_COMPANY_GENERIC}
    if len(shared) >= 3 and shared & comps and len(content) >= 2:
        return True
    return len(comps) >= 2 and bool(comps & _ALT_COMPANY_RARE) and bool(content)

def _alt_domain_allowed_for(url, orig_title):
    """12-02：白名單網域，或原文標題提到的公司之官網（ALT_COMPANY_SITES，含子網域）。"""
    if _alt_domain_allowed(url):
        return True
    if not ALT_COMPANY_MATCH:
        return False
    h = _host_of(url)
    return bool(h) and any(h == d or h.endswith('.' + d)
                           for c in _alt_companies(orig_title) for d in ALT_COMPANY_SITES[c])

def _alt_cands_from_materials(sec, orig_url, orig_title, news_by_cat, exclude_urls):
    """11-24：從本次已抓到的全部素材（hw/corp/app 三桶）找同一事件、不同網域的其他報導。
    回傳 [(url, title)]，依既有 rank_bucket 來源分級排序。Google News 連結（網域未知）可入選，解碼後再比網域。"""
    orig_host = _host_of(orig_url)
    orig_norm = _norm_url(orig_url)
    entries, seen = [], set()
    for cat in ('hw', 'corp', 'app'):
        for entry in (news_by_cat.get(cat) or '').split('\n\n'):
            m = _SOURCE_URL_PAT.search(entry)
            if not m:
                continue
            u = m.group(1)
            key = _norm_url(u)
            if key == orig_norm or key in seen or key in exclude_urls:
                continue
            if not re.match(r'https?://', u, re.I):
                continue
            if not is_gnews_url(u) and _host_of(u) == orig_host:
                continue
            if not _alt_same_event_deepen(orig_title, _entry_title(entry)):
                continue
            if not is_gnews_url(u) and not _alt_domain_allowed_for(u, orig_title):
                _alt_reject_domain(u, 'materials')
                continue
            seen.add(key)
            entries.append(entry)
    if not entries:
        return []
    try:
        entries = rank_bucket(entries, BUCKET_SOURCE_PRIORITY.get(sec, HW_SOURCE_PRIORITY))
    except Exception:
        pass
    out = []
    for e in entries:
        m = _SOURCE_URL_PAT.search(e)
        out.append((m.group(1), _entry_title(e)))
    return out

def _alt_cands_from_gnews(orig_url, orig_title, exclude_urls, state, query=None, limit=None):
    """11-24：用卡片原文標題（英文）查 Google News RSS 搜尋，找同一事件的其他報導。
    沿用 _gnews_get（逾時 GNEWS_TIMEOUT）；遇 429 立即停止本批後續查詢。每呼叫一次計一次查詢。
    11-30：limit 給定時改為「每卡」上限（state['card_gn']）；query 給定時用它查詢（專有名詞組），
    同事件比對仍以 orig_title 為準。"""
    import urllib.parse
    if state.get('rate_limited'):
        return []
    if limit is None:
        if state.get('queries', 0) >= DEEPEN_ALT_GN_QUERIES:
            return []
    elif state.get('card_gn', 0) >= limit:
        return []
    state['queries'] = state.get('queries', 0) + 1
    if limit is not None:
        state['card_gn'] = state.get('card_gn', 0) + 1
        try:
            RUN_STATS.setdefault('deepen', {})['gn_queries'] = state['queries']
        except Exception:
            pass
    try:
        q = urllib.parse.quote(re.sub(r'\s+', ' ', query or orig_title).strip())
        raw = _gnews_get(f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en")
        root = ET.fromstring(raw)
    except GNewsRateLimited:
        state['rate_limited'] = True
        print("  ⚠ 補深替代來源搜尋遇到 HTTP 429，本批停止後續查詢")
        return []
    except Exception as e:
        print(f"  ⚠ 補深替代來源搜尋失敗（不影響管線）：{str(e)[:80]}")
        return []
    orig_host = _host_of(orig_url)
    orig_norm = _norm_url(orig_url)
    out = []
    for it in root.findall('.//item')[:20]:
        t = (it.findtext('title') or '').strip()
        link = (it.findtext('link') or '').strip()
        if not t or not re.match(r'https?://', link, re.I) or _norm_url(link) in exclude_urls or _norm_url(link) == orig_norm:
            continue
        src_el = it.find('source')
        src_host = _host_of(src_el.get('url', '')) if src_el is not None else ''
        if src_host and src_host == orig_host:
            continue
        if _alt_same_event_deepen(orig_title, t):
            # 11-25：Google News 的 <source url> 已知網域就先篩白名單，不浪費解碼與試抓次數
            if src_host and not _alt_domain_allowed_for('https://' + src_host, orig_title):
                _alt_reject_domain('https://' + src_host, 'gnews_source')
                continue
            try:   # 11-30：候選發布日旁路記錄，供替代來源日期比對
                state.setdefault('cand_dates', {})[_norm_url(link)] = _ctx_parse_date(it.findtext('pubDate'))
            except Exception:
                pass
            out.append((link, t))
    return out

# 11-30：專有名詞查詢組不收的通用詞（標題常見的大寫字首但不具辨識度）
_PROPER_QUERY_SKIP = frozenset((
    'ai exclusive breaking update updates analysis opinion report reports watch live says said '
    'new how why what who when where here this that these those'
).split())

def _proper_query(title, max_words=6):
    """11-30：從英文標題抽專有名詞組當搜尋查詢（首字大寫或全大寫的詞、含數字的詞），
    去停用詞與通用詞，最多 max_words 個；不足 2 個回空字串（查詢太泛，不查）。"""
    t = _strip_media_suffix(title or '')
    out, seen = [], set()
    for w in re.findall(r"[A-Za-z0-9$][A-Za-z0-9$.'\-]*", t):
        w2 = re.sub(r"(?:'s|’s)$", '', w).strip("'.-")
        lw = w2.lower()
        if len(lw) < 2 or lw in _ALT_STOPWORDS or lw in _PROPER_QUERY_SKIP or lw in seen:
            continue
        if re.search(r'[0-9$]', w2) or w2[0].isupper():
            seen.add(lw)
            out.append(w2)
        if len(out) >= max_words:
            break
    return ' '.join(out) if len(out) >= 2 else ''

def _ddgs_news(query, max_results=10, timelimit='w'):
    """11-30：ddgs 新聞搜尋（workflow 已 pip install ddgs）；套件不在或任何錯誤回空清單。
    回傳 [{'title','url','date','source','body'}]（ddgs 原始欄位）。"""
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS
        except ImportError:
            return []
    try:
        return list(DDGS().news(query, max_results=max_results, timelimit=timelimit) or [])
    except Exception as e:
        print(f"  ⚠ ddgs 新聞搜尋失敗（不影響管線）：{str(e)[:80]}")
        return []

def _alt_cands_from_ddgs(orig_url, orig_title, exclude_urls, state):
    """11-30 A：用原文標題的專有名詞組查 ddgs 新聞，找同一事件、可信網域的其他報導。回傳 [(url, title)]。"""
    q = _proper_query(orig_title)
    if not q:
        return []
    state['ddgs_queries'] = state.get('ddgs_queries', 0) + 1
    try:
        RUN_STATS.setdefault('deepen', {})['ddgs_queries'] = state['ddgs_queries']
    except Exception:
        pass
    orig_host = _host_of(orig_url)
    orig_norm = _norm_url(orig_url)
    out = []
    for r in _ddgs_news(q, max_results=DEEPEN_ALT_DDGS_RESULTS, timelimit='w'):
        if not isinstance(r, dict):
            continue
        t = (r.get('title') or '').strip()
        link = (r.get('url') or r.get('link') or '').strip()
        if not t or not re.match(r'https?://', link, re.I):
            continue
        key = _norm_url(link)
        if key in exclude_urls or key == orig_norm or _host_of(link) == orig_host:
            continue
        if not _alt_same_event_deepen(orig_title, t):
            continue
        if not is_gnews_url(link) and not _alt_domain_allowed_for(link, orig_title):
            _alt_reject_domain(link, 'ddgs')
            continue
        state.setdefault('cand_dates', {})[key] = _ctx_parse_date(r.get('date'))
        out.append((link, t))
    return out

def _deepen_stage_hit(stage):
    try:
        st = RUN_STATS.setdefault('deepen', {}).setdefault('alt_by_stage', {})
        k = 'gnews' if stage.startswith('gnews') else stage
        st[k] = st.get(k, 0) + 1
    except Exception:
        pass

def _alt_date_ok(orig_date, cand_url, state):
    """11-30 A：替代來源發布日須在原素材發布日 ±SOURCE_ALT_DATE_WINDOW 天內。
    原素材沒有日期 → 放行；原素材有日期但候選拿不到日期 → 拒絕。"""
    if orig_date is None:
        return True
    k = _norm_url(cand_url)
    cd = (state.get('cand_dates') or {}).get(k) or _PUB_DATES.get(k)
    if cd is None:
        return False
    return abs((cd - orig_date).days) <= SOURCE_ALT_DATE_WINDOW

def _deepen_find_alt(sec, item, orig_url, orig_title, news_by_cat, data, state):
    """11-24：找替代來源全文。回傳 (alt_url, text, label) 或 None。
    步驟：a 從已抓素材找同事件（rank_bucket 排序）→ b 不足時 Google News 搜尋 → c 逐一抓全文，
    須過 fetch_article_text 的標題關鍵詞／非影片頁判定且 >= 300 字；每張卡最多試 DEEPEN_ALT_MAX_CANDS 個。
    11-30 A（DEEPEN_MAX_CARDS > 0）：每卡最多 DEEPEN_ALT_MAX_CANDS_EXPANDED 個；搜尋依序為
    GN 原文標題 → GN 專有名詞組（每卡 GN 共 DEEPEN_ALT_GN_PER_CARD 組）→ ddgs 專有名詞組。
    任何例外回傳 None，不影響主流程。"""
    try:
        if not orig_title:
            return None
        used = set()
        for sc in ('hw', 'corp', 'app'):
            for it in data.get(sc, []):
                if isinstance(it, dict) and it is not item and it.get('source'):
                    used.add(_norm_url(it.get('source')))
        state['cards_tried'] = state.get('cards_tried', 0) + 1
        expanded = _deepen_expanded()
        max_cands = DEEPEN_ALT_MAX_CANDS_EXPANDED if expanded else DEEPEN_ALT_MAX_CANDS
        stages = ['gnews', 'gnews_proper', 'ddgs'] if expanded else ['gnews']
        state['card_gn'] = 0
        cands = _alt_cands_from_materials(sec, orig_url, orig_title, news_by_cat, used)
        stage = 'materials'
        tried_n = 0
        orig_host = _host_of(orig_url)
        if 'dec' not in state:
            # 與主流程共用 Google News 解碼計數與熔斷：以 RUN_STATS['gnews_decode'] 為起點
            state['dec'] = dict(RUN_STATS.get('gnews_decode') or {})
        dec_state = state['dec']
        have = set(_norm_url(c[0]) for c in cands)
        strict = _deepen_strict()
        orig_date = _PUB_DATES.get(_norm_url(orig_url))
        while True:
            for cu, ct in cands:
                if tried_n >= max_cands:
                    return None
                if strict and not _alt_date_ok(orig_date, cu, state):
                    try:
                        st = RUN_STATS.setdefault('deepen', {})
                        st['alt_rejected_date'] = st.get('alt_rejected_date', 0) + 1
                    except Exception:
                        pass
                    continue
                # 12-01：候選 feed 日期已知且過舊 → 不浪費解碼／抓取名額（日期未知的抓完全文後再判）
                _cfd = (state.get('cand_dates') or {}).get(_norm_url(cu))
                if _cfd is not None and source_is_stale(source_pub_date(cu, _cfd)[0]):
                    stale_alt_reject(cu, cu, ct, state, stage)
                    continue
                tried_n += 1
                real = cu
                if is_gnews_url(cu):
                    real = gnews_decode_limited(cu, dec_state)
                    try:
                        RUN_STATS['gnews_decode'] = {k: v for k, v in dec_state.items() if not k.startswith('_')}
                    except Exception:
                        pass
                    if not real:
                        continue
                if not re.match(r'https?://', real, re.I):
                    continue
                if _host_of(real) == orig_host or _norm_url(real) in used:
                    continue
                if not _alt_domain_allowed_for(real, orig_title):   # 11-25：解碼後的真實網域也要過白名單
                    _alt_reject_domain(real, 'decoded')
                    continue
                try:
                    text = fetch_article_text(real, max_chars=2500, title=ct, paywall_check=False)
                except Exception:
                    text = None
                # 候選自己的標題已在 fetch_article_text 檢查；再用原卡標題檢查，兩者都過才採用
                if text and len(text) >= 300 and text_matches_title(text, orig_title):
                    if stale_alt_reject(cu, real, ct, state, stage):   # 12-01：替代來源過舊或日期未知 → 拒絕
                        continue
                    if expanded:
                        _deepen_stage_hit(stage)
                    return (real, text, _host_of(real) or '—')
            if tried_n >= max_cands:
                return None
            cands = []
            while stages and not cands:
                stage = stages.pop(0)
                if stage == 'gnews':
                    res = _alt_cands_from_gnews(orig_url, orig_title, used, state,
                                                limit=DEEPEN_ALT_GN_PER_CARD if expanded else None)
                elif stage == 'gnews_proper':
                    q = _proper_query(orig_title)
                    res = (_alt_cands_from_gnews(orig_url, orig_title, used, state, query=q,
                                                 limit=DEEPEN_ALT_GN_PER_CARD)
                           if q and q.lower() != re.sub(r'\s+', ' ', orig_title).strip().lower() else [])
                else:
                    res = _alt_cands_from_ddgs(orig_url, orig_title, used, state)
                cands = [c for c in res if _norm_url(c[0]) not in have]
            if not cands:
                return None
            have.update(_norm_url(c[0]) for c in cands)
    except Exception as e:
        print(f"  ⚠ 補深替代來源流程失敗（不影響管線）：{e}")
        return None

def _make_deepen_prompt(item, url, text, want_title=False):
    # 11-30：換源重寫時（want_title）一併回傳標題，標題須出自新全文；want_title=False 時 prompt 與改動前逐字相同
    if want_title:
        title_line = (f"Card title (old, from another source): {item.get('title','')}\n"
                      "Also return \"title\": a zh-TW headline for this article; every number, company and "
                      "product in it MUST appear in the article text below.\n")
        out_line = 'Output: {"title":"...","body":"...","impact":"...","insight":"...","chain":[{"label":"...","type":"up"}]}\n'
    else:
        title_line = f"Card title (do not change): {item.get('title','')}\n"
        out_line = 'Output: {"body":"...","impact":"...","insight":"...","chain":[{"label":"...","type":"up"}]}\n'
    gist_rules = ''
    if GIST_FIRST:
        # 12-07 D：補深重寫也先回 gist（關閉時 prompt 與舊版逐字相同）
        out_line = out_line.replace('Output: {', 'Output: {' + GIST_ITEM_SCHEMA + ',', 1)
        gist_rules = GIST_RULES
    return (
        "You are an AI supply chain analyst. Rewrite ONE news card using the full article text below. "
        "Output pure JSON only (start directly with {), no markdown.\n"
        + title_line +
        f"Rating: {item.get('rating','')}; source: {item.get('source_label','')} ({url})\n"
        f"FULL ARTICLE TEXT:\n{text}\n\n"
        + out_line +
        "Rules:\n"
        "- body: 1 to 3 sentences in Traditional Chinese (zh-TW), at least 60 characters if the article supports it; "
        "if the article cannot support that, stay short and do NOT pad with generic reasoning.\n"
        "- SOURCE FIDELITY (numbers, dates, specs): every number, date, spec, model number, process node, "
        "launch/availability timing, and price in body/impact/insight MUST appear in the article text above; "
        "if it does not, leave it out.\n"
        "- SOURCE FIDELITY (tense): if the article reports something as upcoming, planned, reported, or unconfirmed "
        "(will, plans to, is expected to, reportedly, according to, sources say, may, could, rumored), "
        "write it in zh-TW with 預計／據報導／傳出, never as already happened or officially announced.\n"
        + SOURCE_FIDELITY_RULES + person_name_rule_text() + "\n" +
        "- impact: 2-3 sentences in zh-TW tracing supply chain ripple effects (closest tier, next tier, end market), "
        "state direction (↑/↓) and mechanism, every claim traceable to the article, do NOT rephrase the body, "
        "never mention stock prices; use an empty string if the article does not support any supply chain analysis.\n"
        "- insight: exactly 1 sentence investor takeaway in zh-TW.\n"
        "- chain: 2 to 4 nodes; each label must contain a specific company/product plus a direction word or arrow "
        "(e.g. TSMC CoWoS 產能↑); type is up, down or warn; never use generic labels like 受益/受損/受壓.\n"
        "- CONSISTENCY: the direction of insight and chain MUST agree with what body states "
        "(if body says funding is cut or reduced, insight and chain must not read as a funding increase or a bullish outcome).\n"
        "- All text fields in Traditional Chinese only (company and product names may stay in original language); "
        "use Taiwan terms: 晶片, 記憶體, 軟體, 硬體, 影片, 程式, 智慧, 網路, 品質, 資訊.\n"
        + gist_rules
    )

def _swap_to_full_material(news_by_cat, sec, url, text):
    """把 news_by_cat 中該網址的素材字串換成全文格式；找不到原條目就 append 到該分類。"""
    key = _norm_url(url)
    for cat in ('hw', 'corp', 'app'):
        entries = (news_by_cat.get(cat) or '').split('\n\n')
        for i, entry in enumerate(entries):
            m = re.search(r'SOURCE_URL:(\S+)', entry)
            if m and _norm_url(m.group(1)) == key:
                head = entry.split(' | SOURCE_URL:', 1)[0].split(' — ', 1)[0]
                _remember_rss_desc(entry, m.group(1))
                head = head.replace(HEADLINE_ONLY_TAG + ' ', '').replace(HEADLINE_ONLY_TAG, '')
                entries[i] = f"{head} | SOURCE_URL:{m.group(1)} — {text}"
                news_by_cat[cat] = '\n\n'.join(entries)
                return
    cur = news_by_cat.get(sec) or ''
    news_by_cat[sec] = (cur + '\n\n' if cur else '') + f"[deepen] 補深全文 | SOURCE_URL:{url} — {text}"

def audit_card(item, material, other_text=''):
    """單張卡片稽核結果（不改卡片）。material=None 代表找不到素材。
    other_text＝當天其他素材全文：疑似字串若出現在別條素材，視為張冠李戴或素材截斷，
    改列無法判定（other_source），不算補寫。"""
    if material is None:
        return {'status': 'no_material'}
    joined = (item.get('body') or '') + '\n' + (item.get('insight') or '')
    suspects, undetermined = audit_text_facts(joined, material['text'])
    if suspects and other_text:
        still = {s['token'] for s in audit_text_facts(joined, material['text'] + '\n' + other_text)[0]}
        moved = [dict(s, kind='other_source') for s in suspects if s['token'] not in still]
        suspects = [s for s in suspects if s['token'] in still]
        undetermined = undetermined + moved
    # 標題檢查（只記錄）：標題的數字量級對不上（原文有該數字但量級不同，如 95 億 vs $95 billion）也列入
    title_suspects = []
    try:
        ts, tu = audit_text_facts(item.get('title') or '', material['text'])
        title_suspects = ts + [u for u in tu if u.get('kind') == 'amount']
    except Exception:
        title_suspects = []
    hedged_src = bool(_FA_HEDGE_SRC.search(material['text'][:700])) or material['title'].rstrip().endswith('?')
    body = item.get('body') or ''
    tense_flag = hedged_src and bool(_FA_ASSERTIVE_BODY.search(body))
    return {
        'status': 'checked',
        'coverage': 'full' if material['full'] else 'low_coverage',
        'suspects': suspects,
        'undetermined': undetermined,
        'title_suspects': title_suspects,
        'tense_flag': tense_flag,
    }

_FA_ABBR = re.compile(r'(?:\b(?:Inc|Corp|Ltd|Co|Mr|Mrs|Ms|Dr|vs|St|No)|\b[A-Z]|e\.g|i\.e|U\.S)$')

def _fa_split_sentences(text, use_quotes=True):
    """切句：。！？ 與英文 .!? 後接空白／結尾；引號（「」『』“” 與成對直引號）內不切。"""
    parts, buf, depth, dq, n = [], '', 0, False, len(text)
    i = 0
    while i < n:
        ch = text[i]
        buf += ch
        if use_quotes:
            if ch in '「『“':
                depth += 1
            elif ch in '」』”':
                depth = max(0, depth - 1)
            elif ch == '"':
                dq = not dq
        quoted = use_quotes and (depth > 0 or dq)
        end = False
        if not quoted:
            if ch in '。！？':
                end = True
            elif ch in '.!?' and (i + 1 == n or text[i + 1].isspace()):
                end = not (ch == '.' and _FA_ABBR.search(buf[:-1]))
        if end:
            while i + 1 < n and (text[i + 1] in '」』”"' or text[i + 1].isspace()):
                if text[i + 1] == '"' and not dq:
                    break
                i += 1
                buf += text[i]
                if text[i] == '"':
                    dq = False
            parts.append(buf)
            buf = ''
        i += 1
    if buf:
        parts.append(buf)
    if use_quotes and (depth > 0 or dq):   # 引號沒成對：退回不看引號的切法
        return _fa_split_sentences(text, use_quotes=False)
    return parts

def _fa_token_in(token, norm_sentence):
    """token 比對加數字邊界：token 頭尾是數字時，前後不可再接數字或小數點＋數字（10 不誤中 100、2010）。"""
    pat = re.escape(token)
    if token[:1].isdigit():
        pat = r'(?<![\d])(?<!\d\.)' + pat
    if token[-1:].isdigit():
        pat = pat + r'(?!\d|\.\d)'
    return re.search(pat, norm_sentence) is not None

def _fa_drop_sentences(text, tokens):
    parts = _fa_split_sentences(text or '')
    kept = [p for p in parts if p.strip() and not any(_fa_token_in(t, _fa_norm_body(p)) for t in tokens)]
    return ''.join(kept).strip()

FA_FRAGMENT_MIN_CHARS = 60
_FA_DANGLING_START = re.compile(r'^[，,、；;：:）)」』”]|^(?:此外|另外|同時|並且|而且|但是|然而|不過|因此|因而|所以|但|且|並|也)')
_FA_SENT_END = re.compile(r'[。！？.!?」』”）)]\s*$')

def _fa_body_is_fragment(body):
    """enforce 刪句後的 body 是否只剩殘句：少於 60 字、括號／引號不成對、
    開頭是接續詞或標點（前一句被刪掉）、或結尾沒有句末標點。"""
    b = (body or '').strip()
    if len(b) < FA_FRAGMENT_MIN_CHARS:
        return True
    for o, c in (('（', '）'), ('(', ')'), ('「', '」'), ('『', '』'), ('“', '”')):
        if b.count(o) != b.count(c):
            return True
    if _FA_DANGLING_START.search(b):
        return True
    return not _FA_SENT_END.search(b)

def fact_audit(data, news_by_cat, mode=None):
    """方案 B。log：只記錄到 RUN_STATS['fact_audit']；enforce：刪含疑似補寫字串的句子，
    刪完 body 不達標（_body_is_low_quality）的 core 降 opp；off：不跑。回傳 audit dict。"""
    mode = mode or FACT_CHECK_MODE
    if mode == 'off':
        return None
    idx = _fa_index_materials(news_by_cat)
    all_text = '\n'.join(m['text'] for m in idx.values())
    audit = {'mode': mode, 'checked': 0, 'suspect_cards': 0, 'tense_flags': 0, 'no_material': 0,
             'low_coverage': {'checked': 0, 'suspect_cards': 0, 'skipped_enforce': 0}, 'enforced': 0,
             'title_suspect_cards': 0, 'removed': 0, 'fragment_restored': 0, 'items': []}
    for sec in ('hw', 'corp', 'app'):
        removals = []
        for item in data.get(sec, []):
            if _is_placeholder(item) or item.get('rating') not in ('core', 'opp'):
                continue
            mat = idx.get(_norm_url(item.get('source') or ''))
            try:
                res = audit_card(item, mat, all_text.replace(mat['text'], '') if mat else '')
            except Exception as e:
                print(f"  ⚠ 單張稽核失敗（略過該張）：{e}")
                continue
            if res['status'] != 'checked':
                audit['no_material'] += 1
                continue
            audit['checked'] += 1
            low = res['coverage'] == 'low_coverage'
            if low:
                audit['low_coverage']['checked'] += 1
            if res['tense_flag']:
                audit['tense_flags'] += 1
            if res['suspects']:
                audit['suspect_cards'] += 1
                if low:
                    audit['low_coverage']['suspect_cards'] += 1
            if res.get('title_suspects'):
                audit['title_suspect_cards'] += 1
            if res['suspects'] or res['undetermined'] or res['tense_flag'] or res.get('title_suspects'):
                rec = {'sec': sec, 'title': (item.get('title') or '')[:60], 'source': item.get('source', ''),
                       'rating': item.get('rating'), 'coverage': res['coverage'],
                       'suspects': [s['token'] for s in res['suspects']],
                       'undetermined': [s['token'] for s in res['undetermined']],
                       'tense_flag': res['tense_flag'],
                       'title_suspects': [s['token'] for s in res.get('title_suspects', [])]}
                if mode == 'enforce' and res['suspects'] and low:
                    audit['low_coverage']['skipped_enforce'] += 1
                elif mode == 'enforce' and res['suspects'] and _reporting():
                    # 12-07 A：判定模式——含疑似補寫字串的句子只記違規，交整卡重寫
                    toks = [s_['token'] for s_ in res['suspects']]
                    for f_ in ('body', 'insight'):
                        for p_ in _fa_split_sentences(item.get(f_) or ''):
                            hit = [t for t in toks if p_.strip() and _fa_token_in(t, _fa_norm_body(p_))]
                            if hit:
                                _viol(item, 'fact_audit', f_, p_.strip(), '原文找不到：' + '、'.join(hit))
                    rec['action'] = 'reported'
                    audit['enforced'] += 1
                elif mode == 'enforce' and res['suspects']:
                    # 標題疑似只記錄，不刪改、不降評；單張卡例外不中斷其餘卡片
                    try:
                        toks = [s['token'] for s in res['suspects']]
                        orig_insight = item.get('insight')
                        new_body = _fa_drop_sentences(item.get('body', ''), toks)
                        if not new_body:
                            # 全部句子都疑似：整張移除（網頁與 Email 都不看 rating，noise 仍會顯示原句）。
                            # 不在迭代中刪，先收集，該分類迴圈結束後統一重建清單
                            removals.append(item)
                            rec['action'] = 'all_suspect_removed'
                            rec['removed_body'] = item.get('body', '')
                            audit['removed'] += 1
                            audit['enforced'] += 1
                            new_body = None
                        elif item.get('insight'):
                            item['insight'] = _fa_drop_sentences(item.get('insight'), toks)
                        if new_body and _fa_body_is_fragment(new_body):
                            # 11-09：刪句後只剩殘句（<60 字或句子明顯不完整）→ 還原整張原文
                            # （body 與 insight 都不動），讓讀者看到的是完整句子；疑似字串仍列在
                            # rec['suspects'] 可追查。原文含疑似補寫句，core 比照舊版刪句後降 opp
                            if 'insight' in item:
                                item['insight'] = orig_insight
                            if item.get('rating') == 'core':
                                item['rating'] = 'opp'
                                rec['downgraded'] = True
                            rec['action'] = 'fragment_restored'
                            rec['dropped_body'] = new_body
                            audit['fragment_restored'] += 1
                        elif new_body:
                            item['body'] = new_body
                            if item.get('rating') == 'core' and _body_is_low_quality(new_body):
                                item['rating'] = 'opp'
                                rec['downgraded'] = True
                            audit['enforced'] += 1
                    except Exception as e:
                        print(f"  ⚠ enforce 單張處理失敗（略過該張）：{e}")
                if len(audit['items']) < 30:
                    audit['items'].append(rec)
                if res['suspects'] or res['tense_flag']:
                    print(f"  ⚠ 疑似補寫[{sec}/{res['coverage']}] {rec['title'][:40]}：{rec['suspects']}"
                          + ("（原文為預告/傳聞，卡片寫成已發生）" if res['tense_flag'] else ''))
        if removals:
            # 迭代結束後才重建清單；分類被移到全空時補標準佔位卡（比照 remove_repeated_stories）
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
            print(f"  ✂ {sec} 移除 {len(removals)} 張全句疑似補寫的卡片")
    print(f"  → 原文比對（{mode}）：檢查 {audit['checked']} 張，疑似補寫 {audit['suspect_cards']} 張"
          f"（其中摘要素材 {audit['low_coverage']['suspect_cards']}/{audit['low_coverage']['checked']}），"
          f"語氣疑慮 {audit['tense_flags']} 張，標題疑似 {audit['title_suspect_cards']} 張，"
          f"無素材 {audit['no_material']} 張，整張移除 {audit['removed']} 張")
    try:
        RUN_STATS['fact_audit'] = audit
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（fact_audit，不影響資料生成）：{e}")
    return audit

# ── 閘門紀錄（11-09）：包住生成後的每一關，比對前後差異寫進 RUN_STATS['gate_removed']，
# 讓「卡片被哪一關刪掉／降評」查得到。只加紀錄、不改任何閘門判斷；閘門本身的例外照舊往外丟
# （行為與直接呼叫相同），只有紀錄邏輯出錯時吞掉並印警告。
GATE_LOG_MAX = 60
_RATING_RANK = {'core': 2, 'opp': 1, 'noise': 0}

def _gate_snapshot(data):
    snap = {}
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            if isinstance(item, dict):
                snap[id(item)] = (sec, item, item.get('rating'), (item.get('source') or '').strip())
    return snap

def _gate_reason(gate, title, action):
    """盡量帶出該關自己記的理由；沒有就回傳通用說明。"""
    try:
        r = (RUN_STATS.get('gate_reasons') or {}).get(gate, {}).get((title or '')[:60])
        if r:
            return r
        if gate == 'dedup_and_freshness_check':
            for a in RUN_STATS.get('dedup_audit') or []:
                if a.get('title') == title:
                    return (a.get('reason') or '')[:120]
        if gate == 'fact_audit':
            for a in (RUN_STATS.get('fact_audit') or {}).get('items', []):
                if a.get('title') == (title or '')[:60]:
                    return ('suspects=' + ','.join(a.get('suspects') or [])
                            + (('；' + a['action']) if a.get('action') else ''))[:120]
    except Exception:
        pass
    return action

def _run_gate(name, fn, data, *args):
    try:
        before = _gate_snapshot(data)
    except Exception as e:
        print(f"  ⚠ 閘門紀錄失敗（{name}，不影響資料生成）：{e}")
        before = None
    result = fn(data, *args)
    if before is None:
        return result
    try:
        after = _gate_snapshot(data)
        log = RUN_STATS.setdefault('gate_removed', [])
        events = []
        for key, (sec, item, rating, src) in before.items():
            title = (item.get('title') or '')
            if _is_placeholder(item) and key not in after:
                action = 'placeholder_removed'
            elif key not in after:
                action = 'removed'
            else:
                new_rating = after[key][2]
                if new_rating != rating:
                    action = f"rating {rating}→{new_rating}"
                elif src and not after[key][3]:
                    action = 'source_cleared'
                else:
                    continue
            events.append({'section': sec, 'title': title[:60], 'gate': name,
                           'action': action, 'reason': _gate_reason(name, title, action)})
        for ev in events:
            if len(log) < GATE_LOG_MAX:
                log.append(ev)
    except Exception as e:
        print(f"  ⚠ 閘門紀錄失敗（{name}，不影響資料生成）：{e}")
    return result


# ══════════════════════════════════════════════════════════════════
#  4b. 內容正確性閘門（11-16）：HEADLINE_ONLY 強制、數字閘門、LLM 查核、週報數字
# ══════════════════════════════════════════════════════════════════
# validate_sources 會清空失效網址；數字閘門／查核仍需要找回原素材，main 在清空前先記下原 source
_ORIG_SOURCES = {}

def _gate_reason_set(gate, title, reason):
    try:
        RUN_STATS.setdefault('gate_reasons', {}).setdefault(gate, {})[(title or '')[:60]] = (reason or '')[:120]
    except Exception:
        pass

def _material_for(item, idx):
    src = item.get('source') or ''
    src = (src if isinstance(src, str) else '').strip()
    if not src:
        orig = _ORIG_SOURCES.get(id(item)) or ''
        src = (orig if isinstance(orig, str) else '').strip()
    return idx.get(_norm_url(src)) if src else None

def _not_chinese(s):
    """11-30：LLM 回傳文字中文字數不到英文字母數的一半，視為未翻譯（查核 fix 曾直接回傳英文原句當 body）。"""
    if not isinstance(s, str) or not s.strip():
        return False
    cjk = len(re.findall(r'[一-鿿]', s))
    latin = len(re.findall(r'[A-Za-z]', s))
    return cjk * 2 < latin

def headline_sentence(item):
    """只有標題素材時的保底 body：中文標題（已是原文標題的直譯）加句號。"""
    t = (item.get('title') or '').strip().rstrip('。.！!？?')
    return (t + '。') if t else ''

def remove_flagged_content(item, reason):
    """12-03：LLM 查核判 fix 卻沒給可用修正時，依理由決定性刪除被點名的內容（不依賴 LLM 重寫）。
    1. 理由中「」括住的字句 → 刪除 body／impact／insight 內含該字句的句子
    2. 理由點名欄位（insight／洞察、impact／影響、chain／連鎖）→ 清空該欄位
    回傳是否有套用任何刪除；都沒有則由呼叫端退回標題一句。"""
    reason = reason or ''
    applied = False
    norm = lambda t: re.sub(r'\s+', '', t or '')
    quotes = [norm(q) for q in re.findall(r'「([^」]{4,})」', reason)]
    quotes = [q for q in quotes if len(q) >= 4]
    if quotes:
        for f in ('body', 'impact', 'insight'):
            v = item.get(f)
            if not isinstance(v, str) or not v.strip():
                continue
            out, changed = [], False
            for x in re.findall(r'[^。！？!?]+[。！？!?]?', v):
                if not any(q in norm(x) for q in quotes):
                    out.append(x); continue
                # 以逗號分段，只刪含被點名字句的那段；整句都被點名就整句刪
                end = x[-1] if x[-1] in '。！？!?' else ''
                body_ = (x[:-1] if end else x).rstrip(' .')
                parts = re.split(r'[，,]', body_)
                keep = [c for c in parts if c.strip() and not any(q in norm(c) for q in quotes)]
                changed = True
                if keep:
                    out.append('，'.join(c.strip() for c in keep) + (end or '。'))
            if changed:
                item[f] = ''.join(out).strip()
                applied = True
    low = reason.lower().replace('supply chain', '')
    # 只點名欄位還不夠，理由要有刪除意圖（避免「insight 沒問題」這類措辭誤清）
    intent = any(w in low for w in ('移除', '刪除', '刪掉', '原文沒有', '原文未', '未在原文', '無依據', 'remove', 'delete', 'not in'))
    for f, keys in (('insight', ('insight', '洞察')), ('impact', ('impact', '影響欄')), ('chain', ('chain', '連鎖', '供應鏈節點'))):
        if intent and f in item and any(k in low for k in keys) and item.get(f):
            item[f] = [] if f == 'chain' else ''
            applied = True
    if applied and not (item.get('body') or '').strip():
        item['body'] = headline_sentence(item)
    return applied

def scrub_headline_only_item(item):
    """只有標題素材的卡（11-16 決定性處理，不依賴 LLM 自律）：impact、insight、chain 一律清空，body 只留 1 句。"""
    if 'impact' in item:
        item['impact'] = ''
    if 'insight' in item:
        item['insight'] = ''
    if 'chain' in item:
        item['chain'] = []
    # 11-16 最終驗證 nice-to-have：LLM 改寫的 body 仍可能夾帶標題沒有的資訊（試跑「研發與產能擴充」），
    # 一律以標題直譯句取代；標題為空才退回只留 1 句
    hs = headline_sentence(item)
    if hs:
        item['body'] = hs
    else:
        limit_headline_body(item)

def scrub_headline_only(data):
    """生成後管線最後一步：所有 headline_only 卡做決定性清理（前面 fix_chains／validate_impact 可能又補回內容）。"""
    n = 0
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            if isinstance(item, dict) and item.get('headline_only'):
                scrub_headline_only_item(item)
                n += 1
    try:
        RUN_STATS.setdefault('headline_only_cards', {})['scrubbed'] = n
    except Exception:
        pass
    return n

def limit_headline_body(item):
    """只有標題素材的卡：body 限 1 句，多句只留第一句。回傳是否有截斷。"""
    body = item.get('body') or ''
    parts = [x for x in _fa_split_sentences(body) if x.strip()]
    if len(parts) > 1:
        item['body'] = parts[0].strip()
        return True
    return False

def enforce_headline_only(data, news_by_cat):
    """來源素材只有標題（[HEADLINE_ONLY]）的卡片：寫入 headline_only=true，core 一律降 opp。"""
    idx = _fa_index_materials(news_by_cat)
    stats = {'marked': 0, 'downgraded': 0}
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            try:
                if not isinstance(item, dict) or _is_placeholder(item):
                    continue
                mat = _material_for(item, idx)
            except Exception as e:
                print(f"  ⚠ HEADLINE_ONLY 單張判斷失敗（略過該張）：{e}")
                continue
            if mat is not None and mat.get('headline_only'):
                item['headline_only'] = True
                stats['marked'] += 1
                if limit_headline_body(item):
                    stats['body_trimmed'] = stats.get('body_trimmed', 0) + 1
                if item.get('rating') == 'core':
                    item['rating'] = 'opp'
                    stats['downgraded'] += 1
                    _gate_reason_set('enforce_headline_only', item.get('title'), '素材只有標題，core 上限 opp')
    if stats['marked']:
        print(f"  → HEADLINE_ONLY：{stats['marked']} 張卡只有標題素材，其中 {stats['downgraded']} 張 core→opp")
    try:
        RUN_STATS['headline_only_cards'] = stats
    except Exception:
        pass
    return stats

# ── 11-17 B：只有 RSS 描述的卡（desc_only）──
# 全文抓取失敗、描述保留（fetch_failed_desc_kept），以及任何最終素材不含全文（也不是只有標題）的卡。
# 比照 headline_only：body 只能寫描述裡有的資訊、最多 DESC_ONLY_MAX_SENTENCES 句；impact／insight／chain 清空；
# 最高 opp；必送 LLM 查核（查核以描述為唯一素材）。
DESC_ONLY_MAX_SENTENCES = 2

def limit_desc_body(item):
    """desc_only 卡：body 最多 DESC_ONLY_MAX_SENTENCES 句，多的截掉。回傳是否有截斷。"""
    body = item.get('body') or ''
    parts = [x.strip() for x in _fa_split_sentences(body) if x.strip()]
    if len(parts) > DESC_ONLY_MAX_SENTENCES:
        item['body'] = ''.join(parts[:DESC_ONLY_MAX_SENTENCES])
        return True
    return False

def scrub_desc_only_item(item):
    """desc_only 卡決定性清理（不依賴 LLM 自律）：impact、insight、chain 清空，body 最多 2 句，core 降 opp。"""
    if 'impact' in item:
        item['impact'] = ''
    if 'insight' in item:
        item['insight'] = ''
    if 'chain' in item:
        item['chain'] = []
    limit_desc_body(item)
    if not (item.get('body') or '').strip():
        item['body'] = headline_sentence(item)
    if item.get('rating') == 'core':
        item['rating'] = 'opp'

def enforce_desc_only(data, news_by_cat):
    """素材只有 RSS 描述的卡：寫入 desc_only=true、body 限 2 句、core 一律降 opp。
    放在 deepen_thin_cards 之後：補深成功的卡素材已換成全文，不會被標。"""
    idx = _fa_index_materials(news_by_cat)
    stats = {'marked': 0, 'downgraded': 0, 'body_trimmed': 0}
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            try:
                if not isinstance(item, dict) or _is_placeholder(item) or item.get('headline_only'):
                    continue
                mat = _material_for(item, idx)
                if mat is None or not mat.get('desc_only'):
                    item.pop('desc_only', None)
                    continue
                item['desc_only'] = True
                stats['marked'] += 1
                if not _reporting() and limit_desc_body(item):   # 12-07 A：判定模式不截句（格式交給 B／整卡重寫）
                    stats['body_trimmed'] += 1
                if item.get('rating') == 'core':
                    item['rating'] = 'opp'
                    stats['downgraded'] += 1
                    _gate_reason_set('enforce_desc_only', item.get('title'), '素材只有 RSS 描述，core 上限 opp')
            except Exception as e:
                print(f"  ⚠ DESC_ONLY 單張判斷失敗（略過該張）：{e}")
    if stats['marked']:
        print(f"  → DESC_ONLY：{stats['marked']} 張卡只有 RSS 描述素材，其中 {stats['downgraded']} 張 core→opp")
    try:
        RUN_STATS['desc_only_cards'] = stats
    except Exception:
        pass
    return stats

def scrub_desc_only(data):
    """生成後管線最後一步：所有 desc_only 卡做決定性清理（前面 fix_chains／validate_impact 可能又補回內容）。"""
    n = 0
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            if isinstance(item, dict) and item.get('desc_only') and not item.get('headline_only'):
                scrub_desc_only_item(item)
                n += 1
    try:
        RUN_STATS.setdefault('desc_only_cards', {})['scrubbed'] = n
    except Exception:
        pass
    return n

# ── 數字閘門 ──
# 數值以「換算後的值＋卡片顯示精度」比對：卡片 68.7 萬＝687,000±500，原文 678,000 → 不符；
# 67.8 萬＝678,000±500 → 相符；150 萬 vs 1.5 million、40.8 億 vs 4.08 billion → 相符。
_NG_ZH_SCALE = {'千萬': 1e7, '百萬': 1e6, '十億': 1e9, '百億': 1e10, '千億': 1e11, '萬億': 1e12,
                '兆': 1e12, '億': 1e8, '萬': 1e4, '千': 1e3}
_NG_EN_SCALE = {'thousand': 1e3, 'million': 1e6, 'billion': 1e9, 'trillion': 1e12,
                'bn': 1e9, 'mn': 1e6, 'tn': 1e12, 'k': 1e3, 'm': 1e6, 'b': 1e9, 't': 1e12}
_NG_ORDINALS = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5, 'sixth': 6,
                'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10}
# 量級三個 group：(中文量級)(英文量級字)(緊接的 k/m/b/t)；_NG_NUM_PAT 與 _NG_RANGE_TAIL 共用，
# 取值一律走 _ng_scale_from(三個字串)，不依賴 group 編號（11-16 審查 M1：區間曾讀到不存在的 group）
_NG_SCALE_RE = (r'(?:\s*(千萬|百萬|十億|百億|千億|萬億|兆(?!瓦)|億|萬|千(?!瓦))'
                r'|\s*-?\s*(thousand|million|billion|trillion|bn|mn|tn)\b'
                r'|(k|m|b|t)(?![a-z]))?')
_NG_NUM_PAT = re.compile(r'(?<![A-Za-z0-9.])(?<![A-Za-z]-)(\d+(?:\.\d+)?)' + _NG_SCALE_RE, re.I)
_NG_RANGE_TAIL = re.compile(r'\s*(?:[-–—~～至到]|to)\s*\$?\d+(?:\.\d+)?' + _NG_SCALE_RE, re.I)
_NG_PCT_TAIL = re.compile(r'\s*(?:%|％|percent|per cent|個百分點|percentage point)', re.I)
_NG_FW = str.maketrans('０１２３４５６７８９．，', '0123456789.,')

def _ng_norm(text, source=False):
    t = (text or '').translate(_NG_FW)
    if source:
        t = _fa_norm_source(t)
        for w, n in _NG_ORDINALS.items():
            t = re.sub(r'\b' + w + r'\b', str(n), t)
    else:
        t = t.lower()
    t = re.sub(r'(?<=\d),(?=\d{3})', '', t)
    t = re.sub(r'(?<=\d),(?=\d{3})', '', t)
    return t

def _ng_scale_from(zh, en, short):
    if zh:
        return _NG_ZH_SCALE[zh]
    if en:
        return _NG_EN_SCALE[en.lower()]
    if short:
        return _NG_EN_SCALE[short.lower()]
    return 1.0

def _ng_extract(text, source=False):
    """回傳 [{'v':數值,'scaled':換算後,'tol':容許誤差,'scaled_flag':是否帶量級,'kind':類別,
    'pct':是否百分比,'model':是否型號（英文字＋空白緊接數字，如 RTX 5090）,'raw':原字串,'span':(s,e)}]。
    卡片端另抽日期、月份、年份、季度；原文端只抽數值。區間（$135-145 billion、1,350 至 1,450 億）首數字借用尾端量級。"""
    t = _ng_norm(text, source)
    out = []
    taken = [False] * (len(t) + 1)

    def claim(s, e):
        if any(taken[s:e]):
            return False
        for i in range(s, e):
            taken[i] = True
        return True

    if not source:
        for m in re.finditer(r'(?:((?:19|20)\d{2})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日'
                             r'|(?<![\d/.])(\d{1,2})/(\d{1,2})(?![\d/])', t):
            if not claim(m.start(), m.end()):
                continue
            if m.group(2):
                out.append({'kind': 'date', 'mo': int(m.group(2)), 'dy': int(m.group(3)),
                            'year': m.group(1), 'raw': m.group(0), 'span': m.span()})
            else:
                out.append({'kind': 'date', 'mo': int(m.group(4)), 'dy': int(m.group(5)),
                            'year': None, 'raw': m.group(0), 'span': m.span()})
        for m in re.finditer(r'(?<![a-z0-9])q([1-4])(?![0-9])|第\s*([1-4])\s*季', t):
            if claim(m.start(), m.end()):
                out.append({'kind': 'quarter', 'q': int(m.group(1) or m.group(2)),
                            'raw': m.group(0), 'span': m.span()})
        for m in re.finditer(r'(?<![\d.])((?:19|20)\d{2})(?:\s*年)?(?![\d.]|\s*(?:億|萬|千|兆|billion|million))', t):
            if claim(m.start(), m.end()):
                out.append({'kind': 'year', 'year': m.group(1), 'raw': m.group(0), 'span': m.span()})
        for m in re.finditer(r'(?<![\d.])(\d{1,2})\s*月(?![\d底初中])|(?<![\d.])(\d{1,2})\s*月(?=[底初中])', t):
            if claim(m.start(), m.end()):
                out.append({'kind': 'month', 'mo': int(m.group(1) or m.group(2)),
                            'raw': m.group(0), 'span': m.span()})
    for m in _NG_NUM_PAT.finditer(t):
        if not claim(m.start(1), m.end(1)):
            continue
        num = m.group(1)
        v = float(num)
        scale = _ng_scale_from(m.group(2), m.group(3), m.group(4))
        if scale == 1.0:
            rm = _NG_RANGE_TAIL.match(t, m.end())
            if rm and (rm.group(1) or rm.group(2) or rm.group(3)):
                scale = _ng_scale_from(rm.group(1), rm.group(2), rm.group(3))
        dec = len(num.split('.')[1]) if '.' in num else 0
        tol = 0.5 * (10 ** -dec) * scale if scale > 1 else 1e-9
        pct = scale == 1.0 and bool(_NG_PCT_TAIL.match(t, m.end()))
        model = bool(re.search(r'[a-z]\s$', t[max(0, m.start(1) - 2):m.start(1)])) \
            or bool(scale == 1.0 and re.match(r'[a-z]', t[m.end(1):m.end(1) + 1]))
        out.append({'kind': 'num', 'v': v, 'scaled': v * scale, 'tol': tol, 'scaled_flag': scale > 1,
                    'pct': pct, 'dec': dec, 'model': model, 'raw': m.group(0).strip(), 'span': m.span()})
    return out

def _ng_num_supported(tok, src_nums):
    for s in src_nums:
        if s['kind'] != 'num':
            continue
        if abs(s['scaled'] - tok['scaled']) <= max(tok['tol'], s['tol']) + 1e-9 * max(1.0, abs(tok['scaled'])):
            return True
        if not tok['scaled_flag'] and abs(s['v'] - tok['v']) < 1e-9:
            return True
        # 百分比四捨五入：原文 12.3%、卡片 12% 或 12.3% 皆可（卡片精度以內）
        if tok.get('pct') and s.get('pct') and abs(s['v'] - tok['v']) <= 0.5 * (10 ** -tok.get('dec', 0)) + 1e-9:
            return True
    return False

def _ng_year_supported(year, src_norm):
    if re.search(r'(?<!\d)' + year + r'(?!\d)', src_norm):
        return True
    yy = year[2:]
    # FY26／FY 2026／fiscal 26：視同 2026 財年
    return re.search(r"\bfy\s*'?" + yy + r'(?!\d)|\bfiscal\s+(?:year\s+)?\'?' + yy + r'(?!\d)', src_norm) is not None

def _ng_token_supported(tok, src_norm, src_nums):
    k = tok['kind']
    if k == 'num':
        return _ng_num_supported(tok, src_nums)
    if k == 'year':
        # 11-29：今年年份比照 fact_audit 白名單（11-28 SpaceX 卡「2026 年」誤刪）
        return tok['year'] == str(NOW.year) or _ng_year_supported(tok['year'], src_norm)
    if k == 'quarter':
        q = tok['q']
        return bool(re.search(r'(?<![a-z0-9])q' + str(q) + r'(?![0-9])', src_norm)
                    or re.search(r'(?<!\d)' + str(q) + r'(?:st|nd|rd|th)?[\s-]+quarter', src_norm)
                    or re.search(r'第\s*' + str(q) + r'\s*季', src_norm))
    if k == 'month':
        mo = tok['mo']
        if not 1 <= mo <= 12:
            return False
        return mo == NOW.month or re.search(r'\b' + _FA_MONTHS[mo - 1], src_norm) is not None \
            or re.search(r'(?<!\d)' + str(mo) + r'\s*月', src_norm) is not None
    if k == 'date':
        mo, dy = tok['mo'], tok['dy']
        if not (1 <= mo <= 12 and 1 <= dy <= 31):
            return False
        if tok.get('year') and not _ng_year_supported(tok['year'], src_norm) \
                and tok['year'] != str(NOW.year):
            return False
        if (mo, dy) == (NOW.month, NOW.day) or _fa_date_supported(src_norm, mo, dy) \
                or re.search(r'(?<!\d)' + str(mo) + r'\s*月\s*' + str(dy) + r'\s*日', src_norm):
            return True
        # 近 7 天內的日期多半是文章發布日（RSS 素材常不帶發布日），比照 fact_audit 視為無法判定、不刪
        try:
            back = (NOW.date() - NOW.replace(month=mo, day=dy).date()).days
        except ValueError:
            return False
        return 0 < back <= 7
    return True

def numbers_unsupported(text, source_text):
    """text 中找不到原文出處的數字字串清單（空清單＝全部有出處）。"""
    src_norm = _ng_norm(source_text, source=True)
    src_nums = _ng_extract(source_text, source=True)
    return [t['raw'] for t in _ng_extract(text) if not _ng_token_supported(t, src_norm, src_nums)]

def numbers_contradict(title, body, source_text=None):
    """標題與內文數字矛盾（11-16 審查 M2 修正）：只有「標題數字在原文找不到，而內文有接近值
    （0.8～1.25 倍、超出顯示精度）且該值在原文找得到」才算，例如標題 68.7 萬、內文與原文 678,000。
    年增對比、財測、不同年度（92 億 vs 去年 75 億）因標題值本身有出處，不判矛盾；
    型號（RTX 5090 vs 5080）與年份不列入比較；沒有原文時無法判定，回傳空清單。回傳 [(標題字串, 內文字串)]。"""
    if not source_text:
        return []
    src_norm = _ng_norm(source_text, source=True)
    src_nums = _ng_extract(source_text, source=True)

    def _cands(text):
        return [t for t in _ng_extract(text) if t['kind'] == 'num' and not t.get('model')
                and (t['scaled_flag'] or t['scaled'] >= 1000)]
    out = []
    for a in _cands(title):
        if _ng_token_supported(a, src_norm, src_nums):
            continue
        for b in _cands(body):
            if a['scaled'] <= 0 or b['scaled'] <= 0:
                continue
            if not 0.8 <= a['scaled'] / b['scaled'] <= 1.25:
                continue
            if abs(a['scaled'] - b['scaled']) <= max(a['tol'], b['tol']) + 1e-9 * a['scaled']:
                continue
            if _ng_token_supported(b, src_norm, src_nums):
                out.append((a['raw'], b['raw']))
    return out

_CMP_NUM_TAIL = r'(?:率|幅)?\s*(?:約|達|逾|超過|近)?\s*[0-9０-９]'
_CMP_CARD = {
    'q': re.compile(r'較上季|較前季|較上一季|環比'
                    r'|(?<![0-9０-９本第一二三四上下前每])季(?:增|減|成長|衰退)' + _CMP_NUM_TAIL),
    'y': re.compile(r'較去年|較上年|較前一年|同比|去年同期'
                    r'|(?<![0-9０-９今去明本前後每])年(?:增|減|成長|衰退)' + _CMP_NUM_TAIL),
}
_CMP_SRC = {
    'q': re.compile(r'quarter[- ](?:over|on)[- ]quarter|\bq/q\b|\bqoq\b|sequential'
                    r'|(?:previous|prior|last|preceding|year-earlier) quarter|a quarter (?:ago|earlier)'
                    r'|(?:from|compared (?:to|with)|vs\.?|versus) (?:the )?(?:q[1-4]\b|\w+ quarter)'
                    r'|較上季|較前季|季增|季減|環比|上一季|前一季', re.I),
    'y': re.compile(r'year[- ](?:over|on)[- ]year|\by/y\b|\byoy\b|year[- ](?:ago|earlier)'
                    r'|a year (?:ago|earlier|before)|(?:previous|prior|last) year'
                    r'|same (?:period|quarter|month) (?:last|a|of last) year|\bcagr\b|compound annual'
                    r'|prior[- ]year|year[- ]earlier|(?:from|compared (?:to|with)|vs\.?|versus) (?:19|20)\d\d'
                    r'|年增|年減|去年|同比|年成長', re.I),
}

def compare_unsupported(text, source_text):
    """11-29 C：text 寫了季比／年比，原文卻沒有對應比較基準 → 回傳卡片上的比較詞清單。"""
    out = []
    for k, pat in _CMP_CARD.items():
        m = pat.search(text or '')
        if m and not _CMP_SRC[k].search(source_text or ''):
            out.append(re.sub(r'(?:\s|[0-9０-９]|約|達|逾|超過|近)+$', '', m.group(0)))
    return out

def _ng_drop_unsupported_sentences(text, source_text, check_compare=False):
    """刪除含無出處數字的句子，回傳 (新文字, 被刪的數字清單)。
    check_compare：一併刪除「比較基準原文沒有」的句子（numeric_gate 卡片 body 用；週報不用）。"""
    parts = _fa_split_sentences(text or '')
    kept, dropped = [], []
    for p in parts:
        if not p.strip():
            continue
        bad = numbers_unsupported(p, source_text)
        if check_compare and COMPARE_GATE:
            bad = bad + [c + '（原文無比較基準）' for c in compare_unsupported(p, source_text)]
        if bad:
            dropped.extend(bad)
        else:
            kept.append(p)
    return ''.join(kept).strip(), dropped

def numeric_gate(data, news_by_cat):
    """程式數字閘門：title 數字找不到原文 → 移除該卡（若內文有接近且有出處的值，記為「標題與內文矛盾」）；
    body 含無出處數字的句子刪除，刪完為空 → 移除。
    找不到素材的卡（來源空白或非素材網址）以空字串當原文：title 有數字即移除、body 數字句刪除。"""
    idx = _fa_index_materials(news_by_cat)
    stats = RUN_STATS.setdefault('numeric_gate', {'runs': 0, 'removed': 0, 'sentences_dropped': 0,
                                                 'contradiction_removed': 0, 'no_material': 0, 'items': []})
    stats['runs'] += 1
    for sec in ('hw', 'corp', 'app'):
        removals = []
        for item in data.get(sec, []) or []:
            if not isinstance(item, dict) or _is_placeholder(item):
                continue
            try:
                mat = _material_for(item, idx)
                if mat is None:
                    stats['no_material'] += 1
                src = mat['text'] if mat else ''
                title = item.get('title') or ''
                bad_title = numbers_unsupported(title, src)
                conflict = numbers_contradict(title, item.get('body') or '', src) if bad_title else []
                if _reporting():
                    # 12-07 A：判定模式——只記違規（標題＝high、body 句＝medium），不刪句也不移除，交整卡重寫
                    reason = ''
                    if conflict or bad_title:
                        reason = ('標題與內文數字矛盾：' + '、'.join(f"{a} vs {b}" for a, b in conflict)) if conflict \
                            else ('標題數字無原文出處：' + '、'.join(bad_title))
                        _viol(item, 'numeric_gate', 'title', title, reason, 'high')
                    for p_ in _fa_split_sentences(item.get('body') or ''):
                        if not p_.strip():
                            continue
                        bad_ = numbers_unsupported(p_, src)
                        if COMPARE_GATE:
                            bad_ = bad_ + [c + '（原文無比較基準）' for c in compare_unsupported(p_, src)]
                        if bad_:
                            r_ = 'body 數字無原文出處：' + '、'.join(bad_)
                            _viol(item, 'numeric_gate', 'body', p_.strip(), r_)
                            reason = reason or r_
                elif conflict:
                    # 標題數字無出處、內文接近值有出處 → 標題寫錯（例：68.7 萬 vs 678,000）
                    removals.append(item)
                    stats['contradiction_removed'] += 1
                    reason = '標題與內文數字矛盾：' + '、'.join(f"{a} vs {b}" for a, b in conflict)
                elif bad_title:
                    removals.append(item)
                    reason = '標題數字無原文出處：' + '、'.join(bad_title)
                else:
                    new_body, dropped = _ng_drop_unsupported_sentences(item.get('body') or '', src, check_compare=True)
                    reason = ''
                    if dropped:
                        stats['sentences_dropped'] += 1
                        reason = 'body 數字無原文出處：' + '、'.join(dropped)
                        if not new_body:
                            removals.append(item)
                        else:
                            item['body'] = new_body
                if reason:
                    _gate_reason_set('numeric_gate', title, reason)
                    if len(stats['items']) < 30:
                        stats['items'].append({'sec': sec, 'title': title[:60], 'reason': reason[:120],
                                               'removed': any(item is r for r in removals)})
                    print(f"  ✂ 數字閘門[{sec}] {title[:40]}：{reason[:80]}")
            except Exception as e:
                print(f"  ⚠ 數字閘門單張處理失敗（略過該張）：{e}")
        if removals:
            stats['removed'] += len(removals)
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
    return stats

# ── 實體閘門（11-24）──
# 卡片 body／impact／insight／chain 提到的公司、組織、地點必須出自該卡素材原文。
# 別名表：重用 scripts/attention_aliases.json 的公司條目（產品名別名除外，改走字面比對），
# 再補 ENTITY_GATE_EXTRA（地點、組織、常見台廠／供應鏈公司，以及既有公司缺的別名）。
# 卡片中未被別名表涵蓋的英文專有名詞（含大寫字母的英文詞，例：HANMI、Decart、SMIC）一律以字面
# （不分大小寫）比對原文；通用技術詞（AI、HBM、GPU…）不算實體。
_EG_ALIAS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'attention_aliases.json')
# attention_aliases 裡屬於「產品名」的別名：不當公司別名用（卡片寫 Gemini 而原文只有 Google 不算有出處）
_EG_PRODUCT_ALIASES = frozenset(('ChatGPT', 'Claude', 'Gemini', 'DeepMind', 'Llama', 'Grok', 'Qwen', '通義'))
# (key, type, 別名, 排除詞)；key 與 attention_aliases 相同者合併別名
ENTITY_GATE_EXTRA = [
    # 地點（國家別名含國民形容詞與主要城市／州：原文寫城市、卡片寫國家，視為有出處）
    ('台灣', 'place', ['台灣', '臺灣', 'Taiwan', 'Taiwanese', 'Taipei', 'Hsinchu', 'Taichung', 'Tainan', 'Kaohsiung'], []),
    ('美國', 'place', ['美國', 'US', 'U.S.', 'USA', 'United States', 'America', 'American', 'Americans',
                     'Washington', 'California', 'Texas', 'Arizona', 'Silicon Valley', 'New York', 'Ohio', 'Oregon'], []),
    ('中國', 'place', ['中國', '大陸', 'China', 'Chinese', 'PRC', 'Beijing', 'Shanghai', 'Shenzhen'], ['中國信託']),
    ('日本', 'place', ['日本', 'Japan', 'Japanese', 'Tokyo'], []),
    ('韓國', 'place', ['韓國', '南韓', 'Korea', 'Korean', 'Seoul'], []),
    ('新加坡', 'place', ['新加坡', 'Singapore', 'Singaporean'], []),
    ('印度', 'place', ['印度', 'India', 'Indian'], []),
    ('歐洲', 'place', ['歐洲', '歐盟', 'Europe', 'European', 'Europeans', 'European Union', 'EU'], []),
    ('德國', 'place', ['德國', 'Germany', 'German'], []),
    ('英國', 'place', ['英國', 'UK', 'U.K.', 'Britain', 'British', 'England', 'London'], []),
    ('法國', 'place', ['法國', 'France', 'French', 'Paris'], []),
    ('荷蘭', 'place', ['荷蘭', 'Netherlands', 'Dutch', 'Holland'], []),
    ('以色列', 'place', ['以色列', 'Israel', 'Israeli'], []),
    ('馬來西亞', 'place', ['馬來西亞', 'Malaysia', 'Malaysian', 'Penang'], []),
    ('越南', 'place', ['越南', 'Vietnam', 'Vietnamese'], []),
    ('泰國', 'place', ['泰國', 'Thailand', 'Thai'], []),
    ('墨西哥', 'place', ['墨西哥', 'Mexico', 'Mexican'], []),
    ('加拿大', 'place', ['加拿大', 'Canada', 'Canadian'], []),
    ('澳洲', 'place', ['澳洲', 'Australia', 'Australian'], []),
    ('沙烏地阿拉伯', 'place', ['沙烏地', '沙特', 'Saudi'], []),
    ('阿聯', 'place', ['阿聯', 'UAE', 'Emirates', 'Abu Dhabi', 'Dubai', '杜拜'], []),
    ('中東', 'place', ['中東', 'Middle East', 'Middle Eastern', 'Gulf'], []),
    ('香港', 'place', ['香港', 'Hong Kong'], []),
    # 11-25：英文別名比對只容許 's 與 s 結尾，形容詞（Southeast Asian）必須另列；
    # Megaspeed 卡因缺 'Southeast Asian' 誤刪「東南亞」句
    ('東南亞', 'place', ['東南亞', 'Southeast Asia', 'Southeast Asian', 'South-East Asia', 'South East Asia',
                       'South-East Asian', 'ASEAN'], []),
    ('東亞', 'place', ['東亞', 'East Asia', 'East Asian'], []),
    ('南亞', 'place', ['南亞', 'South Asia', 'South Asian'], ['南亞科', '南亞塑膠']),
    ('亞洲', 'place', ['亞洲', 'Asia', 'Asian', 'Asians'], []),
    ('亞太', 'place', ['亞太', 'Asia-Pacific', 'Asia Pacific', 'APAC'], []),
    ('北美', 'place', ['北美', 'North America', 'North American'], []),
    ('拉丁美洲', 'place', ['拉丁美洲', '拉美', 'Latin America', 'Latin American'], []),
    ('非洲', 'place', ['非洲', 'Africa', 'African'], []),
    ('印尼', 'place', ['印尼', 'Indonesia', 'Indonesian'], []),
    ('菲律賓', 'place', ['菲律賓', 'Philippines', 'Philippine', 'Filipino'], []),
    ('俄羅斯', 'place', ['俄羅斯', '俄國', 'Russia', 'Russian'], []),
    # 組織
    ('美國商務部', 'org', ['美國商務部', '商務部', 'Commerce Department', 'Department of Commerce', 'Commerce Secretary', 'Commerce Dept', 'Commerce Dept.', 'BIS'], []),
    ('白宮', 'org', ['白宮', 'White House'], []),
    ('美國國會', 'org', ['國會', 'Congress', 'Senate', 'House of Representatives', 'lawmakers'], []),
    ('聯準會', 'org', ['聯準會', 'Federal Reserve', 'Fed'], []),
    ('SEC', 'org', ['證券交易委員會', 'SEC', 'Securities and Exchange Commission'], []),
    ('FTC', 'org', ['聯邦貿易委員會', 'FTC', 'Federal Trade Commission'], []),
    # 既有公司補別名
    ('TSMC', 'company', ['台積', 'Taiwan Semiconductor'], []),
    ('NVIDIA', 'company', ['英偉達'], []),
    ('SK hynix', 'company', ['SK Hynix', 'Hynix'], []),
    ('Amazon', 'company', ['Amazon Web Services'], []),
    # 常見台廠／供應鏈公司（中文名需別名才能對到英文原文）
    ('MediaTek', 'company', ['聯發科', 'MediaTek'], []),
    ('ASE', 'company', ['日月光', 'ASE Technology', 'ASE Group'], []),
    ('Foxconn', 'company', ['鴻海', '富士康', 'Foxconn', 'Hon Hai'], []),
    ('Quanta', 'company', ['廣達', 'Quanta'], []),
    ('Wistron', 'company', ['緯創', 'Wistron'], []),
    ('Wiwynn', 'company', ['緯穎', 'Wiwynn'], []),
    ('Inventec', 'company', ['英業達', 'Inventec'], []),
    ('UMC', 'company', ['聯電', 'United Microelectronics', 'UMC'], []),
    ('SMIC', 'company', ['中芯', 'SMIC', 'Semiconductor Manufacturing International'], []),
    ('Delta', 'company', ['台達電', 'Delta Electronics'], []),
    ('ASUS', 'company', ['華碩', 'ASUS', 'Asustek'], []),
    ('Acer', 'company', ['宏碁', 'Acer'], []),
    ('Nanya', 'company', ['南亞科', 'Nanya'], []),
    ('Winbond', 'company', ['華邦', 'Winbond'], []),
    ('Alchip', 'company', ['世芯', 'Alchip'], []),
    ('Tencent', 'company', ['騰訊', 'Tencent'], []),
    ('Baidu', 'company', ['百度', 'Baidu'], []),
    ('ByteDance', 'company', ['字節跳動', 'ByteDance', 'TikTok'], []),
    ('Xiaomi', 'company', ['小米', 'Xiaomi'], []),
    ('SoftBank', 'company', ['軟銀', 'SoftBank'], []),
    ('Applied Materials', 'company', ['應用材料', 'Applied Materials'], []),
    ('Lam Research', 'company', ['科林研發', 'Lam Research'], []),
    ('Tokyo Electron', 'company', ['東京威力', 'Tokyo Electron'], []),
    ('HANMI', 'company', ['韓美半導體', 'HANMI', 'Hanmi'], []),
    ('Arm', 'company', ['安謀', 'Arm Holdings'], []),
]
# 通用詞（小寫比對；英文複數 s 會先去掉再查）：技術名詞、單位、職稱、財務縮寫，不算實體
_EG_GENERIC_TERMS = frozenset((
    'ai', 'agi', 'genai', 'gpu', 'cpu', 'npu', 'tpu', 'dpu', 'xpu', 'asic', 'fpga', 'soc', 'hbm', 'dram', 'nand',
    'sram', 'ssd', 'hdd', 'euv', 'duv', 'cowos', 'soic', 'cpo', 'osat', 'csp', 'asp', 'capex', 'opex', 'yoy',
    'qoq', 'mom', 'ipo', 'ceo', 'cfo', 'cto', 'coo', 'api', 'sdk', 'llm', 'vla', 'rag', 'saas', 'paas', 'iaas',
    'b2b', 'b2c', 'it', 'iot', 'pc', 'ar', 'vr', 'xr', 'ct', 'mr', 'mri', 'ev', 'adas', 'tc', 'tsv', 'ip', 'pcb',
    'abf', 'kpi', 'roi', 'etf', 'gw', 'mw', 'kw', 'tw', 'tb', 'gb', 'mb', 'pb', 'gbps', 'tbps', 'nm', 'ghz',
    'mhz', 'tops', 'tflops', 'pflops', 'eflops', 'flops', 'fy', 'ok', 'id', 'ui', 'ux', 'os', 'app', 'gpt',
    'agentic', 'agent', 'physical', 'reticle', 'limit', 'inference', 'token', 'ml', 'nlp', 'oem', 'odm', 'ems',
    'idm', 'fab', 'wafer', 'cmos', 'mems', 'led', 'oled', 'lcd', 'micro', 'rf', 'pmic', 'ddr', 'lpddr', 'gddr',
    'pcie', 'cxl', 'nvlink', 'ethernet', 'infiniband', 'sram', 'risc', 'arm64', 'x86', 'hpc', 'dc', 'aidc',
    'gaa', 'finfet', 'tco', 'sla', 'gdp', 'esg', 'r', 'd', 'm', 'a', 'q', 'h', 'vs', 'etc', 'inc', 'ltd', 'corp',
    'co', 'pro', 'max', 'ultra', 'mini', 'plus', 'beta', 'alpha', 'cloud', 'edge', 'data', 'center', 'chip',
    'chips', 'memory', 'server', 'servers', 'hyperscaler', 'neocloud', 'robotaxi', 'humanoid', 'copilot',
    'chatbot', 'open', 'source', 'ttm', 'eps', 'pe', 'nre', 'bom', 'ota', 'adr', 'mou', 'loi', 'poc',
    # 11-24 審查：公司名後綴（卡片寫全名、原文只寫簡稱時不可把後綴當未知實體）
    'electronics', 'technology', 'technologies', 'foundry', 'precision', 'platforms', 'semiconductor',
    'semiconductors', 'holdings', 'group', 'industries', 'industry', 'systems', 'solutions', 'devices',
    'international', 'global', 'labs', 'company', 'motor', 'motors', 'micro', 'instruments',
))
_EG_GENERIC_PAT = re.compile(r'^(?:q[1-4]|h[12]|fy\d{0,4}|hbm\d[a-z]?|l?p?g?ddr\d[a-z]?|pcie\d*|\d+g|n\d|a\d{2}|'
                             r'[a-z]{1,3}\d{1,4}[a-z]?)$', re.I)
_EG_LATIN_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]*(?:[&.\-][A-Za-z0-9]+)*")
_EG_TABLE = []

def _eg_table():
    """回傳 [{'key','type','aliases':[...],'exclude':[...]}]；只載入一次，別名檔讀不到時只用內建表。"""
    if _EG_TABLE:
        return _EG_TABLE
    merged = {}
    try:
        with open(_EG_ALIAS_FILE, 'r', encoding='utf-8') as f:
            for e in json.load(f).get('entities', []):
                if e.get('type') != 'company':
                    continue
                als = [a for a in e.get('aliases', []) if a not in _EG_PRODUCT_ALIASES]
                merged[e['key']] = {'key': e['key'], 'type': 'company', 'aliases': als,
                                    'exclude': list(e.get('exclude', []))}
    except Exception as ex:
        print(f"  ⚠ 實體閘門別名檔讀取失敗（改用內建表）：{ex}")
    for key, typ, als, exc in ENTITY_GATE_EXTRA:
        ent = merged.setdefault(key, {'key': key, 'type': typ, 'aliases': [], 'exclude': []})
        for a in als:
            if a not in ent['aliases']:
                ent['aliases'].append(a)
        ent['exclude'].extend(x for x in exc if x not in ent['exclude'])
    _EG_TABLE.extend(merged.values())
    return _EG_TABLE

def _eg_alias_pat(alias):
    """英文別名：字邊界，4 字元以內區分大小寫（與 attention_aliases 慣例一致），可接 's／s 結尾；中文別名：子字串。"""
    if re.search(r'[^\x00-\x7f]', alias):
        return re.compile(re.escape(alias))
    flags = 0 if len(alias) <= 4 else re.I
    return re.compile(r'(?<![A-Za-z0-9])' + re.escape(alias) + r"(?:'s|’s|s)?(?![A-Za-z0-9])", flags)

_EG_PAT_CACHE = {}

def _eg_find(ent, text):
    """回傳 ent 任一別名在 text 中的出現位置 [(s,e)]；排除詞先以等長空白遮掉。"""
    t = text
    for x in ent['exclude']:
        t = re.sub(re.escape(x), lambda m: ' ' * len(m.group(0)), t, flags=re.I)
    spans = []
    for a in ent['aliases']:
        p = _EG_PAT_CACHE.get(a)
        if p is None:
            p = _EG_PAT_CACHE[a] = _eg_alias_pat(a)
        spans.extend(m.span() for m in p.finditer(t))
    return spans

def _eg_is_generic(tok):
    low = tok.lower()
    if low in _EG_GENERIC_TERMS or _EG_GENERIC_PAT.match(low):
        return True
    return low.endswith('s') and len(low) > 2 and low[:-1] in _EG_GENERIC_TERMS

def _eg_source_ctx(src):
    src = _html_unescape(src or '')
    sents = [s for s in _fa_split_sentences(src) if s.strip()]
    return {'src': src, 'cache': {}, 'sents': sents, 'sent_nums': None}

def _eg_in_source(ent, ctx):
    k = ent['key']
    if k not in ctx['cache']:
        ctx['cache'][k] = bool(_eg_find(ent, ctx['src']))
    return ctx['cache'][k]

def _eg_literal_in_source(tok, ctx):
    k = 'lit:' + tok.lower()
    if k not in ctx['cache']:
        pat = r'(?<![A-Za-z0-9])' + re.escape(tok) + r"(?:'s|’s|s|es)?(?![A-Za-z0-9])"
        ctx['cache'][k] = re.search(pat, ctx['src'], re.I) is not None
    return ctx['cache'][k]

def _eg_mentions(text):
    """卡片文字中提到的別名表實體 [(ent, 字面)] 與其涵蓋位置。"""
    found, covered = [], [False] * (len(text) + 1)
    # 11-24 審查：最長字面優先，已被較長實體涵蓋的片段不再單獨檢查（「美國商務部」不另查「美國」）
    cands = []
    for ent in _eg_table():
        for s, e in (_eg_find(ent, text) or []):
            cands.append((e - s, s, e, ent))
    cands.sort(key=lambda c: (-c[0], c[1]))
    seen = set()
    for _, s, e, ent in cands:
        if any(covered[s:e]):
            continue
        for i in range(s, e):
            covered[i] = True
        if id(ent) not in seen:
            seen.add(id(ent))
            found.append((ent, text[s:e]))
    return found, covered

def _eg_cap_phrases(text, covered):
    """11-29 B：卡片中連續（以空白相連）的首字母大寫英文詞串，2 詞以上才回傳。
    別名表已涵蓋的詞、通用詞會切斷詞串（Tesla Megapack → 只剩 Megapack，不成串）。"""
    runs, cur, last_end = [], [], None
    for m in _EG_LATIN_TOKEN.finditer(text):
        tok = m.group(0).rstrip('.-&')
        e = m.start() + len(tok)
        ok = (len(tok) >= 2 and tok[0].isupper() and not any(covered[m.start():e])
              and not _eg_is_generic(tok))
        if ok and cur and last_end is not None and re.fullmatch(r'[ \t]{1,2}', text[last_end:m.start()]):
            cur.append((m.start(), e))
        else:
            if len(cur) >= 2:
                runs.append(cur)
            cur = [(m.start(), e)] if ok else []
        last_end = e if ok else None
    if len(cur) >= 2:
        runs.append(cur)
    return [text[r[0][0]:r[-1][1]] for r in runs]

def _eg_phrase_in_source(phrase, ctx):
    k = 'phr:' + phrase.lower()
    if k not in ctx['cache']:
        pat = r'(?<![A-Za-z0-9])' + r'[\s\-]*'.join(re.escape(w) for w in phrase.split()) \
            + r"(?:'s|’s|s|es)?(?![A-Za-z0-9])"
        ctx['cache'][k] = re.search(pat, ctx['src'], re.I) is not None
    return ctx['cache'][k]

def entities_unsupported(text, ctx):
    """text 中原文找不到的公司／組織／地點／英文專有名詞清單（空清單＝全部有出處）。"""
    found, covered = _eg_mentions(text)
    bad = [surf for ent, surf in found if not _eg_in_source(ent, ctx)]
    for m in _EG_LATIN_TOKEN.finditer(text):
        tok = m.group(0).rstrip('.-&')
        if len(tok) < 2 or not re.search(r'[A-Z]', tok) or any(covered[m.start():m.end()]):
            continue
        if _eg_is_generic(tok):
            continue
        if not _eg_literal_in_source(tok, ctx):
            bad.append(tok)
    # 11-29 B：每個詞各自在原文找得到、但整串不在（11-26 SpaceX 卡「Rocket Lab」：rocket、lab 分散出現）
    # 整串在原文找得到（含 HuggingFace 這類連寫）→ 撤銷逐詞判定
    for phrase in _eg_cap_phrases(text, covered):
        words = phrase.split()
        if _eg_phrase_in_source(phrase, ctx):
            bad = [x for x in bad if x not in words]
        elif not any(w in bad for w in words):
            bad.append(phrase)
    out = []
    for b in bad:
        if b not in out:
            out.append(b)
    return out

# 子句承接：後句以這些詞開頭＝省略主詞，沿用前句的地點／公司
_SCOPE_CARRY_START = re.compile(r'(?:預計|預估|計畫|計劃|將|並|擬|另|總投資|投資)')

def scope_expanded(sentence, ctx, title=''):
    """範圍擴大檢查：卡片子句同時寫了數字與地點（或非標題主角的公司／組織）時，該地點／公司必須出現在原文
    含同一數字的句子前後 ENTITY_SCOPE_WINDOW 句內。回傳違規說明清單。
    例：原文「The total investment is estimated at $7 billion」附近只有 Singapore，
    卡片寫「在新加坡與台灣投入約70億美元」→「台灣」違規。數字在原文找不到時不判（交給 numeric_gate）。"""
    if ctx['sent_nums'] is None:
        ctx['sent_nums'] = [_ng_extract(s, source=True) for s in ctx['sents']]
    title_keys = {ent['key'] for ent, _ in _eg_mentions(title or '')[0]}
    out = []
    carry = []   # 11-25：上一個「有實體、沒數字」的子句的實體，給緊接的「有數字、沒實體」子句承接
    for clause in re.split(r'[，,；;：:]', sentence or ''):
        toks = [t for t in _ng_extract(clause) if t['kind'] == 'num' and not t.get('model')
                and (t['scaled_flag'] or t.get('pct') or t['scaled'] >= 100)]
        # 地點一律檢查（不因出現在標題而豁免）；公司／組織若是標題主角則豁免（主角幾乎每句都出現，代名詞指涉多）
        ents = [(ent, surf) for ent, surf in _eg_mentions(clause)[0]
                if ent['type'] == 'place' or ent['key'] not in title_keys]
        if not toks:
            carry = ents
            continue
        if not ents:
            # 11-25 Micron 漏網：「Micron 正加速在新加坡與台灣的…產能擴張，預計投資約 70 億美元」
            # 地點與金額分在兩個子句，中文主詞省略、後句沿用前句的地點，改由前句承接。
            # 只在後句沒有自己的主詞（以「預計／計畫／將／並…」開頭）時承接；
            # 「受惠於日本客戶訂單，公司第三季營收達…」這類後句有主詞，不承接（審查建議 4）
            ents = carry if _SCOPE_CARRY_START.match(clause.lstrip(' \t　，,；;：:、')) else []
            carry = []
            if not ents:
                continue
        else:
            carry = []
        for tok in toks:
            hits = [i for i, nums in enumerate(ctx['sent_nums']) if _ng_num_supported(tok, nums)]
            if not hits:
                continue
            w = ENTITY_SCOPE_WINDOW
            idxs = sorted({j for i in hits for j in range(max(0, i - w), min(len(ctx['sents']), i + w + 1))})
            window = ' '.join(ctx['sents'][j] for j in idxs)
            for ent, surf in ents:
                if not _eg_find(ent, window):
                    msg = f"{surf} 不在原文「{tok['raw']}」附近"
                    if msg not in out:
                        out.append(msg)
    return out

def _eg_log(sec, title, action, reason):
    try:
        log = RUN_STATS.setdefault('gate_removed', [])
        if len(log) < GATE_LOG_MAX:
            log.append({'section': sec, 'title': (title or '')[:60], 'gate': 'entity_gate',
                        'action': action, 'reason': (reason or '')[:120]})
    except Exception:
        pass

def entity_gate(data, news_by_cat):
    """實體閘門：chain 節點含原文沒有的實體 → 刪節點（剩不到 2 個清空整條）；
    body／impact／insight 含原文沒有的實體、或範圍擴大的句子 → 刪句；body 刪光 → 移除該卡（比照 numeric_gate）。
    headline_only／desc_only 卡略過（管線最後由 scrub_* 決定性清理）；找不到素材的卡略過並計數。
    句子／節點層級的刪除直接寫進 RUN_STATS['gate_removed']（_run_gate 只記整卡移除與評級變化）。"""
    idx = _fa_index_materials(news_by_cat)
    stats = RUN_STATS.setdefault('entity_gate', {'runs': 0, 'cards_checked': 0, 'removed': 0,
                                                'chain_nodes_dropped': 0, 'chains_cleared': 0,
                                                'sentences_dropped': 0, 'scope_dropped': 0,
                                                'no_material': 0, 'items': []})
    stats['runs'] += 1
    for sec in ('hw', 'corp', 'app'):
        removals = []
        for item in data.get(sec, []) or []:
            # 12-07 A：判定模式下 desc_only 卡也查（只查 body，分析欄最後由 B 覆寫）
            if not isinstance(item, dict) or _is_placeholder(item) or item.get('headline_only') \
                    or (item.get('desc_only') and not _reporting()):
                continue
            try:
                mat = _material_for(item, idx)
                if mat is None:
                    stats['no_material'] += 1
                    continue
                stats['cards_checked'] += 1
                if _reporting():
                    _entity_report(item, mat, stats)
                    continue
                ctx = _eg_source_ctx(mat['text'])
                title = item.get('title') or ''
                events = []
                chain = item.get('chain')
                if isinstance(chain, list) and chain:
                    kept = []
                    for node in chain:
                        label = node.get('label', '') if isinstance(node, dict) else str(node)
                        bad = entities_unsupported(label, ctx)
                        if bad:
                            stats['chain_nodes_dropped'] += 1
                            events.append(('chain_node_removed', '原文無：' + '、'.join(bad) + '｜' + label))
                        else:
                            kept.append(node)
                    if len(kept) < len(chain):
                        if len(kept) < 2 and kept:
                            stats['chains_cleared'] += 1
                            events.append(('chain_cleared', f'刪節點後剩 {len(kept)} 個，整條清空'))
                            kept = []
                        elif not kept:
                            stats['chains_cleared'] += 1
                        item['chain'] = kept
                for field in ('body', 'impact', 'insight'):
                    text = item.get(field)
                    if not isinstance(text, str) or not text.strip():
                        continue
                    kept = []
                    for p in _fa_split_sentences(text):
                        if not p.strip():
                            continue
                        bad = entities_unsupported(p, ctx)
                        scope = [] if (bad or not ENTITY_SCOPE_GATE) else scope_expanded(p, ctx, title)
                        if bad:
                            stats['sentences_dropped'] += 1
                            events.append((f'sentence_removed:{field}', '原文無：' + '、'.join(bad) + '｜' + p.strip()))
                        elif scope:
                            stats['scope_dropped'] += 1
                            events.append((f'scope_removed:{field}', '範圍擴大：' + '；'.join(scope) + '｜' + p.strip()))
                        else:
                            kept.append(p)
                    new = ''.join(kept).strip()
                    if new != text.strip():
                        if field == 'body' and not new:
                            removals.append(item)
                        else:
                            item[field] = new
                if events:
                    removed = any(item is r for r in removals)
                    if removed:
                        body_ev = next((r for a, r in events if a.endswith(':body')), events[0][1])
                        _gate_reason_set('entity_gate', title, 'body 全部句子含原文沒有的實體或範圍擴大：' + body_ev)
                    for action, reason in events:
                        _eg_log(sec, title, action, reason)
                        if len(stats['items']) < 30:
                            stats['items'].append({'sec': sec, 'title': title[:60], 'action': action,
                                                   'reason': reason[:120], 'removed': removed})
                        print(f"  ✂ 實體閘門[{sec}] {title[:30]}：{action} {reason[:70]}")
            except Exception as e:
                print(f"  ⚠ 實體閘門單張處理失敗（略過該張）：{e}")
        if removals:
            stats['removed'] += len(removals)
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
    return stats

# ── 未來日期閘門（11-25）──
_FD_FUTURE_MARKERS = re.compile(r'將|預計|預定|預期|預估|計畫|計劃|可望|即將|有望|明年|下週|下周|下個?月|擬|排定|'
                                r'屆時|準備|打算|目標|規劃|安排|預告|預訂|scheduled|expected|will|plans?\b', re.I)
# 審查 must-fix 1：只認「M月D日」「YYYY年M月D日」與英文「Month D」，不採斜線（3/4、7/16、12/13 是分數／比例）
_FD_ZH_DATE = re.compile(r'(?:((?:19|20)\d{2})\s*年\s*)?(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]')
# 審查建議 3：英文月份須首字母大寫（區分大小寫），避免「may 5 times」被當 May 5
_FD_EN_DATE = re.compile(r'\b(January|February|March|April|May|June|July|August|September|October|November|December|'
                         r'Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sept?\.?|Oct\.?|Nov\.?|Dec\.?)'
                         r'\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*((?:19|20)\d{2}))?(?![\d])')
# 審查 must-fix 2：期間描述（財年結束、截至某日）不是「事件已發生」的敘述，不判未來
_FD_PERIOD_MARKERS = re.compile(r'財年|會計年度|年度結束|截至|截止|為止|日止|fiscal|ending|ended|end of', re.I)
FD_NO_YEAR_MAX_DAYS = 60

def _fd_is_future(mo, dy, year):
    """有寫年份：照實際日期判斷是否晚於執行日。沒寫年份：只有今年該日期晚於執行日、且差距
    <= FD_NO_YEAR_MAX_DAYS 天才算未來；超過一律視為過去（例：1 月執行時「6月30日完成收購」指去年）。"""
    from datetime import date
    today = NOW.date()
    try:
        d = date(int(year) if year else today.year, mo, dy)
    except ValueError:
        return False
    diff = (d - today).days
    if year:
        return diff > 0
    return 0 < diff <= FD_NO_YEAR_MAX_DAYS

def future_dates_in(sentence):
    """句子中晚於執行日（台北時間）、且所在子句沒有未來語氣的明確日期字串清單。
    以子句（，；切開）判斷語氣：「三星於11月29日的財報會議表示，…目標在2030年前…」後半的「目標」不救前半。"""
    out = []
    for clause in re.split(r'[，,；;]', sentence or ''):
        if not clause.strip() or _FD_FUTURE_MARKERS.search(clause) or _FD_PERIOD_MARKERS.search(clause):
            continue
        zh = clause.translate(_NG_FW)
        for m in _FD_ZH_DATE.finditer(zh):
            if _fd_is_future(int(m.group(2)), int(m.group(3)), m.group(1)):
                out.append(m.group(0).strip())
        for m in _FD_EN_DATE.finditer(clause):
            mo = _FA_MONTHS.index(m.group(1)[:3].lower()) + 1
            if _fd_is_future(mo, int(m.group(2)), m.group(3)):
                out.append(m.group(0))
    return out

def _echo_norm(s):
    return re.sub(r'[\W_]+', '', s or '').lower()

def body_echoes_title(item):
    """11-29 E：body 只是標題重講（含只差標點、或六成以上字元雙字組都在標題內且不比標題長 30%）。"""
    t, b = _echo_norm(item.get('title')), _echo_norm(item.get('body'))
    if not b:
        return True
    if not t:
        return False
    if set(re.findall(r'\d+(?:\.\d+)?', b)) - set(re.findall(r'\d+(?:\.\d+)?', t)):
        return False
    if b in t or (t in b and len(b) - len(t) < 8):
        return True
    bg = {b[i:i + 2] for i in range(len(b) - 1)}
    tg = {t[i:i + 2] for i in range(len(t) - 1)}
    return bool(bg) and len(bg & tg) / len(bg) >= 0.6 and len(b) <= len(t) * 1.3

def drop_title_echo_cards(data):
    """body 只是重講標題、且 impact／insight 皆空的卡 → 移除；分類空了補佔位卡。"""
    stats = RUN_STATS.setdefault('title_echo_gate', {'runs': 0, 'removed': 0, 'items': []})
    stats['runs'] += 1
    for sec in ('hw', 'corp', 'app'):
        removals = []
        for item in data.get(sec, []) or []:
            if not isinstance(item, dict) or _is_placeholder(item):
                continue
            if (item.get('impact') or '').strip() or (item.get('insight') or '').strip():
                continue
            if body_echoes_title(item):
                removals.append(item)
                _gate_reason_set('title_echo_gate', item.get('title'), '內文只重講標題，沒有額外資訊')
                if len(stats['items']) < 30:
                    stats['items'].append({'sec': sec, 'title': (item.get('title') or '')[:60],
                                           'headline_only': bool(item.get('headline_only'))})
        if removals:
            stats['removed'] += len(removals)
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
    return stats

# ── 12-07 補寫分析（ANALYSIS_FILL）──────────────────────────────────────────
AF_CHUNK = 6            # 每次 Groq 呼叫最多幾張卡（TPM 8K 保護；日常 3–6 張＝一次呼叫）
AF_ITEMS_MAX = 30
# 12-07：產業通用縮寫不是新增的公司或產品，不必出自內文（只放產業術語，不放任何公司名）
_AF_GENERIC = {'ai', 'gpu', 'gpus', 'cpu', 'tpu', 'npu', 'asic', 'hbm', 'dram', 'nand', 'ssd', 'cowos',
               'osat', 'csp', 'capex', 'asp', 'ic', 'pcb', 'abf', 'euv', 'idm', 'oem', 'odm', 'ems',
               'llm', 'genai', 'api', 'saas', 'roi', 'r&d', 'b2b', 'ip'}
# 12-07 審查：中文公司／地名不在 title/body（含其英文別名）即不合格；中文數量詞須原字串出現
_AF_ZH_NAMES = {
    '台積電': ('台積', 'tsmc'), '三星': ('samsung',), '海力士': ('hynix',), '美光': ('micron',),
    '輝達': ('nvidia',), '英特爾': ('intel',), '超微': ('amd',), '高通': ('qualcomm',),
    '博通': ('broadcom',), '鴻海': ('foxconn', 'hon hai'), '廣達': ('quanta',), '緯創': ('wistron',),
    '英業達': ('inventec',), '和碩': ('pegatron',), '仁寶': ('compal',), '日月光': ('ase',),
    '聯發科': ('mediatek',), '聯電': ('umc',), '華為': ('huawei',), '中芯': ('smic',),
    '阿里巴巴': ('阿里', 'alibaba'), '騰訊': ('tencent',), '字節跳動': ('字節', 'bytedance'),
    '百度': ('baidu',), '小米': ('xiaomi',), '微軟': ('microsoft',), '谷歌': ('google',),
    '亞馬遜': ('amazon', 'aws'), '蘋果': ('apple',), '甲骨文': ('oracle',), '軟銀': ('softbank',),
    '特斯拉': ('tesla',), '艾司摩爾': ('asml',), '應用材料': ('applied materials',),
    '東京威力': ('tokyo electron',), '超微半導體': ('amd',),
    '中國': ('china', '大陸', '陸廠'), '美國': ('u.s.', 'us', 'united states', '華府', '白宮', '商務部'),
    '台灣': ('taiwan',), '日本': ('japan',), '韓國': ('korea', '南韓'), '歐洲': ('europe', '歐盟', 'eu'),
    '印度': ('india',), '越南': ('vietnam',), '墨西哥': ('mexico',), '馬來西亞': ('malaysia',),
    '德州': ('texas',), '中東': ('middle east', '沙烏地', 'saudi', '阿聯', 'uae'),
}
def _af_has(alias, src_l):
    """英文別名用字邊界比對（避免 ase 命中 increase、us 命中 status）；中文別名用子字串"""
    if alias.isascii():
        return re.search(r'(?<![a-z])' + re.escape(alias) + r'(?![a-z])', src_l) is not None
    return alias in src_l

_AF_ZH_NUM_PAT = re.compile(r'[一二兩三四五六七八九十百千萬億半]+(?:成|倍|家|座|年|季|個月|週|億|萬|%)')
_AF_STOCK_PAT = re.compile(r'股價|股票|目標價|本益比|股市|漲停|跌停|市值')
_AF_NUM_PAT = re.compile(r'\d+(?:[.,]\d+)*')
_AF_LATIN_PAT = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9\-_/.]*[A-Za-z0-9])?')

def _af_missing_fields(item):
    return [f for f in ('impact', 'insight')
            if not (item.get(f) if isinstance(item.get(f), str) else '').strip()]

def _af_check_text(field, text, src):
    """程式閘門：回傳 None 表示合格，否則回傳不合格理由。src＝title＋body。"""
    if not isinstance(text, str) or not text.strip():
        return f'{field} 空白'
    text = text.strip()
    lo, hi = (20, 200) if field == 'impact' else (10, 100)
    if not (lo <= len(text) <= hi):
        return f'{field} 長度 {len(text)} 不在 {lo}–{hi}'
    src_l = src.lower()
    src_nc = src_l.replace(',', '')
    for n in _AF_NUM_PAT.findall(text):
        n2 = n.rstrip('.,').replace(',', '').lower()
        # 邊界比對：避免「3」被 body 的「2030」「30」吃掉（12-07 審查）
        if n2 and not re.search(r'(?<![\d.])' + re.escape(n2) + r'(?![\d])', src_nc):
            return f'{field} 數字 {n} 不在 title/body'
    for tok in _AF_LATIN_PAT.findall(text):
        tok = tok.rstrip('.-_/')
        if len(tok) < 2:
            continue
        if not (tok[0].isupper() or any(c.isdigit() for c in tok)):
            continue
        if (tok.lower() not in src_l and tok.lower() not in _AF_GENERIC
                and not any(zh in src_l for zh, al in _AF_ZH_NAMES.items() if tok.lower() in al)):
            return f'{field} 英文詞 {tok} 不在 title/body'
    for zh, alias in _AF_ZH_NAMES.items():
        if zh in text and zh not in src_l and not any(_af_has(a, src_l) for a in alias):
            return f'{field} 名稱 {zh} 不在 title/body'
    for zn in _AF_ZH_NUM_PAT.findall(text):
        if zn not in src:
            return f'{field} 數量 {zn} 不在 title/body'
    if _AF_STOCK_PAT.search(text):
        return f'{field} 提到股價／股票'
    for p in FORBIDDEN_PATS:
        if p.search(text):
            return f'{field} 命中禁句'
    return None

def _af_call(prompt, max_tokens):
    """單次 Groq 呼叫；finish_reason=length 或 JSON 壞一律丟例外（不取殘句）。"""
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    sys_msg = ('你是供應鏈分析編輯，輸出只能是 JSON 物件。只能使用使用者提供的卡片 title 與 body 中的事實，'
               '不得加入新公司、新數字、新日期、新地名。全程繁體中文（台灣用語）。')
    models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    response = None
    for model in models:
        try:
            response = client.chat.completions.create(
                model=model, reasoning_effort="low",
                messages=[{"role": "system", "content": sys_msg}, {"role": "user", "content": prompt}],
                temperature=0.2, max_tokens=max_tokens)
            _groq_mark(response)
            break
        except Exception as e:
            _groq_mark(None)
            if getattr(e, 'status_code', None) == 413 and model != models[-1]:
                continue
            raise
    ch = response.choices[0]
    raw = (ch.message.content or '').strip()
    if ch.finish_reason == 'length':
        raise ValueError(f"補寫分析回應被截斷（finish_reason=length，{len(raw)} 字元）")
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
    return json.loads(raw)

def _af_prompt(chunk):
    lines = []
    for n, (sec, item, need) in enumerate(chunk, 1):
        lines.append(f"[{n}] 需補欄位：{'、'.join(need)}\ntitle：{item.get('title', '')}\nbody：{item.get('body', '')}")
    return (
        "以下每張卡片缺少部分分析欄位。請只根據該卡 title 與 body 已有的事實，推論補寫「需補欄位」。\n"
        "欄位定義：\n"
        "- impact：供應鏈影響分析，繁體中文 2–3 句（20–200 字），寫上下游影響的方向（用 ↑ 或 ↓）與機制，不提股價。\n"
        "- insight：注意方向，繁體中文 1 句（10–100 字）的投資觀察。\n"
        "硬性規則：\n"
        "1. 只能使用 title／body 中出現的事實；不得加入 title／body 沒有的公司、產品型號、數字、日期、地名；"
        "文中若出現英文公司或產品名，必須與 title／body 拼法相同。\n"
        "2. 屬於推論的內容用推論語氣（例如「可能」「若…則」）；不得把推論寫成已發生的事實。\n"
        "3. 不得提股價、股票、目標價。\n"
        "4. 只輸出一個 JSON：{\"items\":[{\"id\":1,\"impact\":\"...\",\"insight\":\"...\"}, ...]}；"
        "id 為卡片編號，每張卡都要回，只含該卡需補的欄位。\n\n"
        + "\n\n".join(lines))

def fill_missing_analysis(data):
    """12-07：補寫 core／opp 卡缺的 impact／insight（限用 title＋body 事實）。
    不合格、漏答、Groq 失敗 → 移除該卡（分區空了補佔位卡）。"""
    stats = RUN_STATS['analysis_fill'] = {'tried': 0, 'filled': 0, 'removed': 0, 'items': []}
    if not ANALYSIS_FILL:
        return stats
    pending = []
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            if (isinstance(item, dict) and not _is_placeholder(item)
                    and item.get('rating') in ('core', 'opp') and _af_missing_fields(item)):
                pending.append((sec, item, _af_missing_fields(item)))
    stats['tried'] = len(pending)
    if not pending:
        print("  → 沒有缺 impact／insight 的卡，略過")
        return stats
    removals = []   # (item, reason)

    def _log(item, result, reason):
        if len(stats['items']) < AF_ITEMS_MAX:
            stats['items'].append({'title': (item.get('title') or '')[:60], 'result': result,
                                   'reason': (reason or '')[:120]})
    try:
        for i in range(0, len(pending), AF_CHUNK):
            chunk = pending[i:i + AF_CHUNK]
            _groq_wait_window()   # 距上一個 Groq 請求結束 ≥ GROQ_WINDOW_GAP 秒（本次執行第一個呼叫則不等）
            budget = 300 * len(chunk) + 1500
            try:
                res = _af_call(_af_prompt(chunk), budget)
                rows = res.get('items') if isinstance(res, dict) else None
                if not isinstance(rows, list):
                    raise ValueError('回應缺 items 陣列')
            except Exception as e:
                msg = f"Groq 失敗：{type(e).__name__}: {e}"[:120]
                print(f"  ⚠ 補寫分析 {msg}（本批 {len(chunk)} 張移除）")
                for sec, item, need in chunk:
                    removals.append((item, msg))
                continue
            by_id = {}
            for r in rows:
                if isinstance(r, dict):
                    try:
                        by_id.setdefault(int(r.get('id')), r)
                    except (TypeError, ValueError):
                        pass
            for n, (sec, item, need) in enumerate(chunk, 1):
                r = by_id.get(n)
                if r is None:
                    removals.append((item, '漏答（回應缺此編號）'))
                    continue
                src = (item.get('title') or '') + '\n' + (item.get('body') or '')
                bad = None
                new = {}
                for f in need:
                    v = r.get(f)
                    bad = _af_check_text(f, v, src)
                    if bad:
                        break
                    new[f] = v.strip()
                if bad:
                    removals.append((item, bad))
                    continue
                for f, v in new.items():
                    if not (item.get(f) if isinstance(item.get(f), str) else '').strip():   # 已有內容不覆蓋
                        item[f] = v
                stats['filled'] += 1
                _log(item, 'filled', '補：' + '、'.join(need))
    except Exception as e:
        # 非預期錯誤：尚未判定的待補卡全部視為失敗（硬需求）
        done = {id(it) for it, _ in removals} | {id(it) for it in (p[1] for p in pending if not _af_missing_fields(p[1]))}
        for sec, item, need in pending:
            if id(item) not in done:
                removals.append((item, f'補寫流程例外：{type(e).__name__}: {e}'[:120]))
    seen, topic = set(), set()
    for item, reason in removals:
        if id(item) in seen or id(item) in topic:
            continue
        if item.get('_af_topic_fallback'):
            # 12-07 B：desc_only 卡與分析欄被清空的卡，補寫不合格改用主題模板（最後手段，不移除）
            apply_topic_analysis(item)
            topic.add(id(item))
            _log(item, 'topic', reason)
            continue
        seen.add(id(item))
        _gate_reason_set('analysis_fill', item.get('title'), reason)
        _log(item, 'removed', reason)
    stats['removed'] = len(seen)
    stats['topic_fallback'] = len(topic)
    if seen:
        for sec in ('hw', 'corp', 'app'):
            lst = data.get(sec, []) or []
            keep = [it for it in lst if id(it) not in seen]
            if len(keep) != len(lst):
                data[sec] = keep if keep else [make_placeholder_item(sec)]
    print(f"  → 補寫分析：待補 {stats['tried']}、補上 {stats['filled']}、移除 {stats['removed']}")
    return stats

def future_date_gate(data, news_by_cat=None):
    """body／impact／insight 中「未來日期＋無未來語氣」的句子刪除；body 刪光移除該卡（比照 numeric_gate）。
    不需要素材，所有非佔位卡都檢查（headline_only 卡最後會被 scrub 成標題直譯句，這裡照樣先檢查）。
    逐句刪除寫進 RUN_STATS['gate_removed']（gate＝future_date_gate）。"""
    stats = RUN_STATS.setdefault('future_date_gate', {'runs': 0, 'sentences_dropped': 0, 'removed': 0, 'items': []})
    stats['runs'] += 1
    for sec in ('hw', 'corp', 'app'):
        removals = []
        for item in data.get(sec, []) or []:
            if not isinstance(item, dict) or _is_placeholder(item):
                continue
            try:
                title = item.get('title') or ''
                for field in ('body', 'impact', 'insight'):
                    text = item.get(field)
                    if not isinstance(text, str) or not text.strip():
                        continue
                    kept, dropped = [], []
                    for p in _fa_split_sentences(text):
                        if not p.strip():
                            continue
                        fut = future_dates_in(p)
                        if fut:
                            dropped.append((fut, p.strip()))
                        else:
                            kept.append(p)
                    if not dropped:
                        continue
                    if _reporting():
                        # 12-07 A：判定模式只記違規
                        for fut, p in dropped:
                            stats['reported'] = stats.get('reported', 0) + 1
                            _viol(item, 'future_date_gate', field, p,
                                  f"未來日期無未來語氣：{'、'.join(fut)}（執行日 {DATE_STR}）")
                        continue
                    new = ''.join(kept).strip()
                    if field == 'body' and not new:
                        removals.append(item)
                        _gate_reason_set('future_date_gate', title, 'body 全部句子為未來日期寫成已發生：' + dropped[0][1])
                    else:
                        item[field] = new
                    for fut, p in dropped:
                        stats['sentences_dropped'] += 1
                        reason = f"未來日期無未來語氣：{'、'.join(fut)}（執行日 {DATE_STR}）｜{p}"
                        try:
                            log = RUN_STATS.setdefault('gate_removed', [])
                            if len(log) < GATE_LOG_MAX:
                                log.append({'section': sec, 'title': title[:60], 'gate': 'future_date_gate',
                                            'action': f'sentence_removed:{field}', 'reason': reason[:120]})
                        except Exception:
                            pass
                        if len(stats['items']) < 30:
                            stats['items'].append({'sec': sec, 'title': title[:60], 'field': field, 'reason': reason[:120]})
                        print(f"  ✂ 未來日期閘門[{sec}] {title[:30]}：{reason[:80]}")
            except Exception as e:
                print(f"  ⚠ 未來日期閘門單張處理失敗（略過該張）：{e}")
        if removals:
            stats['removed'] += len(removals)
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
    return stats

# ══════════════════════════════════════════════════════════════════
#  12-07 D＋A＋B：主旨先行（gist）、閘門只判定＋整卡重寫、依素材等級決定格式
#  開關：GIST_FIRST／GATE_REWRITE／GATE_REWRITE_LLM_RECHECK／MATERIAL_TIER_FORMAT（見檔頭設定區）
#  違規紀錄存在卡片私有欄位 item['_viol'] = [{gate, field, text, reason, severity, hint?}]（寫檔前 _strip_private 移除）
#  field：title／body／impact／insight／chain
#  12-07 二審調整：重寫沒成功（呼叫失敗、截斷、漏答、超額、無素材）或重寫後仍違規 → 還原原卡走舊就地模式（最差＝main）；
#  只有分析欄違規 → 清空該欄交補寫分析，補寫也不合格才用主題模板；gist 引用沒對上只標記未驗證。
# ══════════════════════════════════════════════════════════════════
_GATE_REPORT = {'on': False}   # main 依 GATE_REWRITE 開啟；測試可直接切換
_DAB_PRIVATE_KEYS = ('_viol', '_vi_new', '_fc_r', '_orig', '_gist_ver', '_af_topic_fallback', '_rw')

def _reporting():
    """閘門判定模式：True＝只記違規不就地刪改（GATE_REWRITE）。"""
    return bool(_GATE_REPORT.get('on'))

def _viol(item, gate, field, text, reason, sev='medium', hint=None):
    """在卡片上記一筆違規（同閘門、欄位、句子、理由重複時不重記）；紀錄失敗只印警告。"""
    try:
        lst = item.setdefault('_viol', [])
        rec = {'gate': gate, 'field': field, 'text': (text or '')[:200],
               'reason': (reason or '')[:200], 'severity': sev}
        for v in lst:
            if all(v.get(k) == rec[k] for k in ('gate', 'field', 'text', 'reason')):
                return
        if hint:
            rec['hint'] = hint
        lst.append(rec)
    except Exception as e:
        print(f"  ⚠ 違規紀錄失敗（{gate}，不影響資料生成）：{e}")

def _viols(item):
    v = item.get('_viol') if isinstance(item, dict) else None
    return v if isinstance(v, list) else []

def _compact_gist(item):
    """寫檔用：gist 只留主旨、方向、程度與各引用是否驗證（不存長引用與檢查明細）。"""
    g = item.get('gist')
    if not isinstance(g, dict):
        return
    ver = item.get('_gist_ver') if isinstance(item.get('_gist_ver'), dict) else {}
    item['gist'] = {'main': str(g.get('main') or '')[:120], 'dir': g.get('dir'), 'deg': g.get('deg'),
                    'verified': {k: bool(ver.get(k)) for k in ('main_q', 'deg_q', 'cause_q')}}

def _strip_private_safe(data):
    """寫檔／寄信前的私有欄位清理（呼叫端失敗即中止）：先走 _strip_private；失敗則保守地逐卡刪掉所有底線開頭欄位
    （gist 整個拿掉）；仍失敗或仍殘留就丟 RuntimeError，讓 workflow 失敗、不寫 history 不寄信。"""
    try:
        _strip_private(data)
    except Exception as e:
        print(f"  ⚠ 私有欄位清理失敗：{e}；改用保守清理")
        try:
            for sec in ('hw', 'corp', 'app'):
                for it in (data or {}).get(sec, []) or []:
                    if isinstance(it, dict):
                        for k in [k for k in list(it.keys()) if str(k).startswith('_') or k == 'gist']:
                            del it[k]
        except Exception as e2:
            raise RuntimeError(f"保守清理也失敗：{e2}")
    left = [k for sec in ('hw', 'corp', 'app') for it in (data or {}).get(sec, []) or [] if isinstance(it, dict)
            for k in it if str(k).startswith('_')]
    if left:
        raise RuntimeError(f"私有欄位仍殘留：{sorted(set(map(str, left)))[:5]}")
    return data

def _strip_private(data):
    """寫檔／寄信前：移除卡片私有欄位、gist 精簡化。回傳 data（原地修改）。"""
    for sec in ('hw', 'corp', 'app'):
        for it in (data or {}).get(sec, []) or []:
            if isinstance(it, dict):
                _compact_gist(it)
                for k in _DAB_PRIVATE_KEYS:
                    it.pop(k, None)
    return data

def _fc_fields(item, r):
    """LLM 查核 fix 涉及哪些欄位：回傳值與原卡不同的欄位；都相同時看理由點名的欄位；仍判不出算 body。"""
    out = []
    for f in ('title', 'body', 'impact', 'insight', 'chain'):
        v = r.get(f)
        if f == 'chain':
            if isinstance(v, list) and v and v != item.get('chain'):
                out.append(f)
        elif isinstance(v, str) and v.strip() and v.strip() != (item.get(f) or '').strip():
            out.append(f)
    if out:
        return out
    low = str(r.get('reason') or '').lower()
    for f, keys in (('impact', ('impact', '影響')), ('insight', ('insight', '洞察', '注意方向')),
                    ('chain', ('chain', '連鎖', '節點'))):
        if any(k in low for k in keys):
            out.append(f)
    return out or ['body']

def _entity_report(item, mat, stats):
    """entity_gate 判定模式：原文沒有的實體、範圍擴大的句子、chain 節點只記違規（desc_only 卡只查 body）。"""
    ctx = _eg_source_ctx(mat['text'])
    title = item.get('title') or ''
    desc = bool(item.get('desc_only'))
    if not desc and isinstance(item.get('chain'), list):
        for node in item['chain']:
            label = node.get('label', '') if isinstance(node, dict) else str(node)
            bad = entities_unsupported(label, ctx)
            if bad:
                stats['reported'] = stats.get('reported', 0) + 1
                _viol(item, 'entity_gate', 'chain', label, '原文無：' + '、'.join(bad))
    for field in (('body',) if desc else ('body', 'impact', 'insight')):
        text = item.get(field)
        if not isinstance(text, str) or not text.strip():
            continue
        for p in _fa_split_sentences(text):
            if not p.strip():
                continue
            bad = entities_unsupported(p, ctx)
            scope = [] if (bad or not ENTITY_SCOPE_GATE) else scope_expanded(p, ctx, title)
            if bad or scope:
                stats['reported'] = stats.get('reported', 0) + 1
                reason = ('原文無：' + '、'.join(bad)) if bad else ('範圍擴大：' + '；'.join(scope))
                _viol(item, 'entity_gate', field, p.strip(), reason)

# ── D：gist 程式檢查 ──
_GIST_DIR_ALIAS = {
    'up': 'up', '↑': 'up', '增': 'up', '上升': 'up', 'increase': 'up', 'positive': 'up',
    'down': 'down', '↓': 'down', '減': 'down', '下降': 'down', 'decrease': 'down', 'negative': 'down',
    'mixed': 'mixed', '波動': 'mixed', '↕': 'mixed', 'volatile': 'mixed', 'both': 'mixed',
    'neutral': 'neutral', '中性': 'neutral', 'none': 'neutral', 'flat': 'neutral',
}
_GIST_DEG_ALIAS = {
    '全面': '全面', 'full': '全面', 'all': '全面', 'entire': '全面', 'total': '全面',
    '部分': '部分', 'partial': '部分', 'part': '部分', 'specific': '部分',
    '有限': '有限', 'limited': '有限', 'minor': '有限',
    '不確定': '不確定', 'uncertain': '不確定', 'unknown': '不確定', '尚未定案': '不確定', '未定': '不確定',
}
# 標題強詞：程度引用句驗證通過、且程度為「有限／部分」時不准用
GIST_STRONG_TITLE_WORDS = ('衝擊', '重挫', '暴跌', '崩跌', '停擺', '全面', '癱瘓', '斷供', '重創', '腰斬',
                           '崩盤', '急凍', '封殺', '徹底', '全數', '大舉', '暴增', '狂飆', '飆升', '激增', '驟降', '銳減')
_GIST_HEDGE = re.compile(r'可能|若|或將|恐|預期|預估|推測|或許|有望|可望|預計|料將|估計|如果|一旦|或會|假如|倘若')
_GIST_WHO_STOP = frozenset(('需求', '市場', '產業', '供應', '公司', '廠商', '業者', '企業', '客戶', '供應鏈', '相關'))
_GIST_TYPES_OK = {'up': ('up',), 'down': ('down',), 'mixed': ('warn', 'neutral'), 'neutral': ('neutral', 'warn')}
# 12-08 方向依據：gist.dir 是 LLM 的判斷，不能直接當裁判。只有「驗證通過的 main_q／cause_q 原文引用」裡
# 有與 dir 相符、且沒有相反的數量變化詞時，方向不一致才算違規；否則只記 notes。
# 只收「數量／活動增減」詞，不收情緒詞（fear、worry、concern 不代表誰的量往哪走）。
_GIST_CUE = {
    'up': re.compile(
        r'\b(?:rise[sn]?|rising|rose|increas\w*|surg\w*|soar\w*|jump\w*|boost\w*|expand\w*|expansion|grow\w*|grew|'
        r'higher|more|add(?:s|ed|ing|itional)?|rais(?:e|es|ed|ing)|climb\w*|accelerat\w*|gain(?:s|ed)?|record\s+high)\b'
        r'|增加|成長|增長|上升|上揚|擴大|擴產|擴建|提高|提升|攀升|激增|飆升|大增|走高|加碼|創新高', re.I),
    'down': re.compile(
        r'\b(?:fall(?:s|ing)?|fell|drop\w*|declin\w*|decreas\w*|cut(?:s|ting)?|reduc\w*|slump\w*|plung\w*|weak\w*|'
        r'lower|less|fewer|shr[iau]nk\w*|slow\w*|delay\w*|cancel\w*|halt\w*|suspend\w*|ban(?:s|ned|ning)?|'
        r'restrict\w*|curb\w*|tighten\w*|loss(?:es)?|lose|losing|lost|layoffs?|downturn|tumbl\w*|sink\w*|sank)\b'
        r'|下滑|下降|減少|衰退|削減|縮減|下跌|暴跌|重挫|走低|放緩|趨緩|延後|延遲|取消|暫停|禁止|限制|管制|虧損|裁員|疲軟|萎縮', re.I),
    'mixed': re.compile(r'\b(?:fluctuat\w*|uneven|volatil\w*|mixed|diverg\w*)\b|波動|分化|好壞參半|有增有減', re.I),
    'neutral': re.compile(r'\b(?:unchanged|flat|steady|stable|maintain\w*)\b|持平|不變|維持', re.I),
}
# impact 句以因果連接詞切段：連接詞後面是「被影響的另一方」，箭頭只算在同段的對象上
# （例：「TSMC 產能受限導致 AI 伺服器製造商取得晶圓的難度↑」的 ↑ 不算在 TSMC 頭上）
_GIST_CAUSAL_SPLIT = re.compile(r'導致|使得|致使|以致|造成|帶動|推升|拖累|進而')

def gist_dir_supported(g, ver):
    """方向是否有可信依據：驗證通過的 main_q／cause_q 合起來，含與 dir 相符的增減詞且沒有相反詞
    （mixed：有波動詞，或增、減詞同時出現；neutral：有持平詞且沒有增減詞）。回傳 (bool, 說明)。"""
    d = _GIST_DIR_ALIAS.get(str((g or {}).get('dir') or '').strip().lower())
    qs = [str(g.get(k) or '') for k in ('main_q', 'cause_q') if (ver or {}).get(k)]
    if not d or not qs:
        return False, '方向無驗證過的原文引用'
    txt = ' '.join(qs)
    has = {k: bool(p.search(txt)) for k, p in _GIST_CUE.items()}
    ok = {'up': has['up'] and not has['down'], 'down': has['down'] and not has['up'],
          'mixed': has['mixed'] or (has['up'] and has['down']),
          'neutral': has['neutral'] and not has['up'] and not has['down']}[d]
    return ok, ('' if ok else f'引用句沒有支持方向（{d}）的增減詞')

# 12-08 交易進度：素材／內文只到談判、考慮階段時，標題不得寫成已收購（程式規則，不靠 LLM 自律）
_DEAL_PENDING = re.compile(
    r'\bin\s+(?:advanced\s+|early\s+|final\s+|exclusive\s+|preliminary\s+)?(?:talks|discussions|negotiations)\b|'
    r'\bnegotiat\w*|\bconsider(?:s|ing)\b|\bexplor(?:es|ing)\b|\bweigh(?:s|ing)\b|\bnears?\b[^.]{0,40}\bdeal\b|'
    r'\bpotential\s+(?:deal|acquisition|takeover)\b|\bmulls?\b|\bmulling\b|'
    r'談判|洽談|商談|磋商|協商|考慮|有意|研議|接近達成|據傳|傳出', re.I)
_DEAL_DONE = re.compile(
    r'\bcompleted?\b|\bcompletes\b|\bagreed\s+to\s+(?:acquire|buy|purchase|merge)\b|\bsigned\b|\bsigns\b|'
    r'\bclosed\s+(?:the|its)\s+(?:deal|acquisition|purchase)\b|\bhas\s+acquired\b|\bfinali[sz]ed\b|'
    r'\bacquires\b|\bbuys\b|\bannounced\s+(?:the\s+|its\s+|an?\s+)?acquisition\b|'
    r'完成收購|完成併購|已收購|已併購|宣布收購|宣布併購|簽署|簽約|達成協議|完成交易', re.I)
# 交易詞：未定案訊號須與交易詞同一句、且在前後 40 字內才算（避免 considering the impact 這類泛用詞誤觸發）
_DEAL_WORD = re.compile(
    r'\b(?:acqui\w*|buy\w*|bought|purchas\w*|deals?|takeover|merg\w*|stake|bid|offer|sale|sell\w*)\b|'
    r'收購|併購|買下|入股|合併|交易|出售|持股', re.I)
_DEAL_NEAR = 40
_DEAL_SENT_SPLIT = re.compile(r'(?<=[.!?])\s+|[。！？；;\n｜|]')
_DEAL_TITLE_ACT = re.compile(r'收購|併購|買下|入股|簽約|達成協議|合併(?!營收|財報|報表|營業|淨利|損益|毛利|業績)')
_DEAL_TITLE_NEG = re.compile(r'拒絕|放棄|終止|破裂|撤回|喊停|告吹|取消|叫停|否決')
_DEAL_TITLE_HEDGE = re.compile(
    r'洽談|談判|商談|磋商|協商|擬|有意|考慮|評估|研議|尋求|接近|可能|傳聞|據傳|傳出|消息稱|'
    r'(?:^|[\s，、：])傳|傳(?=將|擬|欲|有意|洽|談|計畫|以|斥|收購|併購|買下|入股)')
_DEAL_SHORT_SRC = 400   # 素材短於此（或卡片為 desc_only）時，未定案訊號才退回看 body

def _deal_pending_hit(text):
    """回傳第一個「與交易詞同句、且相距 40 字內」的未定案訊號（沒有回 None）。"""
    for sent in _DEAL_SENT_SPLIT.split(text or ''):
        words = [w.span() for w in _DEAL_WORD.finditer(sent)]
        if not words:
            continue
        for p in _DEAL_PENDING.finditer(sent):
            a, b = p.span()
            if any(ws < b + _DEAL_NEAR and we > a - _DEAL_NEAR for ws, we in words):
                return p.group(0).strip()
    return None

def deal_stage_check(item, src_text):
    """交易進度檢查（不改卡片）：素材有「未定案」訊號（須與交易詞同句相近）、素材沒有「已定案」訊號，
    標題卻用收購／併購等完成或決定語氣、且沒有洽談／擬／傳等對應語氣 → [(field, text, reason)]。
    「計畫」不算對應語氣（暗示已決定）；標題含拒絕／放棄／終止等否定詞、或「合併營收」等財報用語不檢查。
    未定案訊號以素材為準（body 是 LLM 寫的）；只有素材很短（desc_only 或不足 400 字）時才退回看 body。"""
    title = item.get('title') or ''
    if not _DEAL_TITLE_ACT.search(title) or _DEAL_TITLE_HEDGE.search(title) or _DEAL_TITLE_NEG.search(title):
        return []
    src = src_text or ''
    if _DEAL_DONE.search(src):
        return []
    pend = _deal_pending_hit(src)
    if not pend and (item.get('desc_only') or len(src.strip()) < _DEAL_SHORT_SRC):
        body = item.get('body') if isinstance(item.get('body'), str) else ''
        pend = _deal_pending_hit(body)
    if not pend:
        return []
    act = _DEAL_TITLE_ACT.search(title).group(0)
    return [('title', title, f"交易仍在談判／考慮階段（原文：{pend}），標題卻用「{act}」完成語氣；"
                             f"標題須反映談判階段，例如「洽談{act}」「傳擬{act}」，不可寫成已{act}或「計畫{act}」")]

def _gist_norm(t):
    """比對用正規化：去空白、標點、引號，轉小寫（\\W 涵蓋全形標點與各式引號）。"""
    return re.sub(r'[\W_]+', '', _html_unescape(t if isinstance(t, str) else '')).lower()

def gist_quote_in_source(q, src):
    """引用句是否出自素材：正規化後為素材子字串（至少 8 字元）；以「…」或「...」連接的多段各自在素材中也算。"""
    if not isinstance(q, str) or not q.strip():
        return False
    ns = _gist_norm(src)
    parts = [_gist_norm(p) for p in re.split(r'…+|\.{3,}', q)]
    parts = [p for p in parts if p]
    if not parts or sum(len(p) for p in parts) < 8:
        return False
    return all((len(p) >= 4 or len(parts) == 1) and p in ns for p in parts)

def _gist_who_tokens(who):
    """受影響對象拆成多個對象：只以頓號、逗號、斜線，以及前後有空白的「與／和／及」分開
    （不硬切「和」「及」字，避免切壞「和碩」這類名稱；「AI 玩具賣家」是一個對象）。"""
    who = who if isinstance(who, str) else '、'.join(str(x) for x in who) if isinstance(who, list) else ''
    toks = [t.strip() for t in re.split(r'[、,，/／;；]+|\s+(?:與|和|及)\s+', who) if t and len(t.strip()) >= 2]
    return [t for t in toks if t not in _GIST_WHO_STOP and t.upper() not in ('AI', 'GPU')]

def _gist_mentions(who_toks, text):
    """text 是否提到任一受影響對象（比對時忽略空白與大小寫）。"""
    t = re.sub(r'\s+', '', text or '').lower()
    return any(re.sub(r'\s+', '', w).lower() in t for w in who_toks)

def _gist_norm_fields(g):
    """回傳 (dir, deg)，不合法時為 None。"""
    d = _GIST_DIR_ALIAS.get(str(g.get('dir') or '').strip().lower())
    e = _GIST_DEG_ALIAS.get(str(g.get('deg') or '').strip().lower())
    return d, e

def gist_check(item, src_text):
    """D 程式檢查（不改卡片）：回傳 (violations, notes, verified)。
    violations＝[(field, text, reason)]，只含「標題強度」與「impact／chain 方向」兩類（會觸發整卡重寫）；
    notes＝只記錄不算違規的問題（gist 缺漏、欄位不合法、引用未驗證、因果無引用時 impact 斷言語氣）；
    verified＝{main_q, deg_q, cause_q: bool}。desc_only 卡只查標題強度（分析欄由 B／補寫產生）。"""
    out, notes = [], []
    g = item.get('gist')
    title = item.get('title') or ''
    if not isinstance(g, dict) or not str(g.get('main') or '').strip():
        return [], ['gist 缺漏'], {'main_q': False, 'deg_q': False, 'cause_q': False}
    ver = {k: gist_quote_in_source(g.get(k), src_text) for k in ('main_q', 'deg_q', 'cause_q')}
    for k, label in (('main_q', '主旨'), ('deg_q', '程度'), ('cause_q', '因果')):
        if str(g.get(k) or '').strip() and not ver[k]:
            notes.append(f'{label}引用句未在素材找到（未驗證）')
    d, e = _gist_norm_fields(g)
    if d is None or e is None:
        notes.append(f"gist 方向或程度欄不是規定值（dir={g.get('dir')}，deg={g.get('deg')}）")
    # ② 標題用詞強度：只有程度引用句驗證通過、且程度為有限／部分時才算違規
    if ver['deg_q'] and e in ('有限', '部分'):
        hit = [w for w in GIST_STRONG_TITLE_WORDS if w in title]
        if hit:
            out.append(('title', title, f"標題用詞「{'、'.join(hit)}」強於程度欄（{e}）"))
    if item.get('desc_only'):
        return out, notes, ver
    # ③ impact／chain 方向須與方向欄一致（只看提到受影響對象的句段／節點）
    #    12-08：方向要有可信依據（驗證過的引用含相符增減詞）才列違規，否則同樣的不一致只寫進 notes
    who = _gist_who_tokens(g.get('who'))
    impact = item.get('impact') if isinstance(item.get('impact'), str) else ''
    dir_ok, dir_why = gist_dir_supported(g, ver) if d else (False, '')
    dir_out = []
    if d and who and impact:
        for sent in re.split(r'[。！？；;\n]|(?=\(\d\))|(?=\d\))', impact):
            if not sent.strip():
                continue
            # 只算與受影響對象同一段（未被因果連接詞隔開）的箭頭
            segs = [s for s in _GIST_CAUSAL_SPLIT.split(sent) if _gist_mentions(who, s)]
            if not segs:
                continue
            up, dn = any('↑' in s for s in segs), any('↓' in s for s in segs)
            bad = ((d == 'up' and dn and not up) or (d == 'down' and up and not dn)
                   or (d == 'mixed' and (up or dn) and '↕' not in sent) or (d == 'neutral' and (up or dn)))
            if bad:
                dir_out.append(('impact', sent.strip(), f"impact 箭頭與方向欄（{d}）不一致"))
    if d and who and isinstance(item.get('chain'), list):
        for node in item['chain']:
            if not isinstance(node, dict):
                continue
            label = str(node.get('label') or '')
            if not _gist_mentions(who, label):
                continue
            arrow_bad = d in ('mixed', 'neutral') and ('↑' in label or '↓' in label)
            if node.get('type') not in _GIST_TYPES_OK[d] or arrow_bad:
                dir_out.append(('chain', label, f"chain 節點方向（{node.get('type')}）與方向欄（{d}）不一致"))
    if dir_out:
        if dir_ok:
            out.extend(dir_out)
        else:
            notes.append(f"{dir_out[0][0]} 方向與 gist（{d}）不一致，但{dir_why}，只記錄不重寫（共 {len(dir_out)} 處）")
    # ④ 因果欄沒有驗證過的原文引用 → impact 斷言語氣只記錄
    if impact.strip() and not ver['cause_q']:
        n = sum(1 for s in re.split(r'(?<=[。！？；])', impact) if s.strip() and not _GIST_HEDGE.search(s))
        if n:
            notes.append(f'因果無原文引用，impact 有 {n} 句為斷言語氣（只記錄）')
    return out, notes, ver

def trunc_stub_check(item, src_text):
    """12-08 TRUNC_TAIL_TRIM：卡片任何欄位（title／body／impact／insight／chain）出現該來源素材被切斷的半個字
    （例：RSS 描述截在「Google Clo」）→ 回傳違規 [(field, text, reason)]。只判定、不改內容。
    殘詞本身是素材裡的完整字詞（例：素材另有獨立的 Clo）時不算。"""
    if not TRUNC_TAIL_TRIM or not _TRUNC_STUBS:
        return []
    urls = {item.get('source') if isinstance(item.get('source'), str) else '',
            _ORIG_SOURCES.get(id(item)) or ''}
    stubs = {_TRUNC_STUBS.get(_norm_url(u)) for u in urls if u}
    stubs.discard(None)
    out = []
    for stub in stubs:
        pat = re.compile(r'(?<![A-Za-z0-9])' + re.escape(stub) + r'(?![A-Za-z0-9])')
        if pat.search(src_text or ''):
            continue
        for f in ('title', 'body', 'impact', 'insight', 'chain'):
            v = item.get(f)
            txt = ' '.join(str((n or {}).get('label') or '') for n in v if isinstance(n, dict)) \
                if isinstance(v, list) else (v if isinstance(v, str) else '')
            m = pat.search(txt)
            if m:
                a = max(0, m.start() - 30)
                out.append((f, txt[a:m.end() + 10], f'含素材截斷殘詞「{stub}」（原文在此被截斷，不是完整字詞）'))
    return out

def gist_violations(item, src_text):
    """相容舊介面：只回傳會觸發重寫的違規 [(field, text, reason)]。"""
    return gist_check(item, src_text)[0]

def _dab_needs_analysis(item):
    """全文 core／opp 卡的 impact／insight 是硬需求；desc_only 由 B 產生、headline_only 不做卡。"""
    return (item.get('rating') in ('core', 'opp') and not item.get('desc_only') and not item.get('headline_only'))

def gist_gate(data, news_by_cat):
    """D＋A 的彙整關（判定，不改內容）：gist 標題強度與方向檢查 → 記違規；引用未驗證等只記錄；全文卡缺分析 → 記違規。
    GATE_REWRITE 關閉而 GIST_FIRST 開啟時，gist 違規只把 core 降 opp（不改內容）。"""
    idx = _fa_index_materials(news_by_cat)
    stats = RUN_STATS.setdefault('gist_gate', {'runs': 0, 'checked': 0, 'cards_with_issues': 0, 'no_gist': 0,
                                              'unverified': {'main_q': 0, 'deg_q': 0, 'cause_q': 0},
                                              'notes': 0, 'downgraded': 0, 'items': []})
    stats['runs'] += 1
    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            if not isinstance(item, dict) or _is_placeholder(item) or item.get('headline_only') \
                    or item.get('rating') not in ('core', 'opp'):
                continue
            try:
                mat = _material_for(item, idx)
                issues, notes = [], []
                if GIST_FIRST:
                    stats['checked'] += 1
                    issues, notes, ver = gist_check(item, mat['text'] if mat else '')
                    item['_gist_ver'] = ver
                    if not isinstance(item.get('gist'), dict):
                        stats['no_gist'] += 1
                    else:
                        for k, ok in ver.items():
                            if str(item['gist'].get(k) or '').strip() and not ok:
                                stats['unverified'][k] += 1
                    stats['notes'] += len(notes)
                # 12-08 交易進度（不依賴 gist；flag 全關時 gist_gate 不會執行，行為等同 main）
                deal = deal_stage_check(item, mat['text'] if mat else '')
                if deal:
                    stats['deal_stage'] = stats.get('deal_stage', 0) + 1
                    issues = list(issues) + deal
                # 12-08 截斷殘詞（TRUNC_TAIL_TRIM 關或沒有殘詞時回 []）
                stub_issues = trunc_stub_check(item, mat['text'] if mat else '')
                if stub_issues:
                    stats['trunc_stub'] = stats.get('trunc_stub', 0) + 1
                    try:
                        _tt_stats()['trunc_stub_viol'] += 1
                    except Exception:
                        pass
                if not _reporting() and stub_issues:
                    issues = list(issues) + stub_issues   # 非報告模式：殘詞同 gist 違規，走 core→opp 降級
                if _reporting():
                    for f, t, r in issues:
                        _viol(item, 'gist_gate', f, t, r)
                    for f, t, r in stub_issues:
                        _viol(item, 'trunc_stub', f, t, r)
                    if _dab_needs_analysis(item):
                        for f in ('impact', 'insight'):
                            if not (item.get(f) if isinstance(item.get(f), str) else '').strip():
                                _viol(item, 'missing_analysis', f, '', f'{f} 空白（core／opp 卡硬需求）')
                elif issues and item.get('rating') == 'core':
                    item['rating'] = 'opp'
                    stats['downgraded'] += 1
                    _gate_reason_set('gist_gate', item.get('title'), 'gist 檢查不合格：' + issues[0][2])
                if issues or notes:
                    stats['cards_with_issues'] += 1 if issues else 0
                    if len(stats['items']) < 30:
                        stats['items'].append({'sec': sec, 'title': (item.get('title') or '')[:60],
                                               'issues': [f"{f}：{r}" for f, _, r in issues][:6], 'notes': notes[:4]})
            except Exception as e:
                print(f"  ⚠ gist 檢查單張失敗（略過該張）：{e}")
    print(f"  → gist 檢查：{stats['checked']} 張，觸發重寫的問題 {stats['cards_with_issues']} 張，"
          f"缺 gist {stats['no_gist']} 張，引用未驗證 {stats['unverified']}，交易進度標題 {stats.get('deal_stage', 0)} 張")
    return stats

# ── B：依素材等級決定格式 ──
# 主題對照表：程式產生的關注理由（不讓 LLM 推論）；文字標明是關注理由、不是原文內容。只寫通用機制，
# 不寫數字、日期；唯一帶入的專名是卡片 title 已有的主體名稱（不新增事實）。
# 二審：英文縮寫加字界（中英混排時 \b 失效，改用 [A-Za-z0-9] 前後界），拿掉「上市／投資／政策」等過寬詞。
TOPIC_PREFIX = '（依主題提示，非原文內容）'

def _tw(*words):
    """英文詞（含縮寫）的字界比對：前後不可接英數字（中文字不算），大小寫不分。"""
    return r'(?<![A-Za-z0-9])(?:' + '|'.join(words) + r')(?![A-Za-z])'

TOPIC_RULES = [
    ('policy', re.compile(r'出口管制|管制措施|禁令|制裁|關稅|法案|立法|國會|聽證|商務部|監管機關|'
                          + _tw('export controls?', 'tariffs?', 'sanctions?'), re.I),
     '出口管制與政策變動會改變晶片能賣給誰、賣多少，常牽動晶片設計、代工與記憶體供應商的出貨對象與營收結構。',
     '留意正式規則文本、適用範圍與生效日期，以及受影響廠商的後續說明。'),
    ('memory', re.compile(r'記憶體|快閃|' + _tw(r'HBM\d*E?', 'DRAM', 'NAND', 'SSDs?'), re.I),
     '記憶體供需變化會影響報價與產能分配，進而牽動伺服器與 AI 加速器的出貨節奏。',
     '留意後續報價、產能分配與主要客戶拉貨動向。'),
    ('foundry', re.compile(r'晶圓|代工|封裝|製程|載板|基板|' + _tw('CoWoS', 'wafers?', 'foundry', 'foundries'), re.I),
     '代工與先進封裝產能是 AI 晶片出貨的瓶頸之一，產能或投資變化會影響上下游的交期與成本。',
     '留意產能擴充進度、良率與主要客戶的投片動向。'),
    ('datacenter', re.compile(r'資料中心|資本支出|電力|液冷|機架|伺服器|算力|'
                              + _tw(r'data ?cent(?:er|re)s?', 'capex', r'\d+(?:\.\d+)?\s?[GM]W'), re.I),
     '資料中心與算力投資的規模與時程，會帶動伺服器、電力與散熱設備等供應鏈的需求。',
     '留意實際動工、用電取得與設備採購的進度。'),
    ('finance', re.compile(r'融資|貸款|募資|收購|併購|估值|入股|首次公開發行|'
                           + _tw('IPO', 'financing', r'acquisitions?', r'acquires?', 'funding'), re.I),
     '資金與併購動向反映市場對該領域的押注方向，也可能改變業者的擴產與採購能力。',
     '留意資金實際用途、交易進度與後續擴產或採購計畫。'),
    ('chip', re.compile(r'晶片|加速器|處理器|' + _tw('GPUs?', 'ASICs?', 'TPUs?', 'CPUs?', 'NPUs?'), re.I),
     'AI 晶片的供應、規格與客戶變化，會影響上游代工封裝與下游雲端服務的布局。',
     '留意出貨時程、主要客戶與替代方案的動向。'),
    ('people', re.compile(r'任命|執行長|辭職|離職|主管|高層|接任|' + _tw('CEO', 'CFO', 'CTO')),
     '關鍵人事異動可能改變公司策略重點與合作方向。',
     '留意新任主管的首波策略與組織調整。'),
    ('app', re.compile(r'模型|代理|應用|平台|軟體|醫療|零售|金融|機器人|自動駕駛|' + _tw('agents?', 'agentic'), re.I),
     'AI 應用落地的速度與範圍，會回頭影響推論算力與雲端服務的需求。',
     '留意實際導入規模、付費客戶與使用量的後續數據。'),
]
TOPIC_DEFAULT = ('general', None, '此事件可能影響相關業者的產品規劃與供需，影響範圍須待更完整的報導確認。',
                 '留意後續完整報導與當事公司的正式說明。')
_TOPIC_SUBJ_LATIN = re.compile(r'(?<![A-Za-z0-9])[A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,2}')

def topic_of(item):
    text = ' '.join(str(item.get(k) or '') for k in ('title', 'body', 'layer'))
    for rule in TOPIC_RULES:
        if rule[1].search(text):
            return rule
    return TOPIC_DEFAULT

def topic_subject(title):
    """模板帶入的主體名稱：只取 title 已有的英文公司／產品名（去掉通用縮寫）或中文公司名；找不到回空字串。"""
    title = title or ''
    for m in _TOPIC_SUBJ_LATIN.finditer(title):
        words = [w for w in m.group(0).split() if not _eg_is_generic(w) and w.upper() not in ('AI', 'US', 'U.S.')]
        if words:
            return ' '.join(words)
    for zh in _AF_ZH_NAMES:
        if zh in title and zh not in ('中國', '美國', '台灣', '日本', '韓國', '歐洲', '印度', '越南', '墨西哥',
                                      '馬來西亞', '德州', '中東'):
            return zh
    return ''

def apply_topic_analysis(item):
    """impact／insight 改為程式依主題產生的關注理由（標明非原文內容，帶入 title 已有的主體名）；chain 清空；core 降 opp。"""
    key, _, imp, ins = topic_of(item)
    subj = topic_subject(item.get('title'))
    sp = ((' ' + subj + ' ') if subj[:1].isascii() else subj) if subj else ''
    item['impact'] = TOPIC_PREFIX + ((subj + '：') if subj else '') + imp
    item['insight'] = TOPIC_PREFIX + (ins.replace('留意', '留意' + sp, 1) if subj else ins)
    item['chain'] = []
    item['analysis_basis'] = 'topic'
    item['analysis_topic'] = key
    if item.get('rating') == 'core':
        item['rating'] = 'opp'

def _other_headline_entry(sec, item, mat):
    """標題清單一則：中文標題的數字／實體在原文找不到、或找不到素材時，一律改用原文標題；
    原文標題也拿不到就不列（不顯示未經核對的 LLM 標題）。"""
    src = (item.get('source') or '').strip()
    if not src.startswith('http'):
        return None
    title = (item.get('title') or '').strip()
    if mat is None:
        return None   # 找不到素材＝拿不到原文標題，也無法核對中文標題
    orig = (mat.get('title') or '').strip()
    try:
        ctx = _eg_source_ctx(mat['text'])
        if not title or numbers_unsupported(title, mat['text']) or entities_unsupported(title, ctx) \
                or _not_chinese(title):
            title = orig
    except Exception:
        title = orig
    if not title:
        return None
    return {'sec': sec, 'title': title[:160], 'source': src, 'source_label': item.get('source_label') or ''}

def _add_other_headline(data, entry):
    if not entry:
        return False
    lst = data.setdefault('other_headlines', [])
    if any(_norm_url(x.get('source', '')) == _norm_url(entry['source']) for x in lst):
        return False
    lst.append(entry)
    return True

def move_headline_only_to_list(data, news_by_cat):
    """B：headline_only 卡不做卡，移到 data['other_headlines']（標題＋來源連結）；分區空了補佔位卡。"""
    idx = _fa_index_materials(news_by_cat)
    stats = RUN_STATS.setdefault('tier_format', {})
    stats['headline_moved'] = stats['headline_dropped'] = 0
    for sec in ('hw', 'corp', 'app'):
        keep = []
        for item in data.get(sec, []) or []:
            if isinstance(item, dict) and not _is_placeholder(item) and item.get('headline_only'):
                if _add_other_headline(data, _other_headline_entry(sec, item, _material_for(item, idx))):
                    stats['headline_moved'] += 1
                else:
                    stats['headline_dropped'] += 1
                _gate_reason_set('tier_format', item.get('title'), '只有標題素材，改放其他標題清單')
                continue
            keep.append(item)
        if len(keep) != len(data.get(sec, []) or []):
            data[sec] = keep or [make_placeholder_item(sec)]
    print(f"  → 只有標題的卡 {stats['headline_moved']} 則改放「其他標題」清單")
    return stats

def apply_desc_only_format(data, news_by_cat=None):
    """B：desc_only 卡固定格式——body 沿用最多 DESC_ONLY_MAX_SENTENCES 句（每句已過閘門）、
    impact／insight 交補寫分析（只用 title＋body 事實），補寫也不合格才用主題模板；chain 清空、最高 opp；
    body 只重講標題的卡移到 other_headlines。"""
    idx = _fa_index_materials(news_by_cat or {})
    stats = RUN_STATS.setdefault('tier_format', {})
    stats['desc_formatted'] = stats['desc_to_list'] = 0
    for sec in ('hw', 'corp', 'app'):
        keep = []
        for item in data.get(sec, []) or []:
            if not (isinstance(item, dict) and not _is_placeholder(item) and item.get('desc_only')
                    and not item.get('headline_only')):
                keep.append(item)
                continue
            limit_desc_body(item)
            if not (item.get('body') or '').strip() or body_echoes_title(item):
                if _add_other_headline(data, _other_headline_entry(sec, item, _material_for(item, idx))):
                    stats['desc_to_list'] += 1
                _gate_reason_set('tier_format', item.get('title'), '只有描述素材且內文只重講標題，改放其他標題清單')
                continue
            item['impact'] = ''
            item['insight'] = ''
            if 'chain' in item:
                item['chain'] = []
            if item.get('rating') == 'core':
                item['rating'] = 'opp'
            item['_af_topic_fallback'] = True
            if not ANALYSIS_FILL:
                apply_topic_analysis(item)
            stats['desc_formatted'] += 1
            keep.append(item)
        if len(keep) != len(data.get(sec, []) or []):
            data[sec] = keep or [make_placeholder_item(sec)]
    print(f"  → desc_only 固定格式 {stats['desc_formatted']} 張、改放標題清單 {stats['desc_to_list']} 張")
    return stats

# ── A：整卡重寫 ──
REWRITE_TOKEN_BUDGET = 6800        # 單次請求 prompt＋max_tokens 估算上限（免費檔 TPM 8K）
REWRITE_MATERIAL_CHARS = 1800      # 每卡素材上限：優先取違規句與 gist 引用句附近的句子，再依原順序補滿
REWRITE_MAX_CARDS = 12             # 每次執行最多重寫幾張（超過的走舊就地模式）
REWRITE_MAX_PER_BATCH = 3
REWRITE_BASE_MAX_TOKENS = 1200     # reasoning low 的推理餘裕
REWRITE_PER_CARD_TOKENS = 900      # 每卡輸出（gist＋title／body／impact／insight／chain）
REWRITE_REASONING = 'low'
_ANALYSIS_FIELDS = ('impact', 'insight', 'chain')

def _dab_effective_viols(item):
    """進判定的違規：desc_only 卡的分析欄違規忽略（分析欄最後由補寫／主題模板產生）；
    headline_only 卡：B 開時移入標題清單不處理，B 關時只看 title（body 最後由 scrub 換成標題直譯句）。"""
    vs = _viols(item)
    if item.get('headline_only'):
        return [] if MATERIAL_TIER_FORMAT else [v for v in vs if v['field'] == 'title']
    if item.get('desc_only'):
        return [v for v in vs if v['field'] not in _ANALYSIS_FIELDS]
    return list(vs)

def _is_rewrite_trigger(v):
    """只有 title／body 違規、或 gist 方向／程度檢查違規（標題強度、箭頭方向）才觸發整卡重寫。
    12-08：截斷殘詞（trunc_stub）不論在哪一欄都整卡重寫（重寫拿到的是已切掉殘缺尾段的素材）。"""
    return v['field'] in ('title', 'body') or v['gate'] in ('gist_gate', 'trunc_stub')

def _rewrite_header():
    return (
        "你是 AI 供應鏈新聞編輯。下列每張卡片被程式閘門標出違規。請依該卡自己的「原文素材」把整張卡重寫一次，"
        "修正所有違規；不是刪掉違規片段，而是重寫成完整、讀得通的卡片。\n"
        "步驟：先填 gist（main 一句話主旨：誰做了什麼；main_q／deg_q／cause_q 逐字抄自原文素材，各 25 字詞內，"
        "不改寫不翻譯；原文沒寫原因時 cause_q 為空字串；dir 為 up|down|mixed|neutral，mixed＝波動；"
        "deg 為 全面|部分|有限|不確定，原文說全部才寫全面），再依 gist 寫 title／body／impact／insight／chain。\n"
        "硬性規則：\n"
        "1. 每個事實（公司、人名職稱、數字、日期、地點、範圍、語氣）都必須出自該卡原文素材；原文沒有就不寫。\n"
        "2. body：繁體中文 1–3 句，第一句交代誰做了什麼；後句說明原文寫到的範圍、條件或原因；句子之間要有因果或補充關係。\n"
        "3. 標題用詞強度不得超過 deg（deg 為有限或部分時，不得用衝擊、重挫、暴跌、停擺、全面、癱瘓、斷供、重創）。\n"
        "3b. 標題的交易階段不得超過原文：原文只到談判、洽談、考慮階段（in talks、negotiating、considering）時，"
        "標題須寫成「洽談收購」「傳擬收購」等，不可寫成已收購，也不可用「計畫收購」。\n"
        "4. impact：繁體中文 2–3 句供應鏈影響，提到受影響對象時箭頭必須與 dir 一致（mixed 寫「波動」不用 ↑↓）；"
        "cause_q 為空時用推論語氣（可能、若…則）；不提股價。insight：1 句注意方向。\n"
        "5. chain：2–4 個節點，label 含具體公司或產品＋方向，type 為 up|down|warn|neutral；寫不出就給 []。\n"
        "6. 卡片類型為「只有 RSS 描述」者：body 最多 2 句、只寫描述中的事實，impact、insight 回空字串，chain 回 []。\n"
        "7. 人名保留原文英文，只有這些可寫中文：" + '、'.join(f"{en}→{zh}" for en, zh in PERSON_NAME_ZH.items()) + "。\n"
        "8. 全程繁體中文（台灣用語），公司名用原文品牌名。\n"
        '只輸出一個 JSON：{"items":[{"id":1,"gist":{...},"title":"…","body":"…","impact":"…","insight":"…",'
        '"chain":[{"label":"…","type":"up"}]}]}；每張卡都要回，id 照抄。\n\n'
    )

def _rewrite_material(mat, item, viols, limit=None):
    """重寫用素材：全文在預算內就整篇送；超過時優先取標題、gist 引用句與違規句相關的句子（含前後各一句），
    其餘依原順序補到預算為止，最後照原文順序排列（避免只送前段而丟掉後段事實）。"""
    limit = limit or REWRITE_MATERIAL_CHARS
    text = (mat or {}).get('text') or ''
    if len(text) <= limit:
        return text
    sents = [s for s in _fa_split_sentences(text) if s.strip()]
    if not sents:
        return text[:limit]
    g = item.get('gist') if isinstance(item.get('gist'), dict) else {}
    quotes = [p for k in ('main_q', 'deg_q', 'cause_q') for p in (_gist_norm(x) for x in re.split(r'…+|\.{3,}', str(g.get(k) or '')))
              if len(p) >= 8]
    toks = set()
    for v in viols:
        t = (v.get('text') or '') + ' ' + (v.get('reason') or '')
        toks |= {x.lower() for x in re.findall(r'[A-Za-z][A-Za-z0-9\-]{2,}', t)}
        toks |= set(re.findall(r'\d+(?:\.\d+)?', t))
    toks -= {'the', 'and', 'for', 'with'}
    scores = []
    for s in sents:
        ns, low = _gist_norm(s), s.lower()
        sc = sum(3 for q in quotes if q in ns or (len(ns) >= 8 and ns in q))
        sc += sum(1 for t in toks if t in low)
        scores.append(sc)
    chosen = {0}
    for i, sc in enumerate(scores):
        if sc > 0:
            chosen |= {max(0, i - 1), i, min(len(sents) - 1, i + 1)}
    order = sorted(chosen, key=lambda i: (-scores[i], i)) + [i for i in range(len(sents)) if i not in chosen]
    picked, used = set(), 0
    for i in order:
        if used + len(sents[i]) > limit and picked:
            continue
        picked.add(i)
        used += len(sents[i])
    return ' '.join(sents[i].strip() for i in sorted(picked))[:limit + 200]

def _rewrite_entry(n, item, mat, viols):
    kind = '只有 RSS 描述' if item.get('desc_only') else '全文'
    card = {k: item.get(k) for k in ('title', 'body', 'impact', 'insight', 'chain')}
    lines = [f"[{n}] 卡片類型：{kind}", '原卡：' + json.dumps(card, ensure_ascii=False), '違規：']
    for v in viols[:10]:
        line = f"- {v['field']}｜{v['reason']}" + (f"｜句子：{v['text']}" if v.get('text') else '')
        if v.get('hint'):
            line += '｜查核員建議（僅供參考，仍須符合原文）：' + json.dumps(v['hint'], ensure_ascii=False)[:300]
        lines.append(line)
    lines.append('原文素材：' + _rewrite_material(mat, item, viols))
    return '\n'.join(lines) + '\n\n'

def _call_groq_rewrite(prompt, max_tokens):
    """整卡重寫呼叫：同模型與 413 fallback；finish_reason=length 或 JSON 壞一律丟例外（不取殘句）。"""
    from groq import APIStatusError as GroqAPIStatusError
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    response = None
    for model in models:
        try:
            _groq_wait_window()
            response = client.chat.completions.create(
                model=model, reasoning_effort=REWRITE_REASONING,
                messages=[{"role": "system", "content": "只輸出 JSON 物件，不加說明或 markdown。全程繁體中文（台灣用語）。"},
                          {"role": "user", "content": prompt}],
                temperature=0.2, max_tokens=max_tokens)
            _groq_mark(response)
            break
        except GroqAPIStatusError as e:
            _groq_mark(None)
            if e.status_code == 413 and model != models[-1]:
                print(f"  → {model} 超出 TPM，重寫改用備用模型…")
                continue
            raise
    ch = response.choices[0]
    raw = (ch.message.content or '').strip()
    if ch.finish_reason == 'length':
        raise ValueError(f"重寫回應被截斷（finish_reason=length，{len(raw)} 字元）")
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
    res = json.loads(raw)
    rows = res.get('items') if isinstance(res, dict) else res
    if not isinstance(rows, list):
        raise ValueError('重寫回應缺 items 陣列')
    return rows

def _rewrite_batches(entries, header_tok):
    """entries：[(sec, item, mat, viols, est_tokens)]；每批 ≤ REWRITE_MAX_PER_BATCH 張，
    且 header＋各卡＋max_tokens ≤ REWRITE_TOKEN_BUDGET。"""
    batches, cur, cur_tok = [], [], header_tok
    for e in entries:
        need = e[4] + REWRITE_PER_CARD_TOKENS
        if cur and (len(cur) >= REWRITE_MAX_PER_BATCH
                    or cur_tok + need + REWRITE_BASE_MAX_TOKENS > REWRITE_TOKEN_BUDGET):
            batches.append(cur)
            cur, cur_tok = [], header_tok
        cur.append(e)
        cur_tok += need
    if cur:
        batches.append(cur)
    return batches

def _apply_rewrite(item, r):
    """套用一張卡的重寫結果；欄位不合格丟例外（呼叫端視同重寫失敗）。"""
    t, b = r.get('title'), r.get('body')
    if not (isinstance(t, str) and t.strip() and isinstance(b, str) and b.strip()):
        raise ValueError('重寫缺 title 或 body')
    if _not_chinese(t) or _not_chinese(b):
        raise ValueError('重寫回傳非中文')
    for f in ('impact', 'insight'):
        if r.get(f) is not None and not isinstance(r.get(f), str):
            raise ValueError(f'{f} 格式錯誤')
    ch = r.get('chain')
    if ch is None:
        ch = []
    if not isinstance(ch, list) or not all(
            isinstance(n_, dict) and isinstance(n_.get('label'), str) and n_['label'].strip()
            and n_.get('type') in ('up', 'down', 'warn', 'neutral') for n_ in ch):
        raise ValueError('chain 格式錯誤')
    item['title'] = t.strip()
    item['body'] = b.strip()
    item['impact'] = (r.get('impact') or '').strip()
    item['insight'] = (r.get('insight') or '').strip()
    item['chain'] = ch if len(ch) >= 2 else []
    if GIST_FIRST:
        if isinstance(r.get('gist'), dict):
            item['gist'] = r['gist']
        else:
            item.pop('gist', None)

_ORIG_FIELDS = ('title', 'body', 'impact', 'insight', 'chain', 'gist', 'rating', '_vi_new', '_fc_r', '_gist_ver')

def _snapshot_orig(item):
    item['_orig'] = {k: copy.deepcopy(item.get(k)) for k in _ORIG_FIELDS if k in item}
    item['_orig']['_viol'] = copy.deepcopy(_viols(item))

def _restore_orig(item):
    o = item.get('_orig')
    if not isinstance(o, dict):
        return
    for k in _ORIG_FIELDS:
        if k in o:
            item[k] = copy.deepcopy(o[k])
        else:
            item.pop(k, None)
    item['_viol'] = copy.deepcopy(o.get('_viol') or [])

def _sec_of(data):
    return {id(it): sec for sec in ('hw', 'corp', 'app') for it in (data.get(sec) or []) if isinstance(it, dict)}

def _remove_cards(data, ids):
    for sec in ('hw', 'corp', 'app'):
        lst = data.get(sec, []) or []
        keep = [it for it in lst if id(it) not in ids]
        if len(keep) != len(lst):
            data[sec] = keep or [make_placeholder_item(sec)]

def _sub_data(data, items):
    secmap = _sec_of(data)
    return {s: [it for it in items if secmap.get(id(it)) == s] for s in ('hw', 'corp', 'app')}

def _sub_kept_ids(sub):
    return {id(x) for s in ('hw', 'corp', 'app') for x in sub.get(s, []) or [] if isinstance(x, dict)}

def legacy_inplace(data, items, news_by_cat, stats=None):
    """A 失敗退路（二審 A1）：對 items 改用舊的就地模式（等同 main 的行為），不再呼叫 Groq。
    先套用判定模式時已存下的 LLM 結果（validate_impact 修正版、LLM 查核 fix／drop），
    再依 main 的順序跑「全部」就地閘門，確保 LLM 帶回的句子也經過同一組清理（複審：LLM 是看未刪句原卡算的）。
    回傳被移除的卡數。"""
    items = [it for it in items if isinstance(it, dict) and not _is_placeholder(it)]
    if not items:
        return 0
    was = _GATE_REPORT.get('on')
    _GATE_REPORT['on'] = False
    saved = {k: copy.deepcopy(RUN_STATS.get(k)) for k in ('fact_audit', 'llm_fact_check')}
    sub = _sub_data(data, items)
    try:
        def _run(fn, *a):
            try:
                fn(sub, *a)
            except Exception as e:
                print(f"  ⚠ 舊就地模式 {getattr(fn, '__name__', fn)} 失敗（略過）：{e}")
        # ① 先套 LLM 結果（判定模式時存下的；main 裡這兩步也在就地閘門之間）
        for s in ('hw', 'corp', 'app'):
            for it in sub[s]:
                if isinstance(it.get('_vi_new'), str) and it.get('rating') in ('core', 'opp'):
                    it['impact'] = it['_vi_new']
        fc_stats = {'ok': 0, 'fixed': 0, 'dropped': 0, 'missing': 0, 'items': []}
        drops = set()
        for s in ('hw', 'corp', 'app'):
            for it in list(sub[s]):
                r = it.get('_fc_r')
                if isinstance(r, dict):
                    try:
                        for x in apply_fact_check_results([(1, it, '')], [dict(r, id=1)], fc_stats):
                            drops.add(id(x))
                    except Exception as e:
                        print(f"  ⚠ 舊就地模式套用查核結果失敗（略過該張）：{e}")
        for s in ('hw', 'corp', 'app'):
            sub[s] = [it for it in sub[s] if id(it) not in drops]
        # ② 再依 main 順序跑全部就地閘門（套用後的內容也要被清理）
        _run(numeric_gate, news_by_cat)
        for fn in (downgrade_low_quality, downgrade_hallucination_patterns, downgrade_hallucinated,
                   downgrade_forbidden_phrases):
            _run(fn)
        _run(fix_protagonist_as_competitor)
        if FACT_CHECK_MODE != 'off':
            _run(fact_audit, news_by_cat)
        _run(numeric_gate, news_by_cat)
        if ENTITY_GATE:
            _run(entity_gate, news_by_cat)
        if FUTURE_DATE_GATE:
            _run(future_date_gate, news_by_cat)
    finally:
        _GATE_REPORT['on'] = was
        for k, v in saved.items():
            if v is not None:
                RUN_STATS[k] = v
    kept = _sub_kept_ids(sub)
    gone = {id(it) for it in items if id(it) not in kept}
    for it in items:
        it['_viol'] = []
    _remove_cards(data, gone)
    if stats is not None:
        stats['legacy'] = stats.get('legacy', 0) + len(items)
        stats['legacy_removed'] = stats.get('legacy_removed', 0) + len(gone)
    return len(gone)

def _clear_analysis(item, viols):
    """只有分析欄違規：清空被點名的欄位，交補寫分析（只用 title＋body 事實）；補寫也不合格才用主題模板。"""
    fields = {v['field'] for v in viols if v['field'] in _ANALYSIS_FIELDS}
    for f in fields:
        item[f] = [] if f == 'chain' else ''
    item['_viol'] = [v for v in _viols(item) if v['field'] not in _ANALYSIS_FIELDS]
    if fields & {'impact', 'insight'} or not (item.get('impact') and item.get('insight')):
        item['_af_topic_fallback'] = True
        if not ANALYSIS_FILL:
            apply_topic_analysis(item)

def _dab_detect(sub, news_by_cat):
    """對 sub（只含部分卡片的 data 形狀）重跑同一組程式閘門（判定模式）。"""
    saved = {k: RUN_STATS.get(k) for k in ('fact_audit',)}
    for name, fn, args in (('numeric_gate', numeric_gate, (news_by_cat,)),
                           ('downgrade_forbidden_phrases', downgrade_forbidden_phrases, ()),
                           ('fix_protagonist_as_competitor', fix_protagonist_as_competitor, ()),
                           ('fact_audit', fact_audit, (news_by_cat,)),
                           ('entity_gate', entity_gate, (news_by_cat,)),
                           ('future_date_gate', future_date_gate, (news_by_cat,)),
                           ('gist_gate', gist_gate, (news_by_cat,))):
        if (name == 'fact_audit' and FACT_CHECK_MODE == 'off') or (name == 'entity_gate' and not ENTITY_GATE) \
                or (name == 'future_date_gate' and not FUTURE_DATE_GATE):
            continue
        try:
            fn(sub, *args)
        except Exception as e:
            print(f"  ⚠ 重寫後重跑 {name} 失敗（略過）：{e}")
    for k, v in saved.items():
        if v is not None:
            RUN_STATS[k] = v

def _post_rewrite_checks(data, rewritten, news_by_cat, recent_titles, recent_items, stats):
    """重寫後補齊再驗（二審 A4）：程式閘門、幻覺／低品質降評、validate_impact（判定）、重複偵測、LLM 查核。
    回傳 (被判重複要移除的 id 集合, 查核判 drop 的 id 集合)。"""
    sub = _sub_data(data, rewritten)
    _dab_detect(sub, news_by_cat)
    for fn in (downgrade_hallucination_patterns, downgrade_hallucinated, downgrade_low_quality):
        try:
            fn(sub)
        except Exception as e:
            print(f"  ⚠ 重寫後重跑 {fn.__name__} 失敗（略過）：{e}")
    try:
        if any(it.get('impact') for it in rewritten):
            validate_impact(sub)
    except Exception as e:
        print(f"  ⚠ 重寫後 validate_impact 失敗（略過）：{e}")
    before = _sub_kept_ids(sub)
    try:
        remove_repeated_stories(sub, recent_titles or [])
    except Exception as e:
        print(f"  ⚠ 重寫後跨日標題去重失敗（略過）：{e}")
    saved = RUN_STATS.get('dedup_audit')
    try:
        if recent_items:
            dedup_and_freshness_check(sub, recent_items)
            stats['dedup_audit'] = RUN_STATS.get('dedup_audit')
    except Exception as e:
        print(f"  ⚠ 重寫後語意去重失敗（略過）：{e}")
    finally:
        if saved is not None:
            RUN_STATS['dedup_audit'] = saved
    dup_ids = before - _sub_kept_ids(sub)
    try:
        downgrade_cross_item_duplicates(data)   # 同日跨卡重複（重寫可能寫成與別張卡雷同）
    except Exception as e:
        print(f"  ⚠ 重寫後跨卡重複偵測失敗（略過）：{e}")
    drop_ids = set()
    if LLM_FACT_CHECK and GATE_REWRITE_LLM_RECHECK:
        alive = [it for it in rewritten if id(it) not in dup_ids]
        fsub = {'hw': alive, 'corp': [], 'app': []}   # 合併成一組送查核，只依 token 預算分批
        saved = RUN_STATS.get('llm_fact_check')
        try:
            llm_fact_check(fsub, news_by_cat)
            stats['llm_recheck'] = {k: RUN_STATS['llm_fact_check'].get(k)
                                    for k in ('calls', 'checked', 'ok', 'reported', 'dropped', 'failed_calls')}
        except Exception as e:
            print(f"  ⚠ 重寫後 LLM 查核失敗（只依程式閘門判定）：{e}")
        finally:
            RUN_STATS['llm_fact_check'] = saved
        drop_ids = {id(it) for it in alive} - _sub_kept_ids(fsub)
    return dup_ids, drop_ids

def gate_rewrite(data, news_by_cat, recent_titles=None, recent_items=None):
    """A：title／body 或 gist 方向／程度違規的卡整卡重寫一次 → 補齊再驗 → 通過就上線；
    重寫沒成功或重寫後 title／body 仍違規 → 還原原卡走舊就地模式（最差＝main）；
    只有分析欄違規 → 清空該欄交補寫分析（補寫也不合格才用主題模板）。"""
    stats = RUN_STATS['gate_rewrite'] = {'cards_with_violations': 0, 'sent': 0, 'calls': 0, 'failed_calls': 0,
                                         'rewritten': 0, 'rewrite_rejected': 0, 'missing': 0, 'over_cap': 0,
                                         'no_material': 0, 'noise_legacy': 0, 'analysis_cleared': 0,
                                         'passed_after': 0, 'reverted_legacy': 0, 'dup_removed': 0,
                                         'legacy': 0, 'legacy_removed': 0, 'llm_recheck': None, 'items': []}
    idx = _fa_index_materials(news_by_cat)
    logs, targets, legacy = {}, [], []

    def _log(item, **kw):
        logs.setdefault(id(item), {'title': (item.get('title') or '')[:60]}).update(kw)

    for sec in ('hw', 'corp', 'app'):
        for item in data.get(sec, []) or []:
            if not isinstance(item, dict) or _is_placeholder(item):
                continue
            vs = _dab_effective_viols(item)
            if not vs:
                continue
            stats['cards_with_violations'] += 1
            _log(item, sec=sec, before=[f"{v['gate']}/{v['field']}：{v['reason'][:60]}" for v in vs][:8])
            if item.get('headline_only'):
                stats['headline_legacy'] = stats.get('headline_legacy', 0) + 1   # B 關時：標題違規走舊就地模式
                _log(item, action='legacy_headline_only')
                legacy.append(item)
                continue
            if item.get('rating') not in ('core', 'opp'):
                stats['noise_legacy'] += 1
                _log(item, action='legacy_noise')
                legacy.append(item)
                continue
            trig = [v for v in vs if _is_rewrite_trigger(v)]
            if not trig:
                _clear_analysis(item, vs)
                stats['analysis_cleared'] += 1
                _log(item, action='analysis_cleared')
                continue
            mat = _material_for(item, idx)
            if mat is None:
                stats['no_material'] += 1
                _log(item, action='legacy_no_material')
                legacy.append(item)
                continue
            targets.append((sec, item, mat, vs))
    if len(targets) > REWRITE_MAX_CARDS:
        targets.sort(key=lambda t: (0 if t[1].get('rating') == 'core' else 1, len(t[3])))
        for t in targets[REWRITE_MAX_CARDS:]:
            stats['over_cap'] += 1
            _log(t[1], action='legacy_over_cap')
            legacy.append(t[1])
        targets = targets[:REWRITE_MAX_CARDS]
    header = _rewrite_header()
    header_tok = estimate_tokens(header)
    entries = [(sec, it, mat, vs, estimate_tokens(_rewrite_entry(0, it, mat, vs))) for sec, it, mat, vs in targets]
    rewritten = []
    for batch in _rewrite_batches(entries, header_tok):
        prompt = header + ''.join(_rewrite_entry(n, it, mat, vs) for n, (_, it, mat, vs, _) in enumerate(batch, 1))
        max_tokens = REWRITE_BASE_MAX_TOKENS + REWRITE_PER_CARD_TOKENS * len(batch)
        stats['sent'] += len(batch)
        try:
            print(f"  → 整卡重寫 {len(batch)} 張（估 {estimate_tokens(prompt)}＋{max_tokens} tokens）")
            stats['calls'] += 1
            rows = _call_groq_rewrite(prompt, max_tokens)
        except Exception as e:
            stats['failed_calls'] += 1
            print(f"  ⚠ 整卡重寫失敗（本批改走舊就地模式）：{str(e)[:120]}")
            for _, it, _, _, _ in batch:
                _log(it, rewrite='call_failed', action='legacy_call_failed')
                legacy.append(it)
            continue
        by_id = {}
        for r in rows:
            if isinstance(r, dict):
                try:
                    by_id.setdefault(int(str(r.get('id')).lstrip('#')), r)
                except (TypeError, ValueError):
                    pass
        for n, (sec, it, _, _, _) in enumerate(batch, 1):
            r = by_id.get(n)
            if r is None:
                stats['missing'] += 1
                _log(it, rewrite='missing', action='legacy_missing')
                legacy.append(it)
                continue
            _snapshot_orig(it)
            try:
                _apply_rewrite(it, r)
            except Exception as e:
                _restore_orig(it)
                stats['rewrite_rejected'] += 1
                _log(it, rewrite=f'rejected：{e}'[:80], action='legacy_rejected')
                legacy.append(it)
                continue
            stats['rewritten'] += 1
            _log(it, rewrite='ok')
            it['_viol'] = []
            rewritten.append(it)
    if rewritten:
        dup_ids, drop_ids = _post_rewrite_checks(data, rewritten, news_by_cat, recent_titles, recent_items, stats)
        if dup_ids:
            stats['dup_removed'] = len(dup_ids)
            for it in rewritten:
                if id(it) in dup_ids:
                    _log(it, action='dup_removed')
                    _gate_reason_set('gate_rewrite', it.get('title'), '重寫後與近日或同日新聞重複，移除')
            _remove_cards(data, dup_ids)
        for it in rewritten:
            if id(it) in dup_ids:
                continue
            vs = _dab_effective_viols(it)
            if id(it) in drop_ids or any(_is_rewrite_trigger(v) for v in vs):
                # 重寫後 title／body 仍違規（或查核判 drop）→ 還原原卡，走舊就地模式（最差＝main）
                _log(it, after=[f"{v['gate']}/{v['field']}：{v['reason'][:60]}" for v in vs][:8]
                     + (['llm_fact_check：drop'] if id(it) in drop_ids else []), action='reverted_legacy')
                _restore_orig(it)
                stats['reverted_legacy'] += 1
                legacy.append(it)
            elif vs:
                _clear_analysis(it, vs)
                stats['analysis_cleared'] += 1
                _log(it, after=[f"{v['gate']}/{v['field']}：{v['reason'][:60]}" for v in vs][:8],
                     action='rewritten_analysis_cleared')
                stats['passed_after'] += 1
            else:
                _log(it, after=[], action='rewritten_ok')
                stats['passed_after'] += 1
    legacy_inplace(data, legacy, news_by_cat, stats)
    stats['items'] = list(logs.values())[:30]
    print(f"  → 整卡重寫：有違規 {stats['cards_with_violations']}、送出 {stats['sent']}、重寫 {stats['rewritten']}、"
          f"通過 {stats['passed_after']}、分析欄清空交補寫 {stats['analysis_cleared']}、"
          f"舊就地模式 {stats['legacy']}（移除 {stats['legacy_removed']}）、重複移除 {stats['dup_removed']}")
    return stats

def legacy_fallback_all(data, news_by_cat):
    """gate_rewrite 整段拋例外時的外層後備：仍有違規紀錄的卡、以及有 _orig 的卡（已重寫但可能還沒過補齊再驗）
    一律還原原卡並套舊就地模式。"""
    items = [it for s in ('hw', 'corp', 'app') for it in (data.get(s) or [])
             if isinstance(it, dict) and not _is_placeholder(it) and (_viols(it) or isinstance(it.get('_orig'), dict))]
    for it in items:
        if isinstance(it.get('_orig'), dict):
            _restore_orig(it)
    return legacy_inplace(data, items, news_by_cat)

# ── LLM 查核關卡 ──
def estimate_tokens(text):
    """粗估 token：中日韓字元約 1 token／字，其餘約 3.5 字元／token（偏保守）。"""
    text = text or ''
    cjk = len(re.findall(r'[　-〿一-鿿＀-￯]', text))
    return int(cjk + (len(text) - cjk) / 3.5) + 1

def _fact_check_header():
    pairs = '、'.join(f"{en}→{zh}" for en, zh in PERSON_NAME_ZH.items())
    return (
        "你是新聞查核員。下面每一則是根據「原文素材」寫成的新聞卡片。請只依各則自己的原文素材逐則查核，"
        "不得使用原文以外的知識、不得引入原文沒有的資訊。\n"
        "查核項目：數字與單位、時間範圍（單季／累計／全年、實際值或預測年份）、指標種類（營收／營業利益／淨利、"
        "預測或實際）、限定語（up to＝最多、at least＝至少、about＝約，不可寫成「超過」）、發言歸屬（標題或作者的話"
        "不可寫成某人原話）、人物職稱與所屬機構、地理與對象範圍、人名（只准以下對照表用中文：" + pairs +
        "；表外人名必須保留原文英文拼寫）。\n"
        "【只有標題的卡片】SOURCE 標示「只有標題」時，標題是唯一素材，只查 TITLE 與 BODY：凡是標題沒寫的事實"
        "（用途、背景、職稱、數字、型號、影響、因果推論）都算錯，判 fix，並在 body 回傳「一句直譯原文標題」的修正句。\n"
        "【只有 RSS 描述的卡片】SOURCE 標示「只有 RSS 描述」時，標題與描述是唯一素材，只查 TITLE 與 BODY：BODY 最多 2 句，"
        "凡是描述沒寫的資訊（全球等範圍、細項分類、與前期比較、趨勢、用途、因果推論）都算錯，判 fix，"
        "並在 body 回傳只含描述資訊的修正句（寫不出來就回傳一句直譯描述）。\n"
        "【範圍、語氣、歸屬】下列三類一律判 fix 並回傳修正後的 title／body：①擴大範圍——原文講部分、特定環節、"
        "單一模型或產品，卡片寫成整體（例：某模型的 prompt processing 約三天，不可寫成整個 GPU 上線約三天）；"
        "②改變語氣強度——cannot maintain 是「無法維持」不是「將失去」、may／could 是「可能」不是「將」、"
        "up to 是「最多」不是「超過」；③漏掉歸屬——原文是某人或某公司的說法、或對特定對象（如 IPO 投資人）的陳述，"
        "卡片必須保留歸屬（「據 X 表示」「X 向投資人稱」），不可寫成既定事實。\n"
        # 11-18 B：11-18 產出三類中度錯誤（提案寫成已通過、交易總值寫成部分股權價格、聯邦眾議員寫成州議員）
        "【狀態、口徑、職稱】下列三類同樣判 fix：④進度狀態——法案、規則、協議、交易、計畫要照原文的階段："
        "proposed／introduced／pending 是「提案中」，passed the House 只是「眾議院已通過」不是「已通過成法」，"
        "傳聞或洽談中不可寫成已完成；⑤金額口徑——transaction／deal valued at 是整筆交易總值，不可寫成買下某部分股權的價格，"
        "估值不可寫成募資額、預估不可寫成實際；⑥職稱照原文——Congressman／Representative 是美國聯邦眾議員、Senator 是聯邦參議員，"
        "原文有 State／local 限定就照寫（State Representative 是州眾議員），原文沒寫 state 就不可寫成州議員或地方職位，不可依地名自行推斷層級。\n"
        "判定：ok＝全部有原文支撐；fix＝有錯但可只靠原文修正（刪掉或改成原文說法，不准補新資訊），"
        "回傳修正後的 title 與 body（若 impact／insight／chain 有列出且有錯，一併回傳修正版，"
        'chain 格式 [{"label":"…","type":"up|down|warn|neutral"}]）；'
        "drop＝主要事實與原文不符且無法修正。title／body 一律繁體中文（台灣用語）。\n"
        "輸出純 JSON 陣列，不加說明或 markdown；每一則都必須回覆、id 照抄輸入編號：\n"
        '[{"id":1,"verdict":"ok"},{"id":2,"verdict":"fix","title":"…","body":"…","reason":"…"},'
        '{"id":3,"verdict":"drop","reason":"…"}]\n\n'
    )

def _fact_check_entry(n, item, mat):
    lines = [f"#{n}", "TITLE: " + (item.get('title') or ''), "BODY: " + (item.get('body') or '')]
    ho = bool(item.get('headline_only') or (mat or {}).get('headline_only'))
    do = bool(not ho and (item.get('desc_only') or (mat or {}).get('desc_only')))
    # 只有標題／只有描述的卡：impact／insight／chain 由程式一律清空（scrub_*），查核只看 title 與 body
    if not ho and not do:
        for f in ('impact', 'insight'):
            v = item.get(f) or ''
            if isinstance(v, str) and v.strip() and re.search(r'\d', v):
                lines.append(f.upper() + ": " + v)
    if mat is None:
        lines.append("SOURCE: （找不到原文素材）")
    else:
        if mat.get('headline_only'):
            label = "SOURCE（只有標題）"
        elif do:
            label = "SOURCE（只有 RSS 描述）"   # 11-17 B：標題＋描述是唯一素材
        else:
            label = "SOURCE"
        lines.append(label + ": " + (mat.get('text') or '')[:FACT_CHECK_MATERIAL_CHARS])
    return '\n'.join(lines) + '\n\n'

def _call_groq_fact_check(prompt):
    """同模型、同 fallback（413 改用 20b）；回傳 (解析後的 list, usage dict)。"""
    from groq import APIStatusError as GroqAPIStatusError
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    response = None
    for model in models:
        try:
            _groq_wait_window()
            response = client.chat.completions.create(
                model=model,
                reasoning_effort=FACT_CHECK_REASONING,
                messages=[
                    {"role": "system", "content": "只輸出純JSON陣列，不加任何說明或markdown。全程繁體中文。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=FACT_CHECK_MAX_TOKENS,
            )
            _groq_mark(response)
            break
        except GroqAPIStatusError as e:
            _groq_mark(None)
            if e.status_code == 413 and model != models[-1]:
                print(f"  → {model} 超出 TPM，查核改用備用模型…")
                continue
            raise
    raw = (response.choices[0].message.content or '').strip()
    if response.choices[0].finish_reason == 'length':
        raise ValueError(f"查核回應被截斷（finish_reason=length，{len(raw)} 字）")
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
    parsed = json.loads(raw)
    if isinstance(parsed, dict):
        parsed = next((v for v in parsed.values() if isinstance(v, list)), [])
    return parsed, _GROQ_STATE.get('last_usage')

def _fact_check_batches(entries, header_tokens):
    """依 token 預算分批：每批 header＋各則 ≤ FACT_CHECK_TOKEN_BUDGET − FACT_CHECK_MAX_TOKENS。
    單則就超過預算者回傳在 skipped。entries：[(n, item, text)]。"""
    limit = FACT_CHECK_TOKEN_BUDGET - FACT_CHECK_MAX_TOKENS
    batches, cur, cur_tok, skipped = [], [], header_tokens, []
    for e in entries:
        tk = estimate_tokens(e[2])
        if header_tokens + tk > limit:
            skipped.append(e)
            continue
        if cur and cur_tok + tk > limit:
            batches.append((cur, cur_tok))
            cur, cur_tok = [], header_tokens
        cur.append(e)
        cur_tok += tk
    if cur:
        batches.append((cur, cur_tok))
    return batches, skipped

def apply_fact_check_results(batch, results, stats):
    """batch：[(n, item, text)]，n 為批內編號 1..k；results：LLM 回傳 list。以編號對應，回傳要移除的 item 清單。
    漏答者保留原樣並計入 stats['missing']；無效編號略過。容錯：批內編號一個都對不上、但回傳筆數
    與批內則數相同時（例如 LLM 自行改用別的編號起點），依回傳順序對應並計入 stats['positional']。
    fix 只回 body 時保留原標題。修正過的卡片記入 _FACT_CHECK_FIXED，供之後重跑既有文字閘門。"""
    by_id = {}
    dict_results = [r for r in (results or []) if isinstance(r, dict)]
    for r in dict_results:
        rid = r.get('id')
        if isinstance(rid, str) and rid.strip().lstrip('#').isdigit():
            rid = int(rid.strip().lstrip('#'))
        if isinstance(rid, int) and not isinstance(rid, bool):
            by_id.setdefault(rid, r)
    batch_ids = [n for n, _, _ in batch]
    if not any(n in by_id for n in batch_ids) and len(dict_results) == len(batch) and batch:
        by_id = {n: r for n, r in zip(batch_ids, dict_results)}
        stats['positional'] = stats.get('positional', 0) + 1
    removals = []
    for n, item, _ in batch:
        r = by_id.get(n)
        verdict = (r or {}).get('verdict')
        verdict = verdict.strip().lower() if isinstance(verdict, str) else ''
        title = (item.get('title') or '')[:60]
        rec = {'title': title, 'verdict': verdict or 'missing'}
        if r is None or verdict not in ('ok', 'fix', 'drop'):
            stats['missing'] += 1
            rec['verdict'] = 'missing'
        elif verdict == 'ok':
            stats['ok'] += 1
        elif verdict == 'drop':
            stats['dropped'] += 1
            removals.append(item)
            rec['reason'] = str(r.get('reason') or '')[:120]
            _gate_reason_set('llm_fact_check', item.get('title'), 'drop：' + rec['reason'])
        elif _reporting():
            # 12-07 A：判定模式——fix 不套用、不刪句，記違規（附理由與查核員建議）交整卡重寫
            rec['returned'] = {k: (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))[:200]
                               for k, v in r.items() if k in ('title', 'body', 'impact', 'insight', 'chain')}
            reason = str(r.get('reason') or '')[:200]
            hint = {k: r.get(k).strip() for k in ('title', 'body', 'impact', 'insight')
                    if isinstance(r.get(k), str) and r.get(k).strip()}
            for f in _fc_fields(item, r):
                cur = item.get(f)
                cur = cur if isinstance(cur, str) else json.dumps(cur, ensure_ascii=False)
                _viol(item, 'llm_fact_check', f, cur, 'LLM 查核判 fix：' + reason, hint=hint)
            item['_fc_r'] = {k: copy.deepcopy(v) for k, v in r.items() if k != 'id'}   # 舊就地模式退路直接套用
            stats['reported'] = stats.get('reported', 0) + 1
            rec['action'] = 'reported'
            rec['reason'] = reason[:120]
        else:
            # 11-16：1116c 試跑兩則 fix 實際沒改到內容 → 記下 LLM 回傳的新欄位，方便追查
            rec['returned'] = {k: (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))[:200]
                               for k, v in r.items() if k in ('title', 'body', 'impact', 'insight', 'chain')}
            nt, nb = r.get('title'), r.get('body')
            if not (isinstance(nt, str) and nt.strip()):
                nt = item.get('title') or ''
            unchanged = (isinstance(nb, str) and nb.strip() == (item.get('body') or '').strip()
                         and nt.strip() == (item.get('title') or '').strip()
                         and not any(isinstance(r.get(f), (str, list)) and r.get(f) != item.get(f)
                                     for f in ('impact', 'insight', 'chain') if f in r))
            # 11-30：fix 回傳英文（未翻譯）的 title／body 不採用，比照無修正內容處理
            not_zh = _not_chinese(nb) or _not_chinese(nt)
            if not_zh:
                stats['fix_not_chinese'] = stats.get('fix_not_chinese', 0) + 1
            if not (isinstance(nb, str) and nb.strip()) or unchanged or not_zh:
                # fix 卻沒給修正內容：只有標題的卡改用標題直譯句＋決定性清理；一般卡降為 opp
                stats['fix_no_content'] = stats.get('fix_no_content', 0) + 1
                rec['verdict'] = 'fix_not_chinese' if not_zh else 'fix_no_content'
                rec['reason'] = str(r.get('reason') or '')[:120]
                if item.get('headline_only'):
                    item['body'] = headline_sentence(item)
                    scrub_headline_only_item(item)
                    rec['action'] = 'headline_scrub'
                elif item.get('desc_only'):
                    # 11-17 B：程式無法自行翻譯描述，退回標題直譯一句（標題即描述素材的一部分）＋決定性清理
                    item['body'] = headline_sentence(item)
                    scrub_desc_only_item(item)
                    rec['action'] = 'desc_scrub'
                else:
                    # 12-03：一般卡查核判 fix 卻沒給可用修正 → 依理由刪掉被點名的句子／欄位（原本只降級、錯句仍上線）；
                    # 理由沒點名任何內容才退回標題一句（之後多半被標題複述閘門移除）；core 降 opp
                    if remove_flagged_content(item, str(r.get('reason') or '')):
                        rec['action'] = 'flagged_removed'
                    else:
                        scrub_headline_only_item(item)
                        rec['action'] = 'general_scrub'
                    if item.get('rating') == 'core':
                        item['rating'] = 'opp'
                _gate_reason_set('llm_fact_check', item.get('title'), 'fix 無修正內容：' + rec['reason'])
            else:
                item['title'] = nt.strip()
                item['body'] = nb.strip()
                _FACT_CHECK_FIXED.append(item)
                for f in ('impact', 'insight'):
                    if isinstance(r.get(f), str) and f in item and (r.get(f).strip() or item.get('headline_only')):
                        item[f] = r[f].strip()
                ch = r.get('chain')
                if isinstance(ch, list) and 'chain' in item and all(
                        isinstance(n_, dict) and isinstance(n_.get('label'), str) and n_['label'].strip()
                        and n_.get('type') in ('up', 'down', 'warn', 'neutral') for n_ in ch):
                    item['chain'] = ch
                if item.get('headline_only'):
                    scrub_headline_only_item(item)
                elif item.get('desc_only'):
                    scrub_desc_only_item(item)
                stats['fixed'] += 1
                rec['reason'] = str(r.get('reason') or '')[:120]
                rec['new_title'] = item['title'][:60]
        if len(stats['items']) < 30 and rec['verdict'] != 'ok':
            stats['items'].append(rec)
    return removals

def llm_fact_check(data, news_by_cat):
    """LLM 查核關卡：每分類一次（必要時分批）送「卡片 title/body＋原文素材」，逐則回 ok／fix／drop。
    呼叫前 _groq_wait_window 維持 65 秒間隔；任何失敗都保留原卡、不影響當日輸出。"""
    stats = {'enabled': LLM_FACT_CHECK, 'calls': 0, 'failed_calls': 0, 'checked': 0, 'ok': 0, 'fixed': 0,
             'dropped': 0, 'missing': 0, 'skipped_over_budget': 0, 'est_prompt_tokens': [], 'usage': [],
             'items': []}
    try:
        RUN_STATS['llm_fact_check'] = stats
    except Exception:
        pass
    if not LLM_FACT_CHECK:
        return stats
    idx = _fa_index_materials(news_by_cat)
    header = _fact_check_header()
    header_tok = estimate_tokens(header)
    for sec in ('hw', 'corp', 'app'):
        items = [it for it in data.get(sec, []) or [] if isinstance(it, dict) and not _is_placeholder(it)]
        if not items:
            continue
        # 11-17 B：desc_only／headline_only 卡必送查核——排在最前面，分批時優先進第一批
        items.sort(key=lambda it: 0 if (it.get('desc_only') or it.get('headline_only')) else 1)
        stats['desc_only_sent'] = stats.get('desc_only_sent', 0) + sum(1 for it in items if it.get('desc_only'))
        entries = [(n, it, _fact_check_entry(n, it, _material_for(it, idx))) for n, it in enumerate(items, 1)]
        batches, skipped = _fact_check_batches(entries, header_tok)
        stats['skipped_over_budget'] += len(skipped)
        removals = []
        for batch, est in batches:
            # 每批重新從 1 編號（批內編號），避免 LLM 自行從 1 起算時整批對不上
            batch = [(i, it, _fact_check_entry(i, it, _material_for(it, idx))) for i, (_, it, _) in enumerate(batch, 1)]
            prompt = header + ''.join(e[2] for e in batch)
            stats['est_prompt_tokens'].append(est)
            try:
                print(f"  → 查核 {sec}：{len(batch)} 則（估 {est}＋{FACT_CHECK_MAX_TOKENS} tokens）")
                results, usage = _call_groq_fact_check(prompt)
                stats['calls'] += 1
                stats['usage'].append(usage)
                stats['checked'] += len(batch)
                removals.extend(apply_fact_check_results(batch, results, stats))
            except Exception as e:
                stats['calls'] += 1
                stats['failed_calls'] += 1
                print(f"  ⚠ 查核 {sec} 失敗，保留原卡（不影響資料生成）：{str(e)[:120]}")
        if removals:
            data[sec] = [it for it in data.get(sec, []) if not any(it is r for r in removals)]
            if not data[sec]:
                data[sec] = [make_placeholder_item(sec)]
    print(f"  → LLM 查核：檢查 {stats['checked']} 則，ok {stats['ok']}、修正 {stats['fixed']}、"
          f"移除 {stats['dropped']}、漏答 {stats['missing']}、超出預算略過 {stats['skipped_over_budget']}、"
          f"呼叫失敗 {stats['failed_calls']}")
    return stats

_FACT_CHECK_FIXED = []

def recheck_fixed_items(data):
    """LLM 查核 fix 過的卡片再過既有文字閘門（禁句、幻覺 pattern、幻覺數字、低品質），只處理被修正的卡。"""
    fixed_ids = {id(it) for it in _FACT_CHECK_FIXED}
    sub = {sec: [it for it in data.get(sec, []) or [] if isinstance(it, dict) and id(it) in fixed_ids]
           for sec in ('hw', 'corp', 'app')}
    if not any(sub.values()):
        return
    for fn in (downgrade_forbidden_phrases, downgrade_hallucination_patterns, downgrade_hallucinated,
               downgrade_low_quality):
        try:
            fn(sub)
        except Exception as e:
            print(f"  ⚠ 查核後重跑 {fn.__name__} 失敗（略過）：{e}")

# ── 週報 ──
def normalize_weekly_part(part):
    """LLM 雙重跳脫留下的字面反斜線 n（\\n 兩字元）轉成真換行；去掉空行與行首尾空白。"""
    if not isinstance(part, str):
        return ''
    t = re.sub(r'\\+n', '\n', part)
    return '\n'.join(l.strip() for l in t.split('\n') if l.strip())

def check_weekly_numbers(data, news_by_cat):
    """週報每一句的數字須在今日最終條目（title/body/impact/insight）或素材原文找得到；
    找不到的句子刪除，刪到只剩前綴（HW：等）的行整行刪除。"""
    ws = data.get('weekly_summary')
    if not ws or not isinstance(ws, str):
        return None
    ref_parts = []
    for sec in ('hw', 'corp', 'app'):
        for it in data.get(sec, []) or []:
            if isinstance(it, dict) and not _is_placeholder(it):
                ref_parts.extend(str(it.get(f) or '') for f in ('title', 'body', 'impact', 'insight'))
    ref_parts.extend(m['text'] for m in _fa_index_materials(news_by_cat).values())
    ref = '\n'.join(ref_parts)
    removed = []
    out_lines = []
    for line in ws.split('\n'):
        pm = re.match(r'^\s*([^：:]{1,8}[：:])\s*', line)
        prefix = pm.group(1) if pm else ''
        content = line[pm.end():] if pm else line
        kept, dropped = _ng_drop_unsupported_sentences(content, ref)
        if dropped:
            removed.extend(dropped)
        if kept.strip():
            out_lines.append(prefix + kept)
    data['weekly_summary'] = '\n'.join(out_lines) or None
    try:
        RUN_STATS['weekly_numeric'] = {'removed_numbers': removed[:20]}
    except Exception:
        pass
    if removed:
        print(f"  ✂ 週報刪除數字無出處的句子：{removed[:5]}")
    return removed
# ══════════════════════════════════════════════════════════════════
#  5. HISTORY
# ══════════════════════════════════════════════════════════════════
DATA_PATH = 'data/history.json'

def _glossary_key(term):
    """詞彙比對 key：去頭尾空白、小寫、取括號前主詞（HBM (High Bandwidth Memory) -> hbm）。"""
    t = (term or '').strip()
    t = re.split(r'[(（]', t, maxsplit=1)[0]
    return t.strip().lower()

def _known_glossary_keys(history, html_path=None, exclude_date=None):
    """蒐集既有詞：html 靜態詞彙表 term:"..." ＋ history 各天 glossary_new。讀檔失敗一律 fallback 成不排除。"""
    keys = set()
    try:
        if html_path is None:
            html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'ai_tracker_v6.html')
        with open(html_path, encoding='utf-8') as f:
            for m in re.finditer(r'\bterm:"([^"]+)"', f.read()):
                k = _glossary_key(m.group(1))
                if k:
                    keys.add(k)
    except Exception as e:
        print(f"  ⚠ 讀取靜態詞彙表失敗，略過此排除來源：{e}")
    try:
        for day in (history or []):
            if exclude_date and day.get('date') == exclude_date:
                continue  # 同日重跑時不排除自己上次寫入的詞
            for g in (day.get('glossary_new') or []):
                k = _glossary_key(g.get('term') if isinstance(g, dict) else '')
                if k:
                    keys.add(k)
    except Exception as e:
        print(f"  ⚠ 讀取 history 詞彙失敗，略過此排除來源：{e}")
    return keys

def filter_new_glossary(items, history, html_path=None, exclude_date=None):
    """同批依 term 去重，並排除已收錄的詞。任何例外都 fallback 成只做同批去重。"""
    try:
        known = _known_glossary_keys(history, html_path, exclude_date)
    except Exception as e:
        print(f"  ⚠ 詞彙排除清單建立失敗，fallback 不排除：{e}")
        known = set()
    seen, out = set(), []
    for g in (items or []):
        k = _glossary_key(g.get('term') if isinstance(g, dict) else '')
        if not k or k in seen or k in known:
            continue
        seen.add(k)
        out.append(g)
    return out

def load_history():
    if os.path.exists(DATA_PATH):
        with open(DATA_PATH, encoding='utf-8') as f:
            return json.load(f)
    return []

def _strip_bad_chars(o):
    """12-07：LLM 偶爾吐出 U+FFFD（如「基\ufffd礎設施」），遞迴移除，寫檔與寄信前各過一次"""
    if isinstance(o, str):
        # 12-07：人名大陸譯名決定性換成台灣譯名（prompt 已有 PERSON_NAME_ZH，仍偶有「特朗普」漏網）
        return o.replace('\ufffd', '').replace('特朗普', '川普')
    if isinstance(o, list):
        return [_strip_bad_chars(x) for x in o]
    if isinstance(o, dict):
        return {k: _strip_bad_chars(v) for k, v in o.items()}
    return o

def save_history(history):
    if DRY_RUN:
        print("  → DRY_RUN：不寫 data/history.json")
        return
    history.sort(key=lambda x: x['date'], reverse=True)
    history = _strip_bad_chars(history[:7])
    os.makedirs('data', exist_ok=True)
    with open(DATA_PATH, 'w', encoding='utf-8') as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    return history

def upsert(history, data):
    idx = next((i for i,h in enumerate(history) if h['date']==data['date']), None)
    if idx is not None: history[idx] = data
    else: history.append(data)
    return history

# ══════════════════════════════════════════════════════════════════
#  5. EMAIL（5/5 content quality）
# ══════════════════════════════════════════════════════════════════
import html as _html_mod


# ══════════════════════════════════════════════════════════════════
#  11-30 C 背景補充（context）＋ D 薄卡排最後
#  卡片新欄位 context：[{text, source, source_label, date}]，最多 CONTEXT_MAX_SENTENCES 句。
#  素材＝(1) ddgs／Google News 搜尋到、白名單網域、抓得到全文的近 30 天文章；
#        (2) data/history.json 近 14 天其他日期、主題相關的卡片（以其 title＋body 為素材、其 source 為連結）。
#  LLM 只回事實欄位＋原文引用 {text, quote, material_id}，保留與否由 context_gate 依固定規則決定。
# ══════════════════════════════════════════════════════════════════
# 推論／預測／因果評論／傳聞／計畫字眼：背景只收已發生的事實（text 與 quote 都掃）
# 「傳」單字排除傳喚、傳輸、傳統、宣傳等非傳聞用法
_CTX_SPECULATIVE = re.compile(
    r'預計|預期|預估|預料|可能|或將|將會|有望|恐將|恐怕|料將|估計|意味|顯示出|代表著|凸顯|突顯|'
    r'導致|因此|所以|勢必|未來|看好|看壞|利多|利空|有助於|將使|使得|進而|反映出|'
    r'(?<![宣流遺上下自])傳(?![喚輸統播送遞奇承真導票球記])|據報|據悉|知情人士|消息人士|擬|計畫|計劃|'
    r'預定|打算|將於|考慮|洽談')
# quote 的英文傳聞／計畫字眼（may 只抓小寫，避免誤中月份 May）
_CTX_RUMOR_EN = re.compile(
    r'\b(?:reportedly|sources?\s+(?:said|say|says)|people\s+familiar|according\s+to\s+(?:people|sources|a\s+person)|'
    r'plans?\s+to|planning\s+to|expected\s+to|could|considering|in\s+talks|weighs|weighing|weigh|'
    r'will|would|is\s+set\s+to|intends?\s+to|aims?\s+to|is\s+poised\s+to|hopes?\s+to|is\s+looking\s+to|'
    r'allegedly|rumou?red|said\s+to|believed\s+to)\b', re.I)
_CTX_RUMOR_EN_MAY = re.compile(r'\bmay\b')
# quote 含明確時間詞 → 丟句（網頁素材日期是報導日，不是事件日，避免時序錯置）
_CTX_TIME_EN = re.compile(
    r'\b(?:January|February|March|April|June|July|August|September|October|November|December|'
    r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\b\.?|\bMay\s+\d|\bin\s+May\b|'
    r'\b(?:19|20)\d{2}\b|\b(?:last|next|this|past)\s+(?:week|month|year|quarter|monday|tuesday|wednesday|'
    r'thursday|friday|saturday|sunday)\b|\bearlier\s+this\b|\blater\s+this\b|\bago\b|\byesterday\b|'
    r'\btomorrow\b|\bon\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|'
    r'\b(?:today|tonight|recently|currently|now|this\s+morning|this\s+week|'
    r'monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', re.I)
# 11-30 第三輪：語意反轉硬檢。text 有否定詞 → quote 須有英文否定；text 有最高級／首次 → quote 須有對應字。
#    否定詞排除常見非否定複合詞（無人機、不同…），避免誤殺。
_CTX_NEG_ZH = re.compile(r'並未|未|沒有|(?<![並])不(?![同斷僅少久過但])|無(?![人線論])')
_CTX_NEG_EN = re.compile(r"\b(?:not|no|never|without|none|neither|nor)\b|n't\b", re.I)
_CTX_SUPER_ZH = re.compile(r'首度|首次|首個|首款|首座|最大|最高|最多|最快|最強|唯一|全球第一|史上')
_CTX_SUPER_EN = re.compile(r'\b(?:first|largest|biggest|highest|most|only|record|top|fastest|greatest)\b', re.I)
_CTX_TIME_ZH = re.compile(r'\d+\s*月|\d{4}\s*年|去年|今年|明年|上週|上周|上月|上個月|本月|本週|日前|稍早|昨天|昨日|前天|週[一二三四五六日]')
# 中文標題相關性比對時太泛、不算共同主題的 bigram
_CTX_GENERIC_BIGRAMS = frozenset(
    ('美國', '中國', '公司', '宣布', '市場', '產業', '技術', '發布', '推出', '計畫', '資料', '料中',
     '中心', '晶片', '人工', '工智', '智慧', '科技', '全球', '投資', '億美', '美元', '營收', '成長'))
CONTEXT_QUOTE_MIN_CHARS = 30
CONTEXT_DUP_OVERLAP = 0.5        # text 的中文 bigram 有一半以上出現在卡片 body → 視為重述
_CTX_QUOTE_STOP = frozenset(('company', 'companies', 'firm', 'firms', 'people', 'thing', 'things'))

def _ctx_bigrams(text):
    return {a + b for a, b in _cjk_bigrams(text or '')}

def _ctx_overlap(a, b):
    """a 的中文 bigram 中出現在 b 的比例（a 沒有中文 bigram 回 0）。"""
    ba = _ctx_bigrams(a)
    if not ba:
        return 0.0
    return len(ba & _ctx_bigrams(b)) / len(ba)

def _ctx_norm(s):
    """引用比對用：還原 HTML 實體、統一引號、壓空白、轉小寫。"""
    s = _html_unescape(s or '')
    s = s.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
    return re.sub(r'\s+', ' ', s).strip().lower()

def _ctx_parse_date(v):
    """ddgs 的 ISO 日期或 RSS pubDate → 台北時間 date；失敗回 None。"""
    if not v:
        return None
    try:
        s = str(v).strip()
        if re.match(r'\d{4}-\d{2}-\d{2}', s):
            dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        else:
            dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TW).date()
    except Exception:
        return None

def _ctx_entity_keys(text):
    try:
        return {ent['key'] for ent, _ in _eg_mentions(text or '')[0]}
    except Exception:
        return set()

def _ctx_relevance(card, other):
    """主題相關分數：共同別名表實體 ×2＋共同英文專有名詞（非實體）＋共同中文標題 bigram（去泛詞）。
    只有 1 個共同實體（例：都提到 Nvidia）不夠，須再有其他共同詞。"""
    a = (card.get('title') or '') + ' ' + (card.get('body') or '')
    b = (other.get('title') or '') + ' ' + (other.get('body') or '')
    ents = _ctx_entity_keys(a) & _ctx_entity_keys(b)
    ent_words = {w.lower() for k in ents for w in re.findall(r'[A-Za-z0-9]+', str(k))}
    la = {w.lower() for w in re.findall(r'(?<![A-Za-z0-9])[A-Z][A-Za-z0-9\-]{2,}', a)}
    lb = {w.lower() for w in re.findall(r'(?<![A-Za-z0-9])[A-Z][A-Za-z0-9\-]{2,}', b)}
    latin = (la & lb) - ent_words - _ALT_STOPWORDS - _PROPER_QUERY_SKIP
    cjk = (_ctx_bigrams(card.get('title')) & _ctx_bigrams(other.get('title'))) - _CTX_GENERIC_BIGRAMS
    score = 2 * len(ents) + len(latin) + len(cjk)
    if score < 3 or (len(ents) < 2 and not latin and not cjk):
        return 0
    return score

def _ctx_title_latin(t):
    """標題中的英文專有名詞（首字大寫、3 字以上，去通用詞）。"""
    return ({w.lower() for w in re.findall(r'(?<![A-Za-z0-9])[A-Z][A-Za-z0-9\-]{2,}', t or '')}
            - _ALT_STOPWORDS - _PROPER_QUERY_SKIP - _ALT_COMMON)

def _ctx_same_event(card, mat, card_en_title=''):
    """背景素材是否就是卡片的同一事件：同網址；英文標題 _alt_same_event；中文標題 bigram 重疊 ≥ 一半；
    或兩邊標題有共同的英文專有名詞（非通用詞），且再有共同別名表實體或中文標題 bigram 重疊 ≥ 0.2
    （例：「黃仁勳公布Rubin平台細節」與「Nvidia 發表 Rubin 平台」）。"""
    try:
        cs = (card.get('source') or '').strip()
        if cs and mat.get('url') and _norm_url(cs) == _norm_url(mat['url']):
            return True
        if card_en_title and mat.get('title_en') and _alt_same_event(card_en_title, mat['title_en']):
            return True
        ba, bb = _ctx_bigrams(card.get('title')), _ctx_bigrams(mat.get('title_zh'))
        ov = len(ba & bb) / min(len(ba), len(bb)) if ba and bb else 0.0
        if ov >= 0.5:
            return True
        ct = (card.get('title') or '') + ' ' + (card_en_title or '')
        mt = (mat.get('title_zh') or '') + ' ' + (mat.get('title_en') or '')
        if _ctx_title_latin(ct) & _ctx_title_latin(mt):
            ents = _ctx_entity_keys(ct + ' ' + (card.get('body') or '')) & _ctx_entity_keys(mt + ' ' + (mat.get('clue_body') or ''))
            if ents or ov >= 0.2:
                return True
    except Exception:
        return False
    return False

def _ctx_history_materials(card, history, exclude_urls, stats=None):
    """history.json 近 CONTEXT_HISTORY_DAYS 天（不含今天）主題相關的卡只當「線索」：只取 core/opp、
    非 thin_source／desc_only／headline_only、來源可信的卡，重抓其 source 原文全文當素材；抓不到就略過。
    最多 CONTEXT_HISTORY_MAX 張、試抓最多 CONTEXT_WEB_FETCH_TRIES 次。"""
    out, seen = [], set(exclude_urls)
    lo = (NOW.date() - timedelta(days=CONTEXT_HISTORY_DAYS)).isoformat()
    scored = []
    for day in history or []:
        d = str((day or {}).get('date') or '')
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', d) or d >= DATE_STR or d < lo:
            continue
        for sec in ('hw', 'corp', 'app'):
            for c in day.get(sec) or []:
                if not isinstance(c, dict) or _is_placeholder(c) or c.get('rating') not in ('core', 'opp'):
                    continue
                if c.get('thin_source') or c.get('desc_only') or c.get('headline_only'):
                    continue
                src = (c.get('source') or '').strip() if isinstance(c.get('source'), str) else ''
                if not re.match(r'^https?://', src, re.I) or _source_authoritative(src) is not True:
                    continue
                s = _ctx_relevance(card, c)
                if s:
                    scored.append((s, d, c, src))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)  # 分數高優先，同分新日期優先
    tries = 0
    for s, d, c, src in scored:
        if len(out) >= CONTEXT_HISTORY_MAX or tries >= CONTEXT_WEB_FETCH_TRIES:
            break
        key = _norm_url(src)
        if key in seen:
            continue
        seen.add(key)
        tries += 1
        try:
            text = fetch_article_text(src, max_chars=CONTEXT_WEB_CHARS, paywall_check=False)
        except Exception:
            text = None
        if not text or len(text) < 300:
            if stats is not None:
                stats['history_fetch_failed'] = stats.get('history_fetch_failed', 0) + 1
            continue
        out.append({'url': src, 'label': (c.get('source_label') or _host_of(src) or '來源'),
                    'date': d, 'title_en': '', 'title_zh': (c.get('title') or '').strip(),
                    'clue_body': (c.get('body') or '').strip(), 'text': text, 'kind': 'history'})
    return out

def _ctx_search_results(query, gstate):
    """ddgs 新聞（近一個月）為主；ddgs 沒結果才查 Google News（每卡 1 組、遇 429 全批停）。
    回傳 [{'url','title','date'(date物件或None)}]，Google News 連結待解碼。"""
    out = []
    for r in _ddgs_news(query, max_results=10, timelimit='m'):
        if isinstance(r, dict):
            out.append({'url': (r.get('url') or r.get('link') or '').strip(),
                        'title': (r.get('title') or '').strip(),
                        'date': _ctx_parse_date(r.get('date')), 'src_host': ''})
    if out or gstate.get('rate_limited'):
        return out
    try:
        import urllib.parse
        q = urllib.parse.quote(query)
        raw = _gnews_get(f"https://news.google.com/rss/search?q={q}+when:30d&hl=en-US&gl=US&ceid=US:en")
        root = ET.fromstring(raw)
    except GNewsRateLimited:
        gstate['rate_limited'] = True
        return out
    except Exception as e:
        print(f"  ⚠ 背景搜尋（Google News）失敗（不影響管線）：{str(e)[:80]}")
        return out
    for it in root.findall('.//item')[:15]:
        src_el = it.find('source')
        out.append({'url': (it.findtext('link') or '').strip(), 'title': (it.findtext('title') or '').strip(),
                    'date': _ctx_parse_date(it.findtext('pubDate')),
                    'src_host': _host_of(src_el.get('url', '')) if src_el is not None else ''})
    return out

def _ctx_web_materials(card, en_title, exclude_urls, stats, gstate):
    """搜尋同主題（共同專有名詞）、但非同一事件、白名單網域、近 30 天的文章並抓全文，最多 CONTEXT_WEB_MAX 篇。"""
    q = _proper_query(en_title) if en_title else ''
    if not q:
        return []
    stats['searched'] += 1
    _, pa = _alt_tokens(en_title)
    lo = NOW.date() - timedelta(days=CONTEXT_LOOKBACK_DAYS)
    out, tries, seen = [], 0, set(exclude_urls)
    for r in _ctx_search_results(q, gstate):
        if len(out) >= CONTEXT_WEB_MAX or tries >= CONTEXT_WEB_FETCH_TRIES:
            break
        url, t, d = r['url'], r['title'], r['date']
        if not t or not re.match(r'^https?://', url, re.I) or _norm_url(url) in seen:
            continue
        if d is None or d < lo or d > NOW.date():
            continue
        if _alt_same_event(en_title, t):
            continue   # 同一事件不是背景
        _, pb = _alt_tokens(t)
        if not (pa & pb):
            continue   # 沒有共同專有名詞，主題不相關
        if r.get('src_host') and not _alt_domain_allowed('https://' + r['src_host']):
            continue
        real = url
        if is_gnews_url(url):
            if 'dec' not in gstate:
                gstate['dec'] = dict(RUN_STATS.get('gnews_decode') or {})
            real = gnews_decode_limited(url, gstate['dec'])
            try:
                RUN_STATS['gnews_decode'] = {k: v for k, v in gstate['dec'].items() if not k.startswith('_')}
            except Exception:
                pass
            if not real or not re.match(r'^https?://', real, re.I):
                continue
        if not _alt_domain_allowed(real) or _norm_url(real) in seen:
            continue
        tries += 1
        try:
            text = fetch_article_text(real, max_chars=CONTEXT_WEB_CHARS, title=t, paywall_check=False)
        except Exception:
            text = None
        if not text or len(text) < 300:
            continue
        seen.add(_norm_url(real))
        out.append({'url': real, 'label': _host_of(real) or '來源', 'date': d.isoformat(),
                    'title_en': _strip_media_suffix(t), 'title_zh': '', 'text': text, 'kind': 'web'})
    return out

_CTX_SYSTEM = "只輸出純JSON，不加任何說明或markdown。全程繁體中文（台灣用語）。"

def _ctx_prompt(card, materials):
    head = (
        "你是新聞事實整理員。下面是一張新聞卡（CARD）與編號素材（M1、M2…）。"
        "請從素材挑出與 CARD 主題相關、但不是 CARD 同一事件的「已發生事實」，"
        "寫成最多 2 句繁體中文背景。\n"
        '只輸出 JSON：{"context":[{"text":"...","quote":"...","material_id":"M1"}]}；'
        '沒有合適的事實就輸出 {"context":[]}。\n'
        "規則：\n"
        "- text：1 句繁體中文（台灣用語），只寫素材明確寫出、已經發生的事實；"
        "禁止推論、預測、評論、因果解釋（不可用預計、可能、意味、導致、因此等字眼）。\n"
        "- text 不要寫日期（日期由程式另外顯示）；數字、公司、人名、英文專有名詞只能用素材原文出現的寫法。\n"
        "- quote：從該素材原文逐字複製的連續片段（10～200 字元，不可改字、不可拼接），必須能支撐 text。\n"
        "- material_id：quote 出自哪個素材（例 M1）。\n"
        "- 不可重述 CARD 已寫的內容，也不可描述 CARD 的同一事件。\n"
        + person_name_rule_text() + "\n"
    )
    card_txt = (f"CARD 標題：{card.get('title','')}\n"
                f"CARD 內文：{card.get('body','')}\n素材：\n")
    mats = ''.join(f"[{m['id']}] 日期：{m['date']}｜來源：{m['label']}\n{m['text']}\n\n" for m in materials)
    return head + card_txt + mats

def _ctx_estimate(prompt):
    return estimate_tokens(_CTX_SYSTEM + prompt) + CONTEXT_MAX_TOKENS

def _call_groq_context(prompt):
    """背景補充用：同模型與 fallback（413 改用 20b）；呼叫前補足與上一個 Groq 請求的 65 秒間隔。回傳解析後 JSON。"""
    from groq import APIStatusError as GroqAPIStatusError
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    response = None
    for model in models:
        try:
            _groq_wait_window()
            response = client.chat.completions.create(
                model=model,
                reasoning_effort="low",
                messages=[{"role": "system", "content": _CTX_SYSTEM},
                          {"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=CONTEXT_MAX_TOKENS,
            )
            _groq_mark(response)
            break
        except GroqAPIStatusError as e:
            _groq_mark(None)
            if e.status_code == 413 and model != models[-1]:
                print(f"  → {model} 超出 TPM，背景補充改用備用模型…")
                continue
            raise
    raw = (response.choices[0].message.content or '').strip()
    if response.choices[0].finish_reason == 'length':
        raise ValueError(f"背景補充回應被截斷（finish_reason=length，{len(raw)} 字）")
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
    return json.loads(raw)

def _ctx_quote_window(quote, text):
    """quote 在素材中的位置：回傳 quote 所在句前後各 1 句的原文；找不到回 None（正規化空白與引號後比對）。"""
    sents = [x for x in _fa_split_sentences(_html_unescape(text or '')) if x.strip()]
    ns = [_ctx_norm(x) for x in sents]
    joined, starts = '', []
    for x in ns:
        starts.append(len(joined) + (1 if joined else 0))
        joined = (joined + ' ' + x) if joined else x
    nq = _ctx_norm(quote)
    pos = joined.find(nq) if nq else -1
    if pos < 0:
        return None
    end = pos + len(nq)
    hit = [i for i, (st, x) in enumerate(zip(starts, ns)) if st < end and st + len(x) > pos]
    if not hit:
        return None
    lo, hi = max(0, min(hit) - 1), min(len(sents), max(hit) + 2)
    return ' '.join(sents[lo:hi])

def _ctx_quote_substantive(quote):
    """quote 去停用詞後須有實質詞：英文實質詞 ≥ 2 個（長度 ≥ 3），或中文字 ≥ 12 個。"""
    if len(re.findall(r'[一-鿿]', quote or '')) >= 12:
        return True
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9$][A-Za-z0-9$.'\-]*", quote or '')]
    sub = [w for w in words if len(w.strip("'.-")) >= 3 and w not in _ALT_STOPWORDS
           and w not in _RELEVANCE_STOPWORDS and w not in _CTX_QUOTE_STOP]
    return len(sub) >= 2

def _ctx_subject(text):
    """text 的主角：最早出現的別名表實體或英文專有名詞。回傳 ('ent', ent) / ('lit', 字面) / None。"""
    best = None
    try:
        for ent, _ in _eg_mentions(text)[0]:
            spans = _eg_find(ent, text)
            if spans:
                p = min(s for s, _ in spans)
                if best is None or p < best[0]:
                    best = (p, ('ent', ent))
    except Exception:
        pass
    _, covered = _eg_mentions(text)
    for m in _EG_LATIN_TOKEN.finditer(text):
        tok = m.group(0).rstrip('.-&')
        if len(tok) < 2 or not re.search(r'[A-Z]', tok) or any(covered[m.start():m.end()]) or _eg_is_generic(tok):
            continue
        if best is None or m.start() < best[0]:
            best = (m.start(), ('lit', tok))
        break
    return best[1] if best else None

def _ctx_subject_in(subj, quote):
    if subj[0] == 'ent':
        return bool(_eg_find(subj[1], quote))
    return re.search(r'(?<![A-Za-z0-9])' + re.escape(subj[1]) + r"(?:'s|’s|s)?(?![A-Za-z0-9])", quote, re.I) is not None

def context_gate(card, raw, materials, stats, card_en_title=''):
    """逐句檢查 LLM 回傳的背景句，回傳保留的 [{text, source, source_label, date}]。
    materials：{'M1': material dict}。數字／實體／範圍只對「quote 所在句前後各 1 句」比對，不是整篇素材。
    丟句原因記入 stats['dropped_by_reason']。"""
    kept = []
    drops = stats.setdefault('dropped_by_reason', {})
    body = card.get('body') or ''
    title = card.get('title') or ''
    for r in (raw if isinstance(raw, list) else [])[:6]:
        reason = None
        text = quote = ''
        mat = None
        if not isinstance(r, dict):
            reason = 'bad_format'
        else:
            text = (r.get('text') or '').strip() if isinstance(r.get('text'), str) else ''
            quote = (r.get('quote') or '').strip() if isinstance(r.get('quote'), str) else ''
            mat = materials.get(str(r.get('material_id') or '').strip().upper())
            if not text or not quote:
                reason = 'bad_format'
            elif mat is None:
                reason = 'bad_material'
        win = None
        if reason is None:
            if not re.search(r'[一-鿿]', text) or _not_chinese(text):
                reason = 'not_chinese'
            elif len(_ctx_norm(quote)) < CONTEXT_QUOTE_MIN_CHARS or not _ctx_quote_substantive(quote):
                reason = 'quote_too_weak'
            else:
                win = _ctx_quote_window(quote, mat['text'])
                if win is None:
                    reason = 'quote_not_in_material'
        if reason is None:
            subj = _ctx_subject(text)
            wctx = _eg_source_ctx(win)
            if _CTX_SPECULATIVE.search(text) or _CTX_SPECULATIVE.search(quote) \
                    or _CTX_RUMOR_EN.search(quote) or _CTX_RUMOR_EN_MAY.search(quote):
                reason = 'speculative'
            elif _CTX_TIME_EN.search(quote) or _CTX_TIME_ZH.search(quote) or _CTX_TIME_ZH.search(text):
                reason = 'time_reference'
            elif _CTX_NEG_ZH.search(text) and not _CTX_NEG_EN.search(quote):
                reason = 'polarity_mismatch'
            elif _CTX_SUPER_ZH.search(text) and not _CTX_SUPER_EN.search(quote):
                reason = 'superlative_unsupported'
            elif subj is None:
                reason = 'no_subject'
            elif not _ctx_subject_in(subj, quote):
                reason = 'subject_not_in_quote'
            elif numbers_unsupported(text, win):
                reason = 'number_unsupported'
            elif entities_unsupported(text, wctx):
                reason = 'entity_unsupported'
            elif scope_expanded(text, wctx):
                reason = 'scope_expanded'
            elif numbers_contradict(text, body, source_text=body):
                reason = 'number_contradict'
            elif _ctx_same_event(card, mat, card_en_title):
                reason = 'same_event'
            elif (_ctx_overlap(text, body) >= CONTEXT_DUP_OVERLAP or _ctx_overlap(text, title) >= 0.6
                  or any(_ctx_overlap(text, k['text']) >= CONTEXT_DUP_OVERLAP for k in kept)):
                reason = 'dup_body'
        if reason:
            drops[reason] = drops.get(reason, 0) + 1
            # 11-30 試跑：記丟句樣本供調校（只記前 8 筆、各截 200 字）
            samples = stats.setdefault('dropped_samples', [])
            if len(samples) < 8:
                samples.append({'reason': reason, 'text': text[:200], 'quote': quote[:200]})
            continue
        # _quote 只供語意查核使用，寫入卡片前移除
        kept.append({'text': text, 'source': mat['url'], 'source_label': mat['label'], 'date': mat['date'],
                     '_quote': quote})
        if len(kept) >= CONTEXT_MAX_SENTENCES:
            break
    return kept


CONTEXT_SEMANTIC_MAX_TOKENS = 2000
_CTX_SEM_SYSTEM = "只輸出純JSON陣列，不加任何說明或markdown。全程繁體中文。"

def _ctx_semantic_prompt(batch):
    head = (
        "你是事實查核員。下面每一筆有編號、英文原文引用（QUOTE）與中文句子（TEXT）。"
        "逐筆判斷 TEXT 是否完全被 QUOTE 直接支撐。\n"
        "判準：TEXT 的主詞、動作、地點、否定、時態、程度（首次、最大等）都必須是 QUOTE 直接寫出的；"
        "任何一項 QUOTE 沒寫、寫法不同或語意相反，就是 false。不可用常識或推論補足。\n"
        '只輸出 JSON 陣列，每筆都要回：[{"id":1,"supported":true,"issue":""}]；'
        "supported 為 false 時 issue 用一句話說明哪一項不符。\n\n"
    )
    rows = ''.join(f"[{n}] QUOTE：{q}\nTEXT：{t}\n\n" for n, q, t in batch)
    return head + rows

def _ctx_semantic_estimate(prompt):
    return estimate_tokens(_CTX_SEM_SYSTEM + prompt) + CONTEXT_SEMANTIC_MAX_TOKENS

def _call_groq_semantic(prompt):
    """語意查核用（與背景生成分開的呼叫）：補足 65 秒間隔、413 改用 20b。回傳解析後 JSON。"""
    from groq import APIStatusError as GroqAPIStatusError
    client = Groq(api_key=os.environ['GROQ_API_KEY'])
    models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    response = None
    for model in models:
        try:
            _groq_wait_window()
            response = client.chat.completions.create(
                model=model,
                reasoning_effort="low",
                messages=[{"role": "system", "content": _CTX_SEM_SYSTEM},
                          {"role": "user", "content": prompt}],
                temperature=0.0,
                max_tokens=CONTEXT_SEMANTIC_MAX_TOKENS,
            )
            _groq_mark(response)
            break
        except GroqAPIStatusError as e:
            _groq_mark(None)
            if e.status_code == 413 and model != models[-1]:
                print(f"  → {model} 超出 TPM，語意查核改用備用模型…")
                continue
            raise
    raw = (response.choices[0].message.content or '').strip()
    if response.choices[0].finish_reason == 'length':
        raise ValueError(f"語意查核回應被截斷（finish_reason=length，{len(raw)} 字）")
    if raw.startswith('```'):
        raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', raw)
    return json.loads(raw)

def context_semantic_check(sents, stats):
    """所有通過程式閘門的背景句，分批（每批估算 < CONTEXT_TOKEN_BUDGET）送獨立語意查核。
    回傳 {id(句子dict): True/False}。只有 supported 為 JSON true 的句子算通過；
    漏答、格式錯、呼叫失敗＝該批全部不通過（fail closed）。"""
    sc = stats.setdefault('semantic_check', {'calls': 0, 'checked': 0, 'kept': 0, 'dropped': 0, 'failed': 0})
    out = {id(k): False for k in sents}
    if not sents:
        return out
    batches, cur = [], []
    for k in sents:
        trial = cur + [k]
        rows = [(i + 1, x.get('_quote', ''), x.get('text', '')) for i, x in enumerate(trial)]
        if cur and _ctx_semantic_estimate(_ctx_semantic_prompt(rows)) >= CONTEXT_TOKEN_BUDGET:
            batches.append(cur)
            cur = [k]
        else:
            cur = trial
    if cur:
        batches.append(cur)
    for b in batches:
        rows = [(i + 1, x.get('_quote', ''), x.get('text', '')) for i, x in enumerate(b)]
        prompt = _ctx_semantic_prompt(rows)
        sc['checked'] += len(b)
        if _ctx_semantic_estimate(prompt) >= CONTEXT_TOKEN_BUDGET:
            sc['failed'] += 1
            sc['dropped'] += len(b)
            continue
        try:
            sc['calls'] += 1
            res = _call_groq_semantic(prompt)
            if isinstance(res, dict):
                res = next((v for v in res.values() if isinstance(v, list)), None)
            if not isinstance(res, list):
                raise ValueError('語意查核回傳格式錯誤')
            ans = {}
            for r in res:
                if isinstance(r, dict) and isinstance(r.get('id'), int) and not isinstance(r.get('id'), bool):
                    ans[r['id']] = r.get('supported')
            if any(n not in ans for n, _, _ in rows):
                raise ValueError('語意查核漏答')
            for n, _, _ in rows:
                ok = ans[n] is True
                out[id(b[n - 1])] = ok
                sc['kept' if ok else 'dropped'] += 1
        except Exception as e:
            sc['failed'] += 1
            sc['dropped'] += len(b)
            print(f"  ⚠ 背景語意查核失敗，該批背景句全部丟棄：{str(e)[:120]}")
    return out

def enrich_context(data, news_by_cat, history):
    """C 背景補充：core 卡（及有全文的 opp 卡）最多 CONTEXT_MAX_CARDS 張，每張 1 次 Groq 呼叫。
    任何失敗都不加 context、不影響卡片與主流程。"""
    stats = {'candidates': 0, 'searched': 0, 'materials': 0, 'llm_calls': 0, 'llm_failed': 0,
             'skipped_no_material': 0, 'skipped_budget': 0, 'skipped_untrusted': 0,
             'history_fetch_failed': 0, 'sentences_kept': 0,
             'cards_with_context': 0, 'dropped_by_reason': {},
             'semantic_check': {'calls': 0, 'checked': 0, 'kept': 0, 'dropped': 0, 'failed': 0}}
    try:
        RUN_STATS['context_enrich'] = stats
    except Exception:
        pass
    try:
        idx = _fa_index_materials(news_by_cat)
        cands, today_urls = [], set()
        for sec in ('hw', 'corp', 'app'):
            for item in data.get(sec, []):
                if not isinstance(item, dict):
                    continue
                if isinstance(item.get('source'), str) and item['source'].strip():
                    today_urls.add(_norm_url(item['source']))
                if _is_placeholder(item):
                    continue
                # 11-30：來源不可信（或無法判定）的卡不給背景
                if _source_authoritative((item.get('source') or '').strip() if isinstance(item.get('source'), str) else '') is not True:
                    stats['skipped_untrusted'] += 1
                    continue
                mat = _material_for(item, idx)
                full = bool(mat and mat.get('full')) and not item.get('thin_source')
                if item.get('rating') == 'core' or (item.get('rating') == 'opp' and full):
                    cands.append((0 if item.get('rating') == 'core' else 1, sec, item, mat))
        cands.sort(key=lambda c: c[0])
        cands = cands[:CONTEXT_MAX_CARDS]
        stats['candidates'] = len(cands)
        if not cands:
            print("  → 背景補充：無符合條件的卡片")
            return
        gstate = {}
        pending = []
        for _, sec, item, mat in cands:
            try:
                en_title = (mat or {}).get('title') or ''
                pool = _ctx_web_materials(item, en_title, today_urls, stats, gstate)
                pool += _ctx_history_materials(item, history, today_urls, stats)
                pool = [m for m in pool if not _ctx_same_event(item, m, en_title)]
                if not pool:
                    stats['skipped_no_material'] += 1
                    continue
                for i, m in enumerate(pool):
                    m['id'] = f"M{i + 1}"
                prompt = _ctx_prompt(item, pool)
                while pool and _ctx_estimate(prompt) >= CONTEXT_TOKEN_BUDGET:
                    pool = pool[:-1]
                    prompt = _ctx_prompt(item, pool)
                if not pool:
                    stats['skipped_budget'] += 1
                    continue
                stats['materials'] += len(pool)
                stats['llm_calls'] += 1
                res = _call_groq_context(prompt)
                raw = res.get('context') if isinstance(res, dict) else res
                kept = context_gate(item, raw, {m['id']: m for m in pool}, stats, en_title)
                if kept:
                    pending.append((item, kept))
            except Exception as e:
                stats['llm_failed'] += 1
                print(f"  ⚠ 背景補充失敗（不加背景，不影響卡片）：{str(e)[:120]}")
        # 11-30 第三輪：通過程式閘門的句子再做獨立語意查核（fail closed），只保留 supported===true
        verdict = context_semantic_check([k for _, ks in pending for k in ks], stats)
        for item, ks in pending:
            final = [{kk: vv for kk, vv in k.items() if kk != '_quote'} for k in ks if verdict.get(id(k)) is True]
            if final:
                item['context'] = final
                stats['sentences_kept'] += len(final)
                stats['cards_with_context'] += 1
                print(f"  ✓ 背景補充 {len(final)} 句：{item.get('title','')[:40]}")
    except Exception as e:
        print(f"  ⚠ 背景補充流程失敗（不影響資料生成）：{e}")

def sort_thin_last(data):
    """D：各區塊內 thin_source 卡排最後，其他卡相對順序不變。"""
    for sec in ('hw', 'corp', 'app'):
        items = data.get(sec)
        if not isinstance(items, list) or len(items) < 2:
            continue
        thin = [i for i in items if isinstance(i, dict) and i.get('thin_source')]
        if thin:
            data[sec] = [i for i in items if not (isinstance(i, dict) and i.get('thin_source'))] + thin

def _esc(x):
    """信件HTML插值用：外部來源／LLM文字一律escape。"""
    return _html_mod.escape(str(x if x is not None else ''), quote=True)


def _safe_url(u):
    """href只准http(s)://開頭，其餘回傳空字串（呼叫端改為只顯示文字）。"""
    u = str(u or '').strip()
    return u if re.match(r'^https?://', u, re.I) else ''

def _email_context_box(item):
    """11-30 E：信件卡片「背景」區塊（body 下、影響分析上）；全部 escape、連結只准 http(s)；禁 position/flex/grid。"""
    ctx = item.get('context') if isinstance(item, dict) else None
    if not isinstance(ctx, list) or not ctx:
        return ''
    lis = ''
    for c in ctx[:CONTEXT_MAX_SENTENCES]:
        if not isinstance(c, dict) or not isinstance(c.get('text'), str) or not c['text'].strip():
            continue
        d = c.get('date')
        # 11-30：日期是素材報導日（不是事件日），顯示為「MM/DD 報導：」
        md = f"{int(d[5:7])}/{int(d[8:10])} 報導：" if isinstance(d, str) and re.match(r'^\d{4}-\d{2}-\d{2}$', d) else ''
        url = _safe_url(c.get('source'))
        lbl = _esc(c.get('source_label') or '來源')
        if url:
            link = f' <a href="{_esc(url)}" style="color:#8a6a40;font-size:11px;">{lbl}</a>'
        else:
            link = f' <span style="color:#9e9890;font-size:11px;">{lbl}</span>'
        lis += f'<li style="margin:0 0 3px 0;">{_esc(md)}{_esc(c["text"])}{link}</li>'
    if not lis:
        return ''
    return ('<div style="background:#f0ede9;border-radius:5px;padding:8px 12px;margin-bottom:10px;'
            'font-size:12px;color:#6a6460;line-height:1.6;">'
            '<span style="font-size:10px;letter-spacing:0.6px;color:#9e9890;display:block;margin-bottom:4px;">背景</span>'
            '<ul style="margin:0;padding-left:18px;">' + lis + '</ul></div>')

_EMAIL_SEC_LABEL = {'hw': '硬體', 'corp': '巨頭', 'app': '應用'}

def _email_other_headlines(data):
    """12-07 B：信件「其他標題」區塊（只有標題素材、未做成卡片）；全部 escape、連結只准 http(s)；禁 position/flex/grid。"""
    rows = data.get('other_headlines') if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return ''
    lis = ''
    for r in rows[:15]:
        if not isinstance(r, dict) or not isinstance(r.get('title'), str) or not r['title'].strip():
            continue
        url = _safe_url(r.get('source'))
        tag = _EMAIL_SEC_LABEL.get(r.get('sec'), '')
        tag_html = f'<span style="color:#9e9890;font-size:11px;">［{_esc(tag)}］</span>' if tag else ''
        lbl = _esc(r.get('source_label') or '來源')
        link = (f' <a href="{_esc(url)}" style="color:#8a6a40;font-size:11px;">{lbl} →</a>' if url
                else f' <span style="color:#9e9890;font-size:11px;">{lbl}</span>')
        lis += f'<li style="margin:0 0 5px 0;">{tag_html}{_esc(r["title"])}{link}</li>'
    if not lis:
        return ''
    return ('<div style="margin-bottom:24px;">'
            '<h3 style="font-size:14px;font-weight:700;color:#7a756f;margin:0 0 6px 0;padding-bottom:6px;'
            'border-bottom:2px solid #7a756f33;">📋 其他標題</h3>'
            '<div style="font-size:11px;color:#9e9890;margin-bottom:8px;">只取得標題、沒有內文素材，未做成分析卡片；請點連結看原文</div>'
            '<ul style="margin:0;padding-left:18px;font-size:12.5px;color:#4a4744;line-height:1.6;">' + lis + '</ul></div>')

def build_email_html(data):
    """每日信件 HTML（12-07 從 send_email 抽出，方便不寄信也能產出檢查）；回傳含 {footer_extra} 佔位的字串。"""
    def chain_text(chain):
        return ' → '.join(_esc(c['label']) for c in chain)

    def impact_box(item):
        # 11-16：headline_only 卡 impact 與 chain 皆清空，空值時不畫空框
        inner = _esc(item["impact"]) if item.get("impact") else chain_text(item.get("chain") or [])
        if not inner:
            return ''
        return ('<div style="background:#f0ede9;border-radius:5px;padding:8px 12px;font-size:12px;color:#6a6460;">'
                '<span style="font-size:10px;text-transform:uppercase;letter-spacing:0.6px;color:#9e9890;'
                'display:block;margin-bottom:4px;">供應鏈影響分析</span>' + inner + '</div>')

    def rating_badge(r):
        return {'core':'🔵 CORE','noise':'⚫ NOISE','opp':'🟢 OPP'}.get(r,'')

    def section_html(items, color, emoji, label):
        if not items: return ''
        cards = ''
        for item in items:
            eth = f'<div style="background:#fff8f0;border-left:3px solid #c07030;padding:8px 12px;margin:8px 0;font-size:12px;color:#805020;">⚠️ {_esc(item["ethic"])}</div>' if item.get('ethic') else ''
            src_url = _safe_url(item.get('source'))
            src_lbl = _esc(item.get("source_label") or "來源連結")
            if src_url:
                src = f'<div style="margin-top:6px;font-size:11px;"><a href="{_esc(src_url)}" style="color:{color};">{src_lbl} →</a></div>'
            elif item.get('source'):
                src = f'<div style="margin-top:6px;font-size:11px;color:#9e9890;">{src_lbl}</div>'
            else:
                src = ''
            if item.get('thin_source'):
                thin = '<span style="color:#9e9890;"> · 僅摘要</span>'
                if src.endswith('</a></div>'):
                    src = src[:-len('</div>')] + thin + '</div>'
                elif src.endswith('</div>'):
                    src = src[:-len('</div>')] + thin + '</div>'
                else:
                    src = f'<div style="margin-top:6px;font-size:11px;color:#9e9890;">僅摘要</div>'
            cards += f'''
            <div style="background:#faf9f7;border-left:3px solid {color};padding:14px 16px;margin:10px 0;border-radius:0 6px 6px 0;">
              <div style="display:flex;align-items:center;margin-bottom:6px;">
                <span style="font-size:11px;font-weight:700;color:{color};background:{color}18;padding:2px 8px;border-radius:10px;border:1px solid {color}44;margin-right:8px;">{_esc(item["layer"])}</span>
                <span style="font-size:11px;color:#888;">{rating_badge(item.get("rating",""))}</span>
              </div>
              <div style="font-size:14px;font-weight:700;color:#2c2a28;margin-bottom:8px;line-height:1.4;">{_esc(item["title"])}</div>
              <div style="font-size:13px;color:#4a4744;line-height:1.65;margin-bottom:10px;">{_esc(item["body"])}</div>
              {_email_context_box(item)}{impact_box(item)}
              {eth}
              {f'<div style="margin-top:10px;font-size:12.5px;color:#3a6860;background:#f0f8f6;padding:8px 12px;border-radius:5px;border-left:2px solid #4a8a6a;">注意方向：{_esc(item["insight"])}</div>' if item.get("insight") else ''}
              {src}
            </div>'''
        return f'''
        <div style="margin-bottom:24px;">
          <h3 style="font-size:14px;font-weight:700;color:{color};margin:0 0 10px 0;padding-bottom:6px;border-bottom:2px solid {color}33;">
            {emoji} {label}
          </h3>
          {cards}
        </div>'''

    def _fmt_weekly_html(text):
        rows = []
        for ln in text.split('\n'):
            ln = ln.strip()
            if not ln: continue
            if '：' in ln:
                sep = ln.index('：')
                lbl, body = ln[:sep], ln[sep+1:]
                rows.append(f'<div style="margin:5px 0;padding:3px 0 3px 10px;border-left:2px solid #d4b060;"><strong style="font-weight:700;color:#8a6030;">{_esc(lbl)}：</strong>{_esc(body)}</div>')
            else:
                rows.append(f'<div style="margin:5px 0;padding:3px 0 3px 10px;border-left:2px solid #d4b060;">{_esc(ln)}</div>')
        return ''.join(rows)

    weekly = ''
    if data.get('weekly_summary'):
        ws_html = _fmt_weekly_html(data['weekly_summary'])
        weekly = f'''
        <div style="background:#fdf8f0;border:1px solid #d4b060;border-radius:8px;padding:16px 20px;margin:20px 0;">
          <div style="font-size:14px;font-weight:700;color:#a07040;margin-bottom:10px;">📊 本週摘要</div>
          <div style="font-size:13px;color:#4a4744;line-height:1.7;">{ws_html}</div>
        </div>'''

    # 08-11：季底最後一天（3/31、6/30、9/30、12/31）在新聞上方加一段財報回顧banner，
    # 資料來自data/hw_corp_reference.json——跟網頁HW/Corp面板同一份JSON單一來源，
    # 不會有兩邊數字不同步的問題。banner一律誠實標示ref裡的last_updated季別，
    # 不會假裝是「今天剛公布」的資料（本季財報通常季底後幾週才會公布，季底當天
    # 能用的一定是上一季或更早的數字），這就是使用者要的「先依財報更新完成後再納入」
    # ——banner只反映JSON目前實際被更新到的季別，沒更新就照實顯示舊季別，不是條件式隱藏
    qbanner = ''
    if (NOW.month, NOW.day) in [(3,31),(6,30),(9,30),(12,31)]:
        ref_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'hw_corp_reference.json')
        try:
            with open(ref_path, 'r', encoding='utf-8') as f:
                ref = json.load(f)

            def _ref_card(c):
                return f'''<div style="background:#faf9f7;border:1px solid #d8d4ce;border-radius:8px;padding:10px 14px;margin-bottom:8px;">
                  <div style="font-size:11px;color:#7a756f;text-transform:uppercase;letter-spacing:.5px;">{_esc(c["label"])}</div>
                  <div style="font-size:16px;font-weight:700;color:#2c2a28;margin:2px 0;">{_esc(c["value"])}</div>
                  <div style="font-size:11.5px;color:#7a756f;line-height:1.5;">{_esc(c["sub"])}</div>
                </div>'''

            hw_cards = ''.join(_ref_card(c) for c in (ref.get('hw',{}).get('bottleneck_cards') or []) + (ref.get('hw',{}).get('vendor_cards') or []))
            corp_cards = ''.join(_ref_card(c) for c in (ref.get('corp',{}).get('metric_cards') or []))
            qbanner = f'''
            <div style="background:#f0f5f8;border:1px solid #b8c8d8;border-radius:8px;padding:16px 20px;margin:20px 0;">
              <div style="font-size:14px;font-weight:700;color:#3a5a7a;margin-bottom:4px;">📊 季底財報回顧（{_esc(ref.get("last_updated","—"))}）</div>
              <div style="font-size:11px;color:#9e9890;margin-bottom:12px;">本季最後一天彙整目前掌握的最新財報數字，僅供快速回顧；本季（今日）財報通常尚未公布，上方季別為實際最後更新的資料來源</div>
              <div style="font-size:12px;font-weight:700;color:#5a7fa8;margin:10px 0 6px;">🔩 硬體缺口</div>
              {hw_cards}
              <div style="font-size:12px;font-weight:700;color:#a07040;margin:14px 0 6px;">💰 巨頭角力</div>
              {corp_cards}
            </div>'''
        except Exception as e:
            print(f"  ⚠ 季底banner讀取hw_corp_reference.json失敗（不影響信件其餘內容）：{e}")

    html = f'''<html><body style="font-family:'Segoe UI',sans-serif;max-width:620px;margin:auto;padding:0;background:#eceae6;color:#2c2a28;">
      <div style="background:#faf9f7;padding:24px 28px;">

        <!-- Header -->
        <div style="border-bottom:1px solid #d8d4ce;padding-bottom:16px;margin-bottom:20px;">
          <div style="font-size:20px;font-weight:800;color:#2c2a28;">📡 AI 產業動態</div>
          <div style="font-size:13px;color:#9e9890;margin-top:4px;">{DATE_STR}{"（週報）" if data.get("is_sunday") else ""} &nbsp;·&nbsp; 自動更新</div>
        </div>

        {weekly}
        {qbanner}
        {section_html(data["hw"], "#5a7fa8", "🔩", "硬體缺口")}
        {section_html(data["corp"],"#a07040", "💰", "巨頭角力")}
        {section_html(data["app"], "#4a8a6a", "🤖", "新興應用")}
        {_email_other_headlines(data)}

        <!-- Footer -->
        <div style="border-top:1px solid #d8d4ce;padding-top:16px;margin-top:8px;text-align:center;">
          {{footer_extra}}
          <div style="font-size:11px;color:#b0b0b0;margin-top:12px;">AI Tracker · 自動產生 · {DATE_STR}</div>
        </div>

      </div>
    </body></html>'''

    return html

def send_email(data):
    if DRY_RUN:
        print("  → DRY_RUN：不寄信")
        return
    user = os.environ.get('GMAIL_USER','').replace('\xa0','').replace(' ','').strip()
    pwd  = os.environ.get('GMAIL_APP_PASSWORD','').replace('\xa0','').replace(' ','').strip()

    # --pigeon-only：跳過 GitHub Secret 收件人，只送飛鴿名單
    if PIGEON_ONLY:
        secret_recipients = []
    else:
        secret_to = os.environ.get('NOTIFY_EMAIL', user).replace('\xa0','').replace(' ','').strip()
        secret_recipients = [a.strip() for a in secret_to.split(',') if a.strip()]

    # Extra recipients from email_config.json (exclude those already in secret)
    extra_recipients = []
    cfg_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'email_config.json')
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            if cfg.get('enabled', True):
                extra_recipients = [r.strip() for r in cfg.get('recipients', [])
                                if r.strip() and r.strip() not in secret_recipients]
            else:
                if PIGEON_ONLY:
                    print("  → 飛鴿推送已暫停（enabled=false），略過。"); return
                print("  → 公開收件人推送已暫停（enabled=false），僅發送 secret 收件人")
        except Exception:
            pass

    if not user or not pwd or (not secret_recipients and not extra_recipients):
        print("  → Email 未設定，略過。"); return

    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    html = build_email_html(data)

    footer_with = '<a href="https://resolutetinging.github.io/aitracker/ai_tracker_v6.html" style="display:inline-block;background:#5a7fa8;color:#fff;padding:10px 24px;border-radius:8px;font-size:13px;font-weight:700;text-decoration:none;">🔗 查看完整 Dashboard →</a>'

    subject = f'📡 AI Tracker {DATE_STR}{"（週報）" if data.get("is_sunday") else ""}'

    def do_send(recipients, include_dashboard):
        if not recipients: return
        body = html.replace('{footer_extra}', footer_with if include_dashboard else '')
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = user
        msg['To'] = ','.join(recipients)
        msg.attach(MIMEText(body, 'html', 'utf-8'))
        try:
            with smtplib.SMTP_SSL('smtp.gmail.com', 465) as s:
                s.login(user, pwd)
                s.send_message(msg)
            print(f"  → Email 已發送至 {', '.join(recipients)}")
        except Exception as e:
            print(f"  → Email 失敗：{e}")
    do_send(secret_recipients, include_dashboard=True)
    do_send(extra_recipients, include_dashboard=False)

# ══════════════════════════════════════════════════════════════════
#  6. NOTION
# ══════════════════════════════════════════════════════════════════
def push_notion(data):
    if DRY_RUN:
        print("  → DRY_RUN：不推送 Notion")
        return
    token = os.environ.get('NOTION_TOKEN')
    db_id = os.environ.get('NOTION_DB_ID')
    if not token or not db_id:
        print("  → Notion 未設定，略過。"); return

    def para(text):
        return {"object":"block","type":"paragraph",
                "paragraph":{"rich_text":[{"type":"text","text":{"content":text[:2000]}}]}}
    def h2(text):
        return {"object":"block","type":"heading_2",
                "heading_2":{"rich_text":[{"type":"text","text":{"content":text}}]}}

    def item_block(item):
        impact = item.get('impact') or ' → '.join(c['label'] for c in item.get('chain') or [])
        text = f"▸ {item['title']}\n{item['body']}" + (f"\n供應鏈影響：{impact}" if impact else "")
        if item.get('insight'):
            text += f"\n注意方向：{item['insight']}"
        return para(text)

    blocks = [
        h2("🔩 硬體缺口"),
        *[item_block(i) for i in data['hw']],
        h2("💰 巨頭角力"),
        *[item_block(i) for i in data['corp']],
        h2("🤖 新興應用"),
        *[item_block(i) for i in data['app']],
    ]
    if data.get('weekly_summary'):
        def bullet(text):
            return {"object":"block","type":"bulleted_list_item",
                    "bulleted_list_item":{"rich_text":[{"type":"text","text":{"content":text[:2000]}}]}}
        ws_lines = [l.strip() for l in data['weekly_summary'].split('\n') if l.strip()]
        blocks += [h2("📊 本週摘要")] + [bullet(l) for l in ws_lines]

    payload = {
        "parent":{"database_id":db_id},
        "properties":{
            "Name":{"title":[{"text":{"content":f'📡 AI 動態 {DATE_STR}{"（週報）" if data.get("is_sunday") else ""}'}}]},
            "Date":{"date":{"start":DATE_STR}}
        },
        "children":blocks
    }
    try:
        req = urllib.request.Request("https://api.notion.com/v1/pages",
            data=json.dumps(payload).encode(),
            headers={"Authorization":f"Bearer {token}","Content-Type":"application/json","Notion-Version":"2022-06-28"},
            method="POST")
        with urllib.request.urlopen(req) as res:
            print(f"  → Notion 頁面已建立：{json.loads(res.read())['id']}")
    except Exception as e:
        print(f"  → Notion 錯誤：{e}")

def write_dry_run_result(data, news_by_cat=None, note=''):
    """DRY_RUN：把當日 data、RUN_STATS、每則條目的原文素材寫到 DRY_RUN_DIR/result_YYYYMMDD_HHMM.json。
    失敗只印警告。回傳寫入路徑或 None。"""
    try:
        idx = _fa_index_materials(news_by_cat or {})
        per_item = []
        for sec in ('hw', 'corp', 'app'):
            for it in (data or {}).get(sec, []) or []:
                if not isinstance(it, dict):
                    continue
                mat = _material_for(it, idx)
                per_item.append({'section': sec, 'title': it.get('title'), 'rating': it.get('rating'),
                                 'source': it.get('source'), 'headline_only': bool(it.get('headline_only')),
                                 'desc_only': bool(it.get('desc_only')), 'material': mat})
        out = {'note': note, 'generated_at': datetime.now(TW).isoformat(), 'data': data,
               'run_stats': RUN_STATS, 'item_materials': per_item, 'news_by_cat': news_by_cat}
        os.makedirs(DRY_RUN_DIR, exist_ok=True)
        path = os.path.join(DRY_RUN_DIR, 'result_' + datetime.now(TW).strftime('%Y%m%d_%H%M') + '.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=2, default=str)
        print(f"  → DRY_RUN 結果已寫入 {path}")
        return path
    except Exception as e:
        print(f"  ⚠ DRY_RUN 結果寫入失敗：{e}")
        return None

# ══════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════
if __name__ == '__main__':
    print(f"🚀 開始更新 AI Tracker（{DATE_STR}）...")

    print("📋 筆記 Gist 快照備份...")
    snapshot_notes_backup()

    history = load_history()

    # ── 冪等保護：今日已有高品質資料，直接沿用（加 --force 強制重跑）──
    existing_today = next((h for h in history if h.get('date') == DATE_STR), None)
    if existing_today and not FORCE_REGEN and not DRY_RUN:
        all_items = existing_today.get('hw',[]) + existing_today.get('corp',[]) + existing_today.get('app',[])
        core_count = sum(1 for i in all_items if i.get('rating') == 'core')
        if core_count >= 2:
            print(f"  → 今日已有資料（{core_count} CORE），直接沿用既有內容寄送")
            print(f"  → 如需強制重新生成請加 --force 參數")
            print("📧 發送 Email（沿用）...")
            send_email(existing_today)
            print("📝 推送 Notion（沿用）...")
            push_notion(existing_today)
            print("✅ 完成！")
            sys.exit(0)

    recent_titles = get_recent_titles(history, days=3)
    recent_urls = get_recent_urls(history, days=3)
    recent_items = get_recent_items(history, days=3)
    print(f"  → 近三日標題 {len(recent_titles)} 條、來源網址 {len(recent_urls)} 條（NO-REPEAT 用）")

    print("📰 抓取新聞（含近日預過濾、分類分流）...")
    news_by_cat = fetch_news(recent_titles, recent_urls)  # {'hw':str,'corp':str,'app':str}
    news_combined = "\n\n".join(news_by_cat[c] for c in ['hw', 'corp', 'app'])
    total = len(news_combined.splitlines())
    print(f"  → 合計 {total} 行新聞摘要")

    hs_count = count_high_signal(news_combined)
    print(f"  → 高信號素材 {hs_count} 條（門檻：3）")
    if hs_count < 3 and not FORCE_REGEN:
        print("  → 素材不足，跳過 LLM 生成，存為空日（零捏造模式）")
        data = make_empty_day()
        history = upsert(history, data)
        save_history(history)
        print(f"  → data/history.json 已更新（空日）")
        try:
            RUN_STATS['llm_items'] = {'hw': 0, 'corp': 0, 'app': 0}
            RUN_STATS['llm_failed'] = {'hw': False, 'corp': False, 'app': False}
            RUN_STATS['llm_ratings'] = {c: {'core': 0, 'opp': 0, 'noise': 0} for c in ('hw', 'corp', 'app')}
            RUN_STATS['final'] = {c: {'core': 0, 'opp': 0, 'noise': 0} for c in ('hw', 'corp', 'app')}
            RUN_STATS['placeholders'] = 0
            save_run_stats(RUN_STATS)
            print("  → data/run_stats.json 已更新（空日）")
        except Exception as e:
            print(f"  ⚠ run_stats 寫入失敗（不影響主流程）：{e}")
        if DRY_RUN:
            write_dry_run_result(data, news_by_cat, note='empty_day')
        print("✅ 完成（空日）")
        sys.exit(0)

    # ── 一分類一次 LLM 呼叫，避開 Groq 免費額度 6000 TPM/分鐘 限流 ──
    # 每次呼叫間隔 65 秒；單一分類失敗（例外/限流）時 fallback 為空清單，
    # 不影響其他分類、不整體失敗（會自然走佔位卡邏輯）。
    print("🤖 呼叫 Groq API（hw→corp→app，一分類一次）...")
    data = {
        'date': DATE_STR, 'is_sunday': IS_SUNDAY,
        'hw': [], 'corp': [], 'app': [],
        'glossary_new': [], 'weekly_summary': None,
    }
    weekly_parts = []
    categories = ['hw', 'corp', 'app']
    for i, cat in enumerate(categories):
        try:
            _funnel_sent = []  # 11-25：只收集實際送出的條目供 source_funnel 記錄，不改變送出內容
            result = call_groq(make_prompt(news_by_cat[cat], cat, recent_titles, avoid_items=data.get('hw'),
                                           sent_out=_funnel_sent))
            try:
                for _e in _funnel_sent:
                    _funnel_add('sent', _snippet_source_key(_e))
                if cat == 'corp' and CORP_LAYER_BALANCE:
                    _sl = {}
                    for _e in _funnel_sent:
                        _k = _corp_layer(_e)
                        _sl[_k] = _sl.get(_k, 0) + 1
                    RUN_STATS.setdefault('corp_layers', {})['sent'] = _sl
            except Exception as _fe:
                print(f"  ⚠ source_funnel(sent) 記錄失敗（不影響資料生成）：{_fe}")
            result, _retry_st = retry_bucket_if_empty(cat, result, news_by_cat[cat], recent_titles,
                                                      avoid_items=data.get('hw'))
            RUN_STATS.setdefault('retry', {})[cat] = _retry_st
            data[cat] = result.get(cat, [])
            data['glossary_new'].extend(result.get('glossary_new') or [])
            if IS_SUNDAY and result.get('weekly_summary'):
                # 11-16：LLM 雙重跳脫的字面 \\n 轉成真換行
                _wp = normalize_weekly_part(result['weekly_summary'])
                if _wp:
                    weekly_parts.append(_wp)
            print(f"  → {cat} 完成，{len(data[cat])} 則")
            try:
                # 原始回傳數：在任何閘門之前記（含 LLM 自己給的佔位卡）
                RUN_STATS['llm_items'][cat] = len(data[cat])
                RUN_STATS['llm_failed'][cat] = False
                RUN_STATS.setdefault('llm_usage', {})[cat] = _GROQ_STATE.get('last_usage')
            except Exception as e:
                print(f"  ⚠ 漏斗統計收集失敗（LLM/{cat}，不影響資料生成）：{e}")
        except Exception as e:
            print(f"  ⚠ {cat} 分類呼叫失敗，fallback 為空清單（不影響其他分類）：{e}")
            data[cat] = []
            try:
                RUN_STATS['llm_items'][cat] = 0
                RUN_STATS['llm_failed'][cat] = True
            except Exception as e2:
                print(f"  ⚠ 漏斗統計收集失敗（LLM/{cat}，不影響資料生成）：{e2}")
        if i < len(categories) - 1:
            print("  → 避開 TPM 限流，休息 65 秒...")
            time.sleep(65)

    if IS_SUNDAY and weekly_parts:
        data['weekly_summary'] = '\n'.join(weekly_parts)

    # glossary_new 三次呼叫各自產生，依 term 去重（大小寫不分）；
    # 另排除 html 靜態詞彙表與 history 既有 glossary_new 已收錄的詞（事後過濾，不動 prompt）
    data['glossary_new'] = filter_new_glossary(data['glossary_new'], history, exclude_date=data.get('date'))

    print(f"  → 硬體 {len(data.get('hw',[]))} / 巨頭 {len(data.get('corp',[]))} / 應用 {len(data.get('app',[]))} 則")

    # 閘門管線執行前先採集 LLM 剛生成時的評級分佈，與稍後的 final 對照，
    # 用來分辨「模型自己判冷」vs「被閘門翻冷」（凍結期調參歸因用）
    try:
        llm_ratings = {}
        for section in ['hw', 'corp', 'app']:
            tally = {'core': 0, 'opp': 0, 'noise': 0}
            for item in data.get(section, []):
                rating = item.get('rating')
                if rating in tally:
                    tally[rating] += 1
            llm_ratings[section] = tally
        RUN_STATS['llm_ratings'] = llm_ratings
    except Exception as e:
        print(f"  ⚠ 漏斗統計收集失敗（llm_ratings，不影響資料生成）：{e}")

    # 12-07 A：GATE_REWRITE 開啟時，會就地刪改的閘門改成只記違規（判定模式），由 gate_rewrite 整卡重寫
    _GATE_REPORT['on'] = GATE_REWRITE
    RUN_STATS['dab'] = {'GIST_FIRST': GIST_FIRST, 'GATE_REWRITE': GATE_REWRITE,
                        'GATE_REWRITE_LLM_RECHECK': GATE_REWRITE_LLM_RECHECK,
                        'MATERIAL_TIER_FORMAT': MATERIAL_TIER_FORMAT}
    print("🏷 HEADLINE_ONLY 卡片（core 上限 opp）...")
    try:
        _run_gate('enforce_headline_only', enforce_headline_only, data, news_by_cat)
    except Exception as e:
        print(f"  ⚠ HEADLINE_ONLY 標記失敗（略過，不影響資料生成）：{e}")
    # validate_sources 會清空失效網址；先記下原 source，數字閘門／查核仍能找回原素材
    try:
        _MATERIAL_URLS.update(_fa_index_materials(news_by_cat).keys())
    except Exception as e:
        print(f"  ⚠ 素材網址集合建立失敗（不影響資料生成）：{e}")
    _ORIG_SOURCES.update({id(it): (it.get('source') if isinstance(it.get('source'), str) else '')
                          for sec in ('hw', 'corp', 'app')
                          for it in data.get(sec, []) if isinstance(it, dict)})
    print("🔗 驗證 source URL...")
    _run_gate('validate_sources', validate_sources, data)
    # 放在 validate_sources 之後：來源已失效（source 被清空）的卡不白抓、也不會只剩一行「僅摘要」
    if DEEPEN_THIN_CARDS or SOURCE_AUTHORITY_GATE:
        print("📖 補深薄卡（補抓全文重寫）／來源權威性查證...")
        _run_gate('deepen_thin_cards', deepen_thin_cards, data, news_by_cat)
    # 12-01：來源新鮮度閘門放在補深之後（換源後的來源也檢查）、LLM 查核之前（舊聞卡不浪費 Groq 呼叫）
    if STALE_SOURCE_DAYS > 0:
        print(f"🗓 來源新鮮度閘門（來源發布日距執行日 > {STALE_SOURCE_DAYS} 天移除）...")
        try:
            _run_gate('stale_source_gate', stale_source_gate, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 來源新鮮度閘門失敗（略過，不影響資料生成）：{e}")
    # 11-17 B：放在補深之後——補深成功的卡素材已換成全文，不標 desc_only
    print("🏷 DESC_ONLY 卡片（只有 RSS 描述，core 上限 opp、body 最多 2 句）...")
    try:
        _run_gate('enforce_desc_only', enforce_desc_only, data, news_by_cat)
    except Exception as e:
        print(f"  ⚠ DESC_ONLY 標記失敗（略過，不影響資料生成）：{e}")
    # 12-07 B：只有標題素材的卡不做卡，改放「其他標題」清單（之後的閘門與 LLM 呼叫都不再處理它們）
    if MATERIAL_TIER_FORMAT:
        print("📋 只有標題的卡改放「其他標題」清單...")
        try:
            _run_gate('tier_headline_list', move_headline_only_to_list, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 標題清單處理失敗（略過，保留舊流程清理）：{e}")
    print("🔢 數字閘門（title/body 數字一致且出自原文）...")
    try:
        _run_gate('numeric_gate', numeric_gate, data, news_by_cat)
    except Exception as e:
        print(f"  ⚠ 數字閘門失敗（略過，不影響資料生成）：{e}")
    print("📉 品質管線（降評低品質條目）...")
    _run_gate('remove_repeated_stories', remove_repeated_stories, data, recent_titles)
    _run_gate('downgrade_unsourced', downgrade_unsourced, data)
    print("🔍 body 品質檢核...")
    _run_gate('downgrade_low_quality', downgrade_low_quality, data)
    print("🔍 impact 品質檢核（換句話說偵測）...")
    _run_gate('downgrade_shallow_impact', downgrade_shallow_impact, data)
    print("🚨 幻覺 pattern 攔截...")
    _run_gate('downgrade_hallucination_patterns', downgrade_hallucination_patterns, data)
    _run_gate('downgrade_hallucinated', downgrade_hallucinated, data)
    print("🎯 HW 區跑偏偵測...")
    _run_gate('downgrade_hw_offtopic', downgrade_hw_offtopic, data)
    print("🔤 禁句 pattern 攔截...")
    _run_gate('downgrade_forbidden_phrases', downgrade_forbidden_phrases, data)
    print("🔁 跨條目重複偵測...")
    _run_gate('downgrade_cross_item_duplicates', downgrade_cross_item_duplicates, data)
    print("🔗 跨分類同網址重複移除...")
    _run_gate('remove_cross_item_url_duplicates', remove_cross_item_url_duplicates, data)
    _run_gate('strip_noise_impact', strip_noise_impact, data)
    print("🔎 body 聲明 LLM 驗證...")
    _run_gate('validate_body', validate_body, data, news_by_cat)
    print("🔗 supply chain 品質檢核...")
    _run_gate('fix_chains', fix_chains, data)
    print("🔎 impact 因果驗證...")
    _run_gate('validate_impact', validate_impact, data)
    print("🧠 語意去重/新鮮度檢核...")
    _run_gate('dedup_and_freshness_check', dedup_and_freshness_check, data, recent_items)
    print("🔍 主角矛盾偵測...")
    _run_gate('fix_protagonist_as_competitor', fix_protagonist_as_competitor, data)
    print("🧹 佔位卡攔截（真實卡存在時移除並存佔位卡）...")
    _run_gate('drop_stale_placeholders', drop_stale_placeholders, data)
    if FACT_CHECK_MODE != 'off':
        print(f"🧾 原文比對稽核（FACT_CHECK_MODE={FACT_CHECK_MODE}）...")
        try:
            _run_gate('fact_audit', fact_audit, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 原文比對稽核失敗（略過，不影響資料生成）：{e}")
    if LLM_FACT_CHECK:
        print("🕵 LLM 查核關卡（逐則對照原文）...")
        try:
            _run_gate('llm_fact_check', llm_fact_check, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ LLM 查核失敗（略過，不影響資料生成）：{e}")
        print("🔤 查核修正過的卡片重跑既有文字閘門...")
        try:
            _run_gate('recheck_fixed_items', recheck_fixed_items, data)
        except Exception as e:
            print(f"  ⚠ 查核後文字閘門失敗（略過，不影響資料生成）：{e}")
        print("🔢 數字閘門（查核修正後再跑一次）...")
        try:
            _run_gate('numeric_gate', numeric_gate, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 數字閘門失敗（略過，不影響資料生成）：{e}")
    # 11-24：放在所有會改寫內容的關卡（fix_chains／validate_impact 補 chain、LLM 查核 fix）之後，
    # 被清空的 chain 不會再被 fix_chains 補回；headline_only／desc_only 卡交給下面的 scrub_*
    if ENTITY_GATE:
        print("🏢 實體閘門（公司／組織／地點須出自原文、數字句範圍不得擴大）...")
        try:
            _run_gate('entity_gate', entity_gate, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 實體閘門失敗（略過，不影響資料生成）：{e}")
    if FUTURE_DATE_GATE:
        print("📅 未來日期閘門（晚於執行日的日期須有未來語氣）...")
        try:
            _run_gate('future_date_gate', future_date_gate, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 未來日期閘門失敗（略過，不影響資料生成）：{e}")
    # 12-07 D＋A：gist 程式檢查與缺欄判定（只記違規）→ 違規卡整卡重寫一次 → 重跑同一組閘門 → 仍違規降級或移除
    if GIST_FIRST or GATE_REWRITE:
        print("🧭 主旨／方向／程度檢查（gist）與缺欄判定...")
        try:
            _run_gate('gist_gate', gist_gate, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ gist 檢查失敗（略過，不影響資料生成）：{e}")
    if GATE_REWRITE:
        print("✍ 整卡重寫（違規卡依原文重寫一次，重寫後再過同一組閘門）...")
        try:
            _run_gate('gate_rewrite', gate_rewrite, data, news_by_cat, recent_titles, recent_items)
        except Exception as e:
            print(f"  ⚠ 整卡重寫流程失敗：{e}；仍有違規紀錄的卡改走舊就地模式（等同 main）")
            try:
                legacy_fallback_all(data, news_by_cat)
            except Exception as e2:
                print(f"  ⚠ 舊就地模式後備也失敗：{e2}；仍有 title／body 違規的卡移除")
                for _sec in ('hw', 'corp', 'app'):
                    _keep = [x for x in (data.get(_sec) or []) if not (
                        isinstance(x, dict) and any(v['field'] in ('title', 'body') for v in _viols(x)))]
                    data[_sec] = _keep or [make_placeholder_item(_sec)]
        _GATE_REPORT['on'] = False
    print("🏷 HEADLINE_ONLY 卡片決定性清理（impact／insight／chain 清空、body 1 句）...")
    try:
        _run_gate('scrub_headline_only', scrub_headline_only, data)
    except Exception as e:
        print(f"  ⚠ HEADLINE_ONLY 清理失敗（略過，不影響資料生成）：{e}")
    if MATERIAL_TIER_FORMAT:
        # 12-07 B：desc_only 卡固定格式（事件一句＋程式依主題產生的關注理由），取代清空分析欄
        print("🏷 DESC_ONLY 卡片固定格式（body 事件一句、impact／insight 依主題產生）...")
        try:
            _run_gate('tier_desc_format', apply_desc_only_format, data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ DESC_ONLY 固定格式失敗：{e}；改用舊清理")
            try:
                _run_gate('scrub_desc_only', scrub_desc_only, data)
            except Exception as e2:
                print(f"  ⚠ DESC_ONLY 清理失敗（略過，不影響資料生成）：{e2}")
    else:
        print("🏷 DESC_ONLY 卡片決定性清理（impact／insight／chain 清空、body 最多 2 句）...")
        try:
            _run_gate('scrub_desc_only', scrub_desc_only, data)
        except Exception as e:
            print(f"  ⚠ DESC_ONLY 清理失敗（略過，不影響資料生成）：{e}")
    if TITLE_ECHO_GATE:
        print("🪞 標題複述閘門（body 只重講標題的卡移除）...")
        try:
            _run_gate('title_echo_gate', drop_title_echo_cards, data)
        except Exception as e:
            print(f"  ⚠ 標題複述閘門失敗（略過，不影響資料生成）：{e}")
    # 12-07：補寫分析放在所有清空／閘門之後（其後只有背景補充、薄卡排序、週報數字檢查，皆不清 impact／insight）
    if ANALYSIS_FILL:
        print("✍ 補寫分析（缺 impact／insight 的 core／opp 卡，限用 title＋body 事實；不合格移除）...")
        try:
            _run_gate('analysis_fill', fill_missing_analysis, data)
        except Exception as e:
            print(f"  ⚠ 補寫分析失敗：{e}；後備掃描移除仍缺欄的 core／opp 卡（硬需求）")
            for _sec in ('hw', 'corp', 'app'):
                for x in (data.get(_sec) or []):
                    if isinstance(x, dict) and x.get('_af_topic_fallback') and x.get('rating') in ('core', 'opp') \
                            and not (str(x.get('impact') or '').strip() and str(x.get('insight') or '').strip()):
                        apply_topic_analysis(x)   # 12-07 B：可用主題模板的卡不移除
                _keep = [x for x in (data.get(_sec) or []) if not (
                    isinstance(x, dict) and not _is_placeholder(x) and x.get('rating') in ('core', 'opp')
                    and not (str(x.get('impact') or '').strip() and str(x.get('insight') or '').strip()))]
                data[_sec] = _keep or [make_placeholder_item(_sec)]
    # 11-30 C：放在所有會改寫 body 的閘門之後，背景句以最終 body 判斷是否重述
    if CONTEXT_ENRICH:
        print("🧭 背景補充（同主題近期相關動態）...")
        try:
            _run_gate('context_enrich', enrich_context, data, news_by_cat, history)
        except Exception as e:
            print(f"  ⚠ 背景補充失敗（略過，不影響資料生成）：{e}")
    # 11-30 D：各區塊內「僅摘要」卡排最後（隨補深擴大開關；DEEPEN_MAX_CARDS=0 時不排序）
    if _deepen_expanded():
        try:
            sort_thin_last(data)
        except Exception as e:
            print(f"  ⚠ 薄卡排序失敗（略過，不影響資料生成）：{e}")
    if data.get('weekly_summary'):
        print("🔢 週報數字出處檢查...")
        try:
            check_weekly_numbers(data, news_by_cat)
        except Exception as e:
            print(f"  ⚠ 週報數字檢查失敗（略過，不影響資料生成）：{e}")

    try:
        # 11-25：最終成卡數依來源網址網域（沿用 _snippet_source_key 的網域規則；無來源的佔位卡不計）
        for section in ['hw', 'corp', 'app']:
            for item in data.get(section, []):
                _u = (item.get('source') or '').strip() if isinstance(item, dict) else ''
                if _u.startswith('http'):
                    _funnel_add('final', _snippet_source_key('SOURCE_URL:' + _u))
    except Exception as e:
        print(f"  ⚠ source_funnel(final) 記錄失敗（不影響資料生成）：{e}")
    try:
        final = {}
        placeholders = 0
        for section in ['hw', 'corp', 'app']:
            items = data.get(section, [])
            tally = {'core': 0, 'opp': 0, 'noise': 0}
            for item in items:
                rating = item.get('rating')
                if rating in tally:
                    tally[rating] += 1
                if _is_placeholder(item):
                    placeholders += 1
            final[section] = tally
        RUN_STATS['final'] = final
        RUN_STATS['placeholders'] = placeholders
        save_run_stats(RUN_STATS)
        print("  → data/run_stats.json 已更新")
    except Exception as e:
        print(f"  ⚠ run_stats 寫入失敗（不影響主流程）：{e}")

    try:
        _strip_private_safe(data)   # 12-07：移除卡片私有欄位（違規紀錄等）、gist 精簡化，寫檔／寄信前
    except Exception as e:
        print(f"❌ 私有欄位無法清除，中止寫檔與寄信：{e}")
        sys.exit(1)
    data = _strip_bad_chars(data)
    if DRY_RUN:
        write_dry_run_result(data, news_by_cat)
        print("✅ 完成（DRY_RUN：未寫 data/、未寄信、未推 Notion）")
        sys.exit(0)
    history = upsert(history, data)
    save_history(history)
    print(f"  → data/history.json 已更新（共 {len(history)} 天）")

    print("📧 發送 Email...")
    send_email(data)
    print("📝 推送 Notion...")
    push_notion(data)
    print("✅ 完成！")
