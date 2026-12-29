"""半導體影響分數（SIS v0，12-23 階段 0／1）：純程式關鍵字規則，不呼叫 LLM。

用途（由 update_data.py 呼叫）：
  - 候選素材（標題＋RSS 描述）打分 → A／B／C 分級，SEMI_PRESELECT=1 時依此重排 hw／corp 桶。
  - 卡片打分只讀 title＋body，刻意不讀 impact／insight（那兩欄是 LLM 推論，會把無關新聞硬接到晶片供應鏈而誤加分）。
規則來源：規劃書 aitracker-semi-impact-plan-1221.md 第 1 節（12-21 回測原型 sis.py），12-24 依使用者決定追加：
  ①科技巨頭＋晶片實體＋合約／協議（deal／agreement／contract）至少判 B（零售促銷的 deal 除外）
  ②法案已通過（passed／approved／signed into law 等，限晶片／出口語境）算政策執法 3 分；剛提出、聽證、表態仍 1.5
  並修原型粗糙處：232 只在 232 條款語境命中；may 排除月份 May。
改任何一條都要重跑 tests/test_semi_impact.py（18 張已判定卡、40 則抽樣、12-22 基準批、12-24 規則對照）。
"""
import re

I = re.IGNORECASE

def P(*parts):
    return re.compile('|'.join(parts), I)

# ── 影響類型（命中即給基礎分；取最高一類為主類型，其餘只記標籤）──
TYPES = {
    # 政策地緣：已生效／執法（規則、清單、起訴、許可撤銷、關稅落地、補助撥付）
    'policy_enforce': (3, P(
        r'entity list', r'export (?:control|ban|restriction|licen[cs]e)s?\b.{0,40}(?:rule|takes? effect|tighten|expand|impose|revok|new)',
        r'(?:new|tighter|expanded|tightens?|expands?) export (?:control|rule|curb)',
        r'\bsmuggl', r'\bindict', r'\bcharged\b', r'\bguilty\b', r'\bsubpoena',
        r'\bbis\b.{0,30}(?:rule|add|list)', r'tariffs? on (?:chips?|semiconductor)',
        r'section 232', r'chips act (?:award|grant|funding)', r'(?:halt|pause|suspend)s? .{0,20}shipments',
        r'實體清單', r'出口管制.{0,10}(?:新規|生效|收緊|擴大)', r'走私', r'起訴', r'傳喚', r'暫停.{0,8}出貨',
        r'晶片關稅', r'232\s*(?:條款|條|調查|關稅)', r'第\s*232\s*條', r'補助.{0,6}(?:撥|核)', r'(?:收緊|擴大|新增|加嚴).{0,12}(?:出口管制|管制)',
        r'diversion', r'crackdown', r'chip controls', r'chip export', r'bill pass', r'passes? .{0,20}bill', r'法案.{0,4}通過', r'transship', r'轉運', r'違規', r'(?:block|ban)s? .{0,30}(?:export|shipment)', r'出口封鎖')),
    # 供給：產能、良率、交期、缺貨、材料、設備
    'supply': (3, P(
        r'\bcapacity\b', r'\bfab\b', r'\bfabs\b', r'\byield', r'lead time', r'shortage', r'sold out', r'allocation',
        r'wafer', r'\bcowos\b', r'\bsoic\b', r'substrate', r'\babf\b', r'photoresist', r'gallium', r'germanium',
        r'\bneon\b', r'rare earth', r'supply chain', r'供應鏈', r'\beuv\b', r'lithograph', r'\basml\b', r'equipment', r'\bosat\b',
        r'(?:dram|nand|memory|hbm) (?:price|supply|contract)', r'price (?:hike|increase)',
        r'產能', r'良率', r'交期', r'缺貨', r'短缺', r'晶圓', r'基板', r'光阻', r'稀土', r'設備', r'封測', r'漲價', r'擴產')),
    # 需求：大型買家 capex 指引、加速器訂單、記憶體／晶片合約、半導體公司財報與指引
    'demand': (3, P(
        r'capex', r'capital expenditure', r'capital spending', r'\bguidance\b', r'\bforecast\b.{0,30}(?:revenue|sales)',
        r'(?:revenue|sales|earnings).{0,40}(?:nvidia|tsmc|micron|sk ?hynix|samsung|amd|broadcom|intel|asml|marvell)',
        r'(?:nvidia|tsmc|micron|sk ?hynix|samsung|amd|broadcom|intel|asml|marvell).{0,40}(?:revenue|sales|earnings|quarter)',
        r'\border(?:s|ed)?\b.{0,30}(?:gpu|chip|accelerator|tpu|hbm)', r'(?:gpu|chip|accelerator|tpu|hbm)s?\b.{0,30}\border',
        r'supply (?:deal|agreement|contract)', r'long-term (?:agreement|contract)', r'(?:\d[\d,.]*\s*(?:k|million|thousand)?\s*)(?:gpus|accelerators)',
        r'資本支出', r'財測', r'指引', r'營收', r'訂單', r'供應(?:協議|合約)', r'長約', r'採購',
        r'(?:記憶體|晶片|HBM|DRAM).{0,8}合約', r'memory (?:deal|contract)')),
    # 技術路線：製程、先進封裝、HBM 世代、自研 ASIC、光通訊
    'tech': (2, P(
        r'\b(?:2|3|1\.4|1\.6)\s?nm\b', r'\ba1[46]\b', r'\b1[48]a\b', r'\bn2\b', r'gate-all-around', r'backside power',
        r'hybrid bond', r'advanced packag', r'chiplet', r'\bhbm\d', r'\bhbm\b', r'co-packaged', r'\bcpo\b', r'silicon photonic',
        r'glass substrate', r'custom (?:chip|asic|silicon)', r'\basic\b', r'\btpu\b', r'trainium', r'inferentia', r'\bmtia\b',
        r'in-house chip', r'own (?:ai )?chip', r'self-developed chip',
        r'製程', r'先進封裝', r'混合鍵合', r'自研晶片', r'自製晶片', r'矽光子', r'共同封裝')),
    # 產業結構：半導體相關併購、入股、商業模式改變
    'structure': (3, P(
        r'acqui(?:re|sition)s?.{0,60}(?:chip|semiconductor|foundry|memory|fab|packag)',
        r'(?:chip|semiconductor|foundry|memory|packag).{0,60}acqui(?:re|sition)',
        r'(?:stake|invest(?:s|ment)?) in (?:intel|tsmc|samsung|micron|sk ?hynix|globalfoundries|wolfspeed)',
        r'\bleas(?:e|ing) (?:model|gpus?|chips?)', r'revenue[- ]shar', r'ownership of .{0,20}servers',
        r'merger', r'spin[- ]?off',
        r'收購.{0,20}(?:晶片|半導體|封裝|記憶體)', r'入股', r'租賃模式', r'營收分成', r'分拆')),
}
# 政策表態（無規則／起訴）
POLICY_TALK = P(r'senator', r'lawmaker', r'congress(?:man|woman)?', r'hearing', r'testif', r'\bbill\b', r'proposed',
                r'議員', r'聽證', r'法案', r'作證', r'表態', r'呼籲')
# 資料中心選址／電力／租約（低影響，除非帶晶片數量或巨額 capex）
DC_SITE = P(r'data.?cent(?:er|re)', r'campus', r'\bmw\b', r'megawatt', r'\bgw\b', r'gigawatt', r'power plant', r'natural gas',
            r'utility', r'\blease\b', r'acres', r'zoning', r'grid',
            r'資料中心', r'電廠', r'天然氣', r'電網', r'租約', r'英畝', r'園區', r'兆瓦', r'吉瓦')
DC_CHIP_QTY = P(r'\d[\d,.]*\s*(?:k\b|thousand|million)?\s*(?:nvidia )?(?:gpus|accelerators|chips)',
                r'\$\s?\d{2,}(?:\.\d+)?\s*(?:b|bn|billion)', r'\d{2,}(?:\.\d+)?\s*億美元', r'\d+\s*(?:萬|千)\s*(?:顆|張)\s*(?:GPU|晶片)')
# 明確低影響
LOW = P(r'enterprise (?:adoption|deployment)', r'customer service', r'chatbot', r'\bapp\b', r'privacy', r'coppa',
        r'settlement', r'lawsuit over', r'healthcare', r'hospital', r'insurance', r'bank', r'retail', r'paper',
        r'researchers', r'study finds', r'quantum-resistant', r'encryption',
        r'導入', r'客服', r'隱私', r'和解', r'醫療', r'保險', r'銀行', r'論文', r'研究人員', r'加密')
# 核心節點實體（影響範圍跨環節的機率高）
CORE_ENT = P(r'\btsmc\b', r'samsung', r'sk ?hynix', r'micron', r'nvidia', r'\bamd\b', r'\bintel\b', r'\basml\b', r'broadcom',
             r'marvell', r'applied materials', r'lam research', r'tokyo electron', r'\bkla\b', r'globalfoundries', r'\bsmic\b',
             r'huawei', r'cxmt', r'ymtc', r'台積', r'三星', r'美光', r'海力士', r'輝達', r'英特爾', r'華為', r'中芯', r'長鑫')
HYPER = P(r'microsoft', r'google', r'alphabet', r'\bmeta\b', r'amazon', r'\baws\b', r'oracle', r'openai', r'anthropic', r'xai',
          r'coreweave', r'apple', r'微軟', r'谷歌', r'亞馬遜', r'甲骨文')
# 台灣供應鏈具名
TW = P(r'taiwan', r'\btsmc\b', r'\base\b', r'foxconn', r'hon hai', r'quanta', r'wistron', r'wiwynn', r'inventec', r'mediatek',
       r'\bumc\b', r'powerchip', r'nanya', r'unimicron', r'delta electronics', r'ubitus', r'gudeng', r'kinsus', r'alchip',
       r'global unichip', r'台灣', r'台積', r'日月光', r'鴻海', r'廣達', r'緯創', r'緯穎', r'英業達', r'聯發科', r'聯電',
       r'力積電', r'南亞科', r'欣興', r'台達', r'創意', r'世芯')
QUANT = P(r'\$\s?\d', r'\d[\d,.]*\s*(?:%|percent|billion|million|bn|wafers?|units|gpus)', r'\d[\d,.]*\s*(?:億|萬|兆|%)')
SPEC = P(r'\bcould\b', r'\bconsider', r'\bweighs?\b', r'\breportedly\b', r'\brumou?r', r'\bmulls?\b',
         r'analyst', r'opinion', r'可能', r'考慮', r'傳出', r'據傳', r'分析師')

# 12-24 修正原型粗糙處：may 只算助動詞。月份 May（大寫且後接日期數字，或前面是日期介系詞／時間詞）不算推測。
_MAY = re.compile(r'\bmay\b', I)
_MAY_MONTH_AFTER = re.compile(r'\s*\d')
_MAY_MONTH_BEFORE = re.compile(r'(?:\b(?:in|since|by|until|till|from|early|late|mid|before|after|through|during|'
                               r'last|next|this|of|on|between|and|to)|\d)[\s-]*$', I)


def _may_modal(t):
    for m in _MAY.finditer(t):
        w = m.group(0)
        if w == 'May' and (_MAY_MONTH_AFTER.match(t, m.end()) or _MAY_MONTH_BEFORE.search(t[max(0, m.start() - 20):m.start()])):
            continue  # 月份
        return True
    return False


# 12-24 使用者決定 ②：法案「已通過」狀態（passed／approved／signed into law 等）算政策執法 3 分；
# 剛提出、聽證、表態仍是 policy_talk 1.5。限晶片／半導體／出口管制語境，避免一般 AI 法案也拿 3 分。
LAW_PASSED = P(
    r'(?<!not )(?<!yet to )\b(?:passe[sd]|approved|approves|cleared|clears|adopted|enacted)\b.{0,60}\b(?:bill|act|package|measure|legislation|law)s?\b',
    r'\b(?:bill|act|package|measure|legislation)s?\b.{0,40}(?<!not )\b(?:passed|approved|cleared|enacted|becomes law)\b',
    r'signed into law', r'signs? .{0,30}into law',
    r'(?<![未沒])(?:通過|三讀|簽署|批准).{0,15}法案', r'法案.{0,8}(?<![未沒否])(?:通過|三讀|簽署生效|成為法律)')
LAW_TOPIC = P(r'chip', r'semiconductor', r'export', r'\bgpu', r'晶片', r'半導體', r'出口')
# 12-24 使用者決定 ①：科技巨頭與晶片商簽合約／協議（deal／agreement／contract＋巨頭名＋晶片實體）至少判 B。
DEAL = P(r'\bdeals?\b', r'agreements?', r'contracts?', r'\bpacts?\b', r'協議', r'合約', r'簽約', r'簽署')
CHIP_ENT = P(r'\bchips?\b', r'semiconductor', r'\bgpus?\b', r'\btpus?\b', r'\basics?\b', r'\bhbm', r'\bdram\b',
             r'memory', r'晶片', r'半導體', r'記憶體')
# 零售促銷的「deal」（折扣、Prime 特價）不是合約
RETAIL_DEAL = P(r'discount', r'\bsale\b', r'\d+\s*%\s*off', r'\$\s?\d[\d,.]*\s*off', r'prime', r'black friday', r'coupon',
                r'折扣', r'特價', r'優惠')

# 12-27 階段 2（三晚 DRY_RUN 後補強，使用者同意）：
# 排除（降 C）：只在「沒有政策／供需決策詞」時成立，排除詞刻意窄，避免誤傷出口管制、法案、大廠投資。
POLICY_DECISION = P(r'export (?:control|rule|curb|restriction|licen[cs]e)', r'entity list', r'\bbis\b', r'tariff', r'\bsanction',
                    r'chip security act', r'\bbill\b', r'legislation', r'\bcommerce department', r'\blicen[cs]', r'crackdown',
                    r'\bcongress', r'lawmaker', r'senator', r'testif', r'hearing', r'oversight', r'\bprobe\b', r'investigation',
                    r'出口管制', r'實體清單', r'關稅', r'法案', r'制裁', r'許可', r'議員', r'聽證', r'調查')
SUPPLY_DECISION = P(r'shortage', r'\bcapacity\b', r'price (?:hike|increase)', r'raises? prices', r'supply', r'\bfab\b', r'wafer',
                    r'缺貨', r'產能', r'漲價', r'供應')
# ① 消費級 GPU／顯卡的軟體面：玩家 mod、驅動、補丁、升頻／插幀
CONSUMER_GPU = P(r'\bmods?\b', r'upscal', r'frame generation', r'multi-frame', r'driver (?:update|release|bug)', r'game[- ]ready',
                 r'\bpatch(?:es|ed)?\b', r'\bfps\b', r'\bfsr\b', r'\bdlss\b', r'遊戲效能', r'驅動程式', r'升頻', r'插幀')
CONSUMER_HW = P(r'geforce', r'radeon', r'\brx\s?\d{3,4}', r'\brtx\s?\d{2,4}', r'\bgpus?\b', r'graphics cards?', r'顯卡', r'顯示卡')
# ② 單一走私／個案刑事事件（沒有政策或供需決策）
CRIME_CASE = P(r'\bsmuggl', r'走私', r'\barrest', r'\bindicted\b', r'\bsentenc', r'\bpleads? guilty', r'被捕', r'判刑')
# ③ 明確落後型報導：中國＋落後詞＋老製程／8 吋（新制裁或新規則才算事件）
LAGGING = P(r'\btrails?\b', r'\blags?\b', r'\blagging\b', r'\bbehind\b', r'落後')
CN = P(r'\bchin(?:a|ese)\b', r'中國')
OLD_NODE = P(r'\b8-?inch\b', r'8\s?吋', r'\b(?:90|65|55|45|40)\s?nm\b', r'成熟製程', r'legacy node')
NEW_ACTION = P(r'new rule', r'takes? effect', r'entity list', r'sanction', r'ban(?:s|ned)?\b', r'新規', r'制裁', r'實體清單')

# 補漏判（至少 B）：投資／資本支出、產能利用率、漲價
INVEST_VERB = P(r'\binvest(?:s|ing|ment)?\b', r'\bearmarks?\b', r'\bcapex\b', r'capital (?:expenditure|spending)', r'\bspend(?:s|ing)?\b',
                r'\bcommits?\b', r'\ballocat', r'投資', r'投入', r'資本支出', r'砸')
INVEST_AMT = P(r'\$\s?\d[\d,.]*\s*(?:b\b|bn\b|billion)', r'\d[\d,.]*\s*(?:billion|bn)\b', r'\d[\d,.]*\s*億\s*(?:美元|元|美金)?', r'\d[\d,.]*\s*兆')
INVEST_FAB = P(r'\bfabs?\b', r'\bplants?\b', r'factory', r'capacity', r'production', r'expansion', r'\bexpand', r'wafer', r'packaging',
               r'\bhbm', r'\bdram\b', r'\bnand\b', r'\bmemory\b', r'semiconductor', r'foundry', r'晶圓廠', r'廠房', r'產能', r'擴廠', r'擴產', r'半導體', r'封裝', r'記憶體')
INVEST_ENT = P(r'\btsmc\b', r'samsung', r'sk ?hynix', r'micron', r'\bintel\b', r'globalfoundries', r'\bumc\b', r'\bsmic\b', r'kioxia', r'cxmt', r'ymtc',
               r'powerchip', r'nanya', r'wolfspeed', r'台積', r'三星', r'美光', r'海力士', r'英特爾', r'聯電', r'中芯', r'力積電', r'南亞科')
UTIL = P(r'utili[sz]ation', r'稼動率', r'產能利用率')
UTIL_CTX = P(r'foundry', r'\bfabs?\b', r'wafer', r'semiconductor', r'\btsmc\b', r'\bumc\b', r'晶圓', r'代工', r'半導體', r'台積', r'聯電')
RAISE_PRICE = P(r'(?:raise|raises|raising|raised|hike|hikes|hiking|lift|lifts|boost|boosts)\s+(?:\w+\s+){0,2}prices?', r'price (?:hike|increase|rise)s?', r'漲價', r'調漲')
PRICE_CTX = P(r'foundry', r'wafer', r'\bdram\b', r'\bnand\b', r'\bhbm', r'memory', r'\btsmc\b', r'\bumc\b', r'samsung', r'sk ?hynix', r'micron',
              r'晶圓', r'代工', r'記憶體', r'晶片', r'台積', r'聯電', r'三星', r'美光', r'海力士')


# 12-29 正規化（結構性，取代逐條補特例）：英文複數／第三人稱 -s 去掉後的詞幹文字接在原文後面（換行隔開），
# 所有規則同時比對原文與詞幹文字——「chips export」會命中既有的 chip export，「controls」命中 control。
# 只會「多命中」不會「少命中」（原文仍在）；換行隔開，跨字元規則（.{0,40}）不會跨到另一份。
# 不處理動詞時態（will become law 與 becomes law 是不同字形），列為殘留，不逐條加特例。
_STEM_WORD = re.compile(r'\b([A-Za-z]{3,}?)(?<![sui])s\b')


def _stem(t):
    return _STEM_WORD.sub(r'\1', t)


def _augment(t):
    st = _stem(t)
    return t if st == t else t + '\n' + st


def _excluded(t, law):
    """回傳排除原因字串（或 ''）。已通過的法案不排除；有政策或供需決策詞也不排除。"""
    if law:
        return ''
    pol, sup = bool(POLICY_DECISION.search(t)), bool(SUPPLY_DECISION.search(t))
    if CONSUMER_GPU.search(t) and CONSUMER_HW.search(t) and not pol and not sup:
        return 'consumer_gpu'
    if CRIME_CASE.search(t) and not pol and not sup:
        return 'crime_case'
    if LAGGING.search(t) and CN.search(t) and OLD_NODE.search(t) and not NEW_ACTION.search(t):
        return 'lagging'
    return ''


def _floor_b(t):
    """回傳補漏判類型字串（或 ''）：投資／產能利用率／漲價，各自須有半導體脈絡。"""
    if INVEST_VERB.search(t) and INVEST_AMT.search(t) and INVEST_FAB.search(t) and INVEST_ENT.search(t):
        return 'invest'
    if UTIL.search(t) and UTIL_CTX.search(t):
        return 'utilization'
    if RAISE_PRICE.search(t) and PRICE_CTX.search(t):
        return 'price'
    return ''


def score(text):
    """回傳 (分數, 主類型, 標籤 dict)。text＝候選的標題＋描述，或卡片的標題＋body（不含 LLM 推論的 impact）。"""
    t = _augment(text or '')
    hits = {k: bool(p.search(t)) for k, (w, p) in TYPES.items()}
    base, main = 0.0, 'none'
    for k, (w, p) in TYPES.items():
        if hits[k] and w > base:
            base, main = float(w), k
    talk = bool(POLICY_TALK.search(t))
    dc = bool(DC_SITE.search(t))
    dcq = bool(DC_CHIP_QTY.search(t))
    low = bool(LOW.search(t))
    core = bool(CORE_ENT.search(t))
    hyper = bool(HYPER.search(t))
    tw = bool(TW.search(t))
    quant = bool(QUANT.search(t))
    spec = bool(SPEC.search(t)) or _may_modal(t)
    law = bool(LAW_PASSED.search(t)) and bool(LAW_TOPIC.search(t))
    # 政策只有表態沒有執法 → 降為 1
    if law and base <= 3:   # ② 法案已通過＝執法（3 分），不被下面的表態規則降級
        base, main = 3.0, 'policy_enforce'
    elif main == 'policy_enforce' and talk and not re.search(r'entity list|indict|charged|smuggl|實體清單|起訴|走私|生效', t, I):
        base, main = 1.5, 'policy_talk'
    elif main == 'none' and talk:
        base, main = 1.5, 'policy_talk'
    # 資料中心：沒有其他半導體類型、只有選址／電力／租約 → 0.5；帶晶片數量或巨額 → 2（需求訊號）
    if dc and main in ('none', 'demand') and not core:
        if dcq and (hyper or re.search(r'gpu|nvidia|accelerator|晶片', t, I)):
            base, main = 2.0, 'demand_dc'
        else:
            base, main = 0.5, 'dc_site'
    # 明確低影響主題且沒有半導體類型命中
    if main == 'none' and low:
        base, main = 0.0, 'low'
    # 選股／股價評論：不是產業事件
    if re.search(r'stock to (?:own|buy)|which .{0,30}stock|\bbuy,? sell\b|p/e\b|outperform|price target|股價|選股', t, I):
        base, main = 0.0, 'stock'
    # 研究論文／學術：最多 1.5（不是產業事件）
    if re.search(r'paper|researchers|study|論文|研究人員|框架', t, I) and main not in ('policy_enforce',):
        base = min(base, 1.0)
    excl = _excluded(t, law)
    if excl:
        base, main = 0.0, 'excluded_' + excl
    s = base
    if base >= 1:
        if core:
            s += 1
        elif hyper and main in ('demand', 'demand_dc', 'structure', 'tech'):
            s += 0.5
        if tw:
            s += 1
        if quant:
            s += 0.5
        if spec:
            s -= 0.5
    # 12-27 補漏判：投資／產能利用率／漲價至少 B（排除項與選股文不補）
    floor = '' if (excl or main == 'stock') else _floor_b(t)
    if floor and s < 2.5:
        s = 2.5
        if main in ('none', 'low', 'dc_site', 'policy_talk'):
            main = {'invest': 'demand', 'utilization': 'supply', 'price': 'supply'}[floor]
    # ① 巨頭＋晶片實體＋合約／協議 → 至少 B（不覆蓋選股文判定）
    if hyper and (core or CHIP_ENT.search(t)) and DEAL.search(t) and not RETAIL_DEAL.search(t) and main != 'stock' and not excl and s < 2.5:
        s = 2.5
        if main in ('none', 'low', 'dc_site'):
            main = 'demand'
    return s, main, {'core': core, 'hyper': hyper, 'tw': tw, 'quant': quant, 'spec': spec, 'dc': dc, 'low': low}


def band(s):
    if s >= 4:
        return 'A'   # 高影響：一定送 LLM、門檻內出卡
    if s >= 2.5:
        return 'B'   # 中影響：有名額才送
    return 'C'       # 低影響：不送（寧可留白）


BANDS = ('A', 'B', 'C')

# 歸屬規則（規劃書 2.2、使用者 12-21 同意）：供給、技術、出口管制（含表態）歸 hw；
# 需求（巨頭 capex、合約、財報、帶晶片數量的資料中心案）與產業結構（併購、商業模式）歸 corp。
# 主類型同分時依 TYPES 順序取第一個（例：「memory supply agreement」主類型會是 supply），
# 所以歸屬另看命中：政策 → hw；有命中需求或產業結構詞 → corp（合約、財報優先歸 corp）；其餘供給／技術 → hw。


def owner(text, main):
    """回傳 'hw'／'corp'／None（None＝不適用歸屬規則，例如 C 級雜訊）。"""
    if main in ('policy_enforce', 'policy_talk'):
        return 'hw'
    if main == 'demand_dc':
        return 'corp'
    t = text or ''
    if main in ('demand', 'structure') or TYPES['demand'][1].search(t) or TYPES['structure'][1].search(t):
        return 'corp' if main in ('supply', 'tech', 'demand', 'structure') else None
    if main in ('supply', 'tech'):
        return 'hw'
    return None


_LEAD_LABELS = re.compile(r'^(?:\[[^\]]+\]\s*)+')


CANDIDATE_BODY_CHARS = 400   # 12-29：全文條目評分納入內文開頭的字數上限


def candidate_text(entry):
    """候選素材條目 → 打分用文字：去掉開頭 [label]／[HEADLINE_ONLY] 標記。
    RSS 摘要條目＝標題＋描述（SOURCE_URL 之前的部分）；
    12-29 起已換成全文的條目（格式「標題 | SOURCE_URL:… — 內文」）＝標題＋內文前 CANDIDATE_BODY_CHARS 字，
    讓既有的選股、推測、法案已通過等規則看得到內文（使用者 12-29 同意，不新增關鍵字特例）。"""
    t = _LEAD_LABELS.sub('', entry or '')
    head, sep, rest = t.partition(' | SOURCE_URL:')
    if sep and ' — ' in rest:
        body = rest.split(' — ', 1)[1].strip()
        if body:
            return head + ' ' + body[:CANDIDATE_BODY_CHARS]
    return head


def card_text(item):
    """卡片 → 打分用文字：只取 title＋body（不讀 impact／insight）。"""
    if not isinstance(item, dict):
        return ''
    return f"{item.get('title') or ''} {item.get('body') or ''}"


def entry_key(entry):
    """同一篇文章在不同桶的識別鍵：SOURCE_URL，沒有就用整條字串。"""
    m = re.search(r'SOURCE_URL:(\S+)', entry or '')
    return m.group(1) if m else (entry or '')


def grade(text):
    """回傳 (分數, 分級, 主類型)。"""
    s, main, _ = score(text)
    return s, band(s), main


def _trust_rank(trust, entry):
    """可信度分組：0＝可信、1＝無法判定（None）、2＝不可信。trust 未給時全部視為可信（舊行為）。"""
    if trust is None:
        return 0
    try:
        ok = trust(entry_url(entry))
    except Exception:
        ok = None
    return 0 if ok is True else (2 if ok is False else 1)


def title_key(entry):
    """條目標題鍵（去標記、去描述與網址、小寫）：全文抓取換網址（GN 解碼）後仍對得回原排序。"""
    t = _LEAD_LABELS.sub('', entry or '')
    return 't:' + t.split(' | SOURCE_URL:', 1)[0].split(' — ', 1)[0].strip().lower()


def order_index(entries):
    """{entry_key: 位置, title_key: 位置}（同鍵取第一次出現），給 rank_buckets 的 base_order 用。"""
    out = {}
    for i, e in enumerate(entries or []):
        out.setdefault(entry_key(e), i)
        out.setdefault(title_key(e), i)
    return out


def entry_url(entry):
    m = re.search(r'SOURCE_URL:(\S+)', entry or '')
    return m.group(1) if m else ''


def _interleave(a, b):
    """a、b 為同一組索引的兩種排序；交錯合併（a 先），重複的只留第一次出現。"""
    out, seen = [], set()
    for k in range(max(len(a), len(b))):
        for lst in (a, b):
            if k < len(lst) and lst[k] not in seen:
                seen.add(lst[k])
                out.append(lst[k])
    return out


def rank_buckets(buckets, cats=('hw', 'corp'), trust=None, hard_cats=('hw', 'corp'), base_order=None):
    """依 SIS 重排 hw／corp 桶（app 不動）：A → B → 讓位 → C，同級維持原順序（穩定排序）。
    「讓位」＝A／B 條目同時在 hw 與 corp 兩桶，且依歸屬規則屬於另一桶 → 在本桶排到所有 A／B 之後、C 之前（不刪除）。
    12-29（使用者同意）：
      trust：可信度判定函式（url → True／False／None，由 update_data 傳入 deepen_thin_cards 用的 _source_authoritative，
        兩把尺同一個函式）。給了就先分組：可信 → 無法判定 → 不可信，組內再依下面規則排；不給＝舊行為。
      hard_cats：SIS 當硬排序的桶（A→B→讓位→C）。不在其中的桶（corp）保留原排序名額：
        組內「SIS 排序」與「原排序」交錯（SIS 先），至少一半名額照原排序（巨頭本業新聞不被 C 級整批排除）。
      base_order：{桶: {entry_key: 原排序位置}}；全文抓取後的第二次重排用，讓「原排序」指路由後的原始順序
        （全文抓取會把成功條目移到桶首、GN 解碼會換網址；查不到的條目排在有位置的之後、維持目前順序）。
    回傳 (新 buckets dict, 統計 dict)；不修改傳入的 buckets。"""
    out = {k: list(v) for k, v in buckets.items()}
    keys = {c: {entry_key(e) for e in buckets.get(c, [])} for c in ('hw', 'corp')}
    stats = {'yielded': {}, 'trust': {}}
    cache = {}
    for cat in cats:
        other = 'corp' if cat == 'hw' else 'hw'
        src = buckets.get(cat, [])
        tiers, groups = [], []
        yielded = 0
        for e in src:
            if e not in cache:
                txt = candidate_text(e)
                _, b, main = grade(txt)
                cache[e] = (b, owner(txt, main))
            b, own = cache[e]
            tier = BANDS.index(b) if b != 'C' else 3
            if b in ('A', 'B') and own == other and entry_key(e) in keys.get(other, ()):
                tier = 2
                yielded += 1
            tiers.append(tier)
            groups.append(_trust_rank(trust, e))
        n = len(src)
        bo = (base_order or {}).get(cat)
        if bo:
            orig_pos = [bo.get(entry_key(src[i]), bo.get(title_key(src[i]), 10 ** 6 + i)) for i in range(n)]
        else:
            orig_pos = list(range(n))
        order = []
        for g in (0, 1, 2):
            idx = [i for i in range(n) if groups[i] == g]
            sis = sorted(idx, key=lambda i: tiers[i])
            if cat in hard_cats:
                order += sis
            else:
                order += _interleave(sis, sorted(idx, key=lambda i: orig_pos[i]))
        out[cat] = [src[i] for i in order]
        stats['yielded'][cat] = yielded
        stats['trust'][cat] = {'T': groups.count(0), '?': groups.count(1), 'U': groups.count(2)}
    return out, stats


def rank_entries(entries, cat, trust=None, hard=True):
    """單一桶候選依 ① 排序（補抓用；不讓位）。回傳新 list。"""
    out, _ = rank_buckets({cat: list(entries)}, cats=(cat,), trust=trust, hard_cats=((cat,) if hard else ()))
    return out[cat]
