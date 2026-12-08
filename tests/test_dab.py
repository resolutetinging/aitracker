# -*- coding: utf-8 -*-
"""AI Tracker 品質重構（分支 quality-dab-1207）測試。

涵蓋：
- 12-08 素材完整度：TRUNC_TAIL_TRIM（截斷尾段＋殘詞判定）、PAYWALL_TEASER_GATE（付費牆預告句不算全文）
- D／A 代表案例：gist 方向檢查（TSMC 爭奪晶圓不判 down 違規）、交易進度標題（Samsung 洽談寫成收購判違規）
- 開關全設 0 時與 main 版 update_data.py 端到端輸出相同（假 RSS／假網頁／假 Groq，DRY_RUN）
- D＋A＋B 開、本次兩開關關時與上一個 commit c785da1 端到端相同（含全文 core 卡缺分析 → missing_analysis）

執行：python3 -m unittest tests.test_dab（或 python3 tests/test_dab.py）（不連網、不呼叫真 Groq、不寫 data/）。
"""
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, 'scripts', 'update_data.py')

ALL_OFF = {'GIST_FIRST': '0', 'GATE_REWRITE': '0', 'GATE_REWRITE_LLM_RECHECK': '0',
           'MATERIAL_TIER_FORMAT': '0', 'TRUNC_TAIL_TRIM': '0', 'PAYWALL_TEASER_GATE': '0'}

# ── 12-08 試跑實例 ──
META_URL = 'https://www.digitimes.com/news/a20261207PD229/meta-google-tpu-asic-capacity.html'
META_TITLE = 'Meta eyes dual-track Google TPU leases as buildout caps ASIC scale'
META_DESC200 = ('Meta is reportedly close to finalizing a computing-capacity lease with Crux AI, whose '
                'infrastructure is built with Google TPUs, while also preparing to sign a similarly sized '
                'agreement with Google Clo')
META_ORIG = META_DESC200 + 'ud, according to people familiar with the matter.'
META_CARD = {
    'title': 'Meta 近簽雙軌 Google TPU 計算容量租約', 'rating': 'opp', 'source': META_URL, 'desc_only': True,
    'body': 'Meta 正接近與 Crux AI 完成一項計算容量租約，該公司平台全部建置於 Google TPU 上。 '
            '同時 Meta 亦在籌備與 Google Clo 簽署規模相當的租約，以確保雙方在 AI 計算資源上的持續供應。',
    'impact': 'Meta 與 Crux AI 以及 Google Clo 的雙軌 TPU 計算容量租約若成行，將提升 Google TPU 的使用量 ↑。',
    'insight': '', 'chain': [],
    'gist': {'main': 'Meta 近簽雙軌 Google TPU 計算容量租約', 'dir': 'up', 'deg': '部分',
             'main_q': 'close to finalizing a computing-capacity lease with Crux AI', 'deg_q': '', 'cause_q': '',
             'who': 'Google TPU'},
}
INTEL_URL = 'https://www.digitimes.com/news/a20261207PD225/packaging-intel-foundry-chips-intel-silicon.html'
INTEL_TITLE = 'Intel Foundry expands EMIB, Foveros advanced packaging push'
INTEL_TEASER = ('As AI chips move toward larger, chiplet-based architectures, Intel Foundry is expanding its '
                'advanced packaging efforts through EMIB, Foveros, and Foveros Direct, while accelerating '
                'development of glass substrates and co-packaged optics (CPO).')
JENSEN_TEASER = ("Nvidia CEO Jensen Huang's December 1 testimony to US lawmakers centered overwhelmingly on China "
                 "and Singapore-based Megaspeed, while Taiwan, home to the company's core manufacturing supply "
                 "chain, came up only six times, a DIGITIMES analysis of the 253-page...")
DEEPSEEK_DESC = ('DeepSeek said it used technology subject to a secret deal between Nvidia and the Chinese '
                 'government to train a frontier LLM in 2024.')
SOLIDIGM_DESC = 'Decision reportedly results from SK Hynix’s failure to secure equipment export licenses for China'

TSMC_URL = 'https://www.datacenterdynamics.com/en/news/tsmc-wafers-fully-allocated-2027/'
TSMC_TITLE = 'TSMC says advanced wafers fully allocated as AI chip customers scramble for capacity'
TSMC_PARAS = [
    'TSMC said on Monday that its advanced-node wafer capacity is fully allocated through 2027, as AI chip '
    'customers scramble for capacity at the 3nm and 2nm nodes.',
    'The company told analysts that demand from Nvidia, AMD and custom ASIC designers continues to exceed '
    'supply, and that CoWoS packaging output will double again next year.',
    'Executives said the Arizona fab will begin volume production of N3 wafers in the second half of 2027, '
    'with a second phase planned for N2 later in the decade.',
    'Analysts at the briefing noted that wafer prices for leading nodes rose between 5 and 10 percent this '
    'year, and that customers have signed multi-year prepayment agreements to secure allocation.',
    'TSMC also said capital expenditure for 2026 would land at the high end of its guidance range of 40 to 42 '
    'billion US dollars, driven largely by advanced packaging and 2nm ramp costs at its Hsinchu and Kaohsiung sites.',
    'The company declined to comment on individual customers but said utilisation at mature nodes remained '
    'below 80 percent, reflecting weaker demand from consumer electronics and automotive segments this quarter.',
]
TSMC_FULL = ' '.join(TSMC_PARAS)

SAMSUNG_URL = 'https://techcrunch.com/2026/12/07/samsung-in-talks-to-acquire-flaktgroup/'
SAMSUNG_TITLE = 'Samsung is in talks to acquire FlaktGroup to expand data center cooling'
SAMSUNG_DESC = ('Samsung Electronics is in talks to acquire German data center cooling firm FlaktGroup for about '
                '1.5 billion euros, according to people familiar with the negotiations.')

SHORT_URL = 'https://www.example-news.com/2026/12/07/arm-licenses-new-ai-core/'
SHORT_TITLE = 'Arm licenses new AI core to three smartphone makers'
SHORT_FULL = ('Arm said on Monday it has licensed its new AI accelerator core to three smartphone makers. '
              'The core targets on-device inference for large language models. '
              'Arm did not name the licensees. Shipments are expected in phones next year. '
              'The company said the design delivers twice the performance per watt of its prior core. '
              'Arm shares rose 3 percent in New York trading after the announcement on Monday.')


def load_module(path, name, env=None):
    """以給定環境變數匯入 update_data.py（不執行 __main__）。"""
    old = dict(os.environ)
    os.environ.update(env or {})
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        os.environ.clear()
        os.environ.update(old)
    return mod


def main_script_path(tmp, ref='main'):
    """git show <ref>:scripts/update_data.py → tmp/scripts/update_data.py（預設 main）。"""
    os.makedirs(os.path.join(tmp, 'scripts'), exist_ok=True)
    p = os.path.join(tmp, 'scripts', 'update_data.py')
    src = subprocess.run(['git', '-C', ROOT, 'show', f'{ref}:scripts/update_data.py'],
                         check=True, capture_output=True).stdout
    with open(p, 'wb') as f:
        f.write(src)
    return p


M = None


def setUpModule():
    global M
    os.chdir(ROOT)
    M = load_module(SCRIPT, 'ud_new')


def _reset(mod):
    mod._TRUNC_STUBS.clear()
    mod._RSS_DESC.clear()
    mod._TEASER_URLS.clear()
    mod.RUN_STATS.pop('material_trim', None)
    mod._ORIG_SOURCES.clear()
    mod._GATE_REPORT['on'] = False
    mod.TRUNC_TAIL_TRIM = True
    mod.PAYWALL_TEASER_GATE = True


# ══════════════════════════════════════════════════════════════════
#  1. 截斷尾段（TRUNC_TAIL_TRIM）
# ══════════════════════════════════════════════════════════════════
class TruncTrimTests(unittest.TestCase):
    def setUp(self):
        _reset(M)

    def test_meta_google_clo_trimmed(self):
        self.assertEqual(len(META_DESC200), 200)
        new, stub = M.trim_truncated_tail(META_ORIG[:200], META_ORIG)
        self.assertNotIn('Clo', new.split()[-1])
        self.assertNotRegex(new, r'Google Clo\b')
        self.assertTrue(new.endswith('built with Google TPUs'), new)
        self.assertEqual(stub, 'Clo')

    def test_snippet_desc_records_stub_and_stats(self):
        out = M.trim_snippet_desc(META_ORIG, 200, META_URL, 'rss')
        self.assertNotIn('Google Clo', out)
        self.assertEqual(M._TRUNC_STUBS.get(M._norm_url(META_URL)), 'Clo')
        st = M.RUN_STATS['material_trim']
        self.assertEqual(st['truncated_trimmed'], 1)
        self.assertEqual(st['by_source'], {'rss': 1})
        self.assertEqual(st['stubs'], 1)

    def test_short_complete_desc_not_cut(self):
        for d in (DEEPSEEK_DESC, SOLIDIGM_DESC, 'Nvidia unveils Rubin Ultra GPU at GTC Paris'):
            self.assertEqual(M.trim_snippet_desc(d, 200, 'https://x.com/a', 'rss'), d[:200])
        self.assertNotIn('material_trim', M.RUN_STATS)
        self.assertEqual(M._TRUNC_STUBS, {})

    def test_cut_at_sentence_boundary_keeps_complete_sentences(self):
        orig = 'Nvidia reported record revenue of 57 billion dollars. ' * 3 + 'Data center sales rose sharply in'
        new, stub = M.trim_truncated_tail(orig[:150], orig)
        self.assertTrue(new.endswith('dollars.'), new)

    def test_cut_at_decimal_point_is_truncation(self):
        orig = 'Nvidia said data center revenue jumped. Gross margin rose 3.5% in the quarter, the company said.'
        cut = orig[:orig.index('3.') + 2]
        self.assertTrue(cut.endswith('rose 3.'))
        new, stub = M.trim_truncated_tail(cut, orig)
        self.assertEqual(new, 'Nvidia said data center revenue jumped.')
        self.assertNotIn('3', new)
        # 沒有前句時退回完整字詞，不留半個數字
        orig2 = 'Gross margin at the memory unit rose 3.5% in the quarter'
        new2, _ = M.trim_truncated_tail(orig2[:orig2.index('3.') + 2], orig2)
        self.assertNotRegex(new2, r'\d\.?$')
        # 完整句結尾的整數不受影響（原文下一字不是數字）
        orig3 = 'Shipments grew for a third straight quarter to reach 3. Analysts expect more'
        self.assertTrue(M.trim_truncated_tail(orig3[:orig3.index('3.') + 2], orig3)[0].endswith('reach 3.'))

    def test_ellipsis_teaser_trimmed_without_stub(self):
        new, stub = M.trim_truncated_tail(JENSEN_TEASER)
        self.assertNotIn('253-page', new)
        self.assertNotIn('...', new)
        self.assertEqual(stub, '')
        new2, _ = M.trim_truncated_tail('OpenAI released GPT-6 today. It is faster [&#8230;]')
        self.assertEqual(new2, 'OpenAI released GPT-6 today.')
        new3, _ = M.trim_truncated_tail('Samsung starts 2nm production in Taylor, Texas. […]')
        self.assertEqual(new3, 'Samsung starts 2nm production in Taylor, Texas.')

    def test_fulltext_cut_trimmed_to_sentence_end(self):
        long_text = (TSMC_FULL + ' ') * 2

        def fake_raw(url, mc, to):
            t = long_text[:mc]
            return t if len(t) > 80 else None
        with _patch(M, '_fetch_article_text_raw', fake_raw):
            text = M.fetch_article_text(TSMC_URL, max_chars=1100, title=TSMC_TITLE)
        self.assertIsNotNone(text)
        self.assertTrue(text.endswith('.'), text[-40:])
        self.assertTrue(long_text.startswith(text))
        self.assertGreater(len(text), 800)
        self.assertEqual(M.RUN_STATS['material_trim']['by_source'].get('fulltext'), 1)

    def test_flag_off_keeps_old_cut(self):
        M.TRUNC_TAIL_TRIM = False
        self.assertEqual(M.trim_snippet_desc(META_ORIG, 200, META_URL, 'rss'), META_DESC200)
        self.assertEqual(M._TRUNC_STUBS, {})


# ══════════════════════════════════════════════════════════════════
#  2. 殘詞判定 → A 整卡重寫
# ══════════════════════════════════════════════════════════════════
def _meta_nbc(desc):
    return {'hw': '', 'corp': f'[Semiconductor] {META_TITLE} — {desc} | SOURCE_URL:{META_URL}', 'app': ''}


class TruncStubGateTests(unittest.TestCase):
    def setUp(self):
        _reset(M)
        self.trimmed = M.trim_snippet_desc(META_ORIG, 200, META_URL, 'rss')

    def test_check_flags_body_and_impact(self):
        viols = M.trunc_stub_check(copy.deepcopy(META_CARD), self.trimmed)
        self.assertEqual(sorted(f for f, _, _ in viols), ['body', 'impact'])
        self.assertTrue(all('Clo' in r for _, _, r in viols))

    def test_no_stub_no_violation(self):
        card = copy.deepcopy(META_CARD)
        card['body'] = card['body'].replace('Google Clo', 'Google')
        card['impact'] = card['impact'].replace('Google Clo', 'Google')
        self.assertEqual(M.trunc_stub_check(card, self.trimmed), [])
        # 殘詞在素材裡是完整字詞時不算
        self.assertEqual(M.trunc_stub_check(copy.deepcopy(META_CARD), self.trimmed + ' Clo is a unit.'), [])
        # 「Cloud」不算含殘詞「Clo」
        card['body'] = '與 Google Cloud 簽約。'
        self.assertEqual(M.trunc_stub_check(card, self.trimmed), [])

    def test_flag_off_no_check(self):
        M.TRUNC_TAIL_TRIM = False
        self.assertEqual(M.trunc_stub_check(copy.deepcopy(META_CARD), self.trimmed), [])

    def test_gist_gate_records_trigger_violation(self):
        data = {'hw': [], 'corp': [copy.deepcopy(META_CARD)], 'app': []}
        M._GATE_REPORT['on'] = True
        M.gist_gate(data, _meta_nbc(self.trimmed))
        card = data['corp'][0]
        stubs = [v for v in M._viols(card) if v['gate'] == 'trunc_stub']
        self.assertEqual(sorted(v['field'] for v in stubs), ['body', 'impact'])
        eff = M._dab_effective_viols(card)   # desc_only 卡：分析欄違規忽略，body 留著
        self.assertTrue(any(v['gate'] == 'trunc_stub' and v['field'] == 'body' for v in eff))
        self.assertTrue(any(M._is_rewrite_trigger(v) for v in eff))
        self.assertEqual(M.RUN_STATS['material_trim']['trunc_stub_viol'], 1)
        # 全文卡只有 impact 含殘詞也整卡重寫（trunc_stub 不論欄位都是重寫觸發）
        self.assertTrue(M._is_rewrite_trigger({'gate': 'trunc_stub', 'field': 'impact'}))

    def test_gate_rewrite_sends_card_and_clears_stub(self):
        data = {'hw': [], 'corp': [copy.deepcopy(META_CARD)], 'app': []}
        nbc = _meta_nbc(self.trimmed)
        M._GATE_REPORT['on'] = True
        M.gist_gate(data, nbc)
        prompts = []

        def fake_rewrite(prompt, max_tokens):
            prompts.append(prompt)
            return [{'id': 1, 'gist': META_CARD['gist'], 'title': 'Meta 近簽雙軌 Google TPU 計算容量租約',
                     'body': 'Meta 據報導接近與 Crux AI 完成計算容量租約，Crux AI 的基礎設施建置於 Google TPU 上。',
                     'impact': '', 'insight': '', 'chain': []}]
        with _patch(M, '_call_groq_rewrite', fake_rewrite), _patch(M, 'validate_impact', lambda d: None), \
                _patch(M, 'GATE_REWRITE_LLM_RECHECK', False):
            st = M.gate_rewrite(data, nbc)
        self.assertEqual(len(prompts), 1)
        self.assertIn('Clo', prompts[0])          # 違規說明有點名殘詞
        self.assertIn('built with Google TPUs', prompts[0])
        self.assertNotIn('Google Clo |', prompts[0])
        self.assertEqual(st['rewritten'], 1)
        card = data['corp'][0]
        self.assertNotIn('Clo', card['body'] + card.get('impact', ''))
        self.assertEqual(st['reverted_legacy'], 0)

    def test_missing_analysis_recorded_with_flags_on_and_off(self):
        url = 'https://example.com/news/tsmc-capacity'
        full = 'TSMC said on Monday it will expand CoWoS capacity next year as AI demand stays strong. ' * 8
        nbc = {'hw': f'[Semi] TSMC expands CoWoS capacity | SOURCE_URL:{url} — {full}', 'corp': '', 'app': ''}
        for on in (True, False):
            _reset(M)
            M.TRUNC_TAIL_TRIM = M.PAYWALL_TEASER_GATE = on
            card = {'title': '台積電擴充 CoWoS 產能', 'rating': 'core', 'source': url,
                    'body': '台積電表示明年將擴充 CoWoS 產能。', 'impact': '', 'insight': '', 'chain': []}
            data = {'hw': [card], 'corp': [], 'app': []}
            M._GATE_REPORT['on'] = True
            M.gist_gate(data, nbc)
            got = sorted((v['gate'], v['field']) for v in M._viols(card))
            self.assertEqual(got, [('missing_analysis', 'impact'), ('missing_analysis', 'insight')], on)

    def test_non_reporting_stub_downgrades_core(self):
        data = {'hw': [], 'corp': [dict(copy.deepcopy(META_CARD), rating='core', desc_only=False)], 'app': []}
        M._GATE_REPORT['on'] = False
        st = M.gist_gate(data, _meta_nbc(self.trimmed))
        card = data['corp'][0]
        self.assertEqual(card['rating'], 'opp')
        self.assertEqual(M._viols(card), [])   # 非報告模式不記違規
        self.assertGreaterEqual(st['downgraded'], 1)

    def test_gn_alias_stub_follows_decoded_url(self):
        gn = 'https://news.google.com/rss/articles/CBMiXYZ?oc=5'
        M.trim_snippet_desc(META_ORIG, 200, gn, 'rss')
        entry = f'[gnews-hw] {META_TITLE} — {META_DESC200} | SOURCE_URL:{gn}'

        def fake_decode(url, state):
            state['attempted'] = state.get('attempted', 0) + 1
            return META_URL
        with _patch(M, 'gnews_decode_limited', fake_decode), \
                _patch(M, '_fetch_article_text_raw', lambda u, mc, to: None):
            M.enrich_with_full_text({'hw': [entry], 'corp': [], 'app': []}, max_fetch=2)
        self.assertEqual(M._TRUNC_STUBS.get(M._norm_url(META_URL)), 'Clo')


# ══════════════════════════════════════════════════════════════════
#  3. 付費牆預告句（PAYWALL_TEASER_GATE）
# ══════════════════════════════════════════════════════════════════
class PaywallTests(unittest.TestCase):
    def setUp(self):
        _reset(M)

    def test_digitimes_teaser_detected(self):
        self.assertTrue(M._is_paywall_teaser(INTEL_TEASER, INTEL_URL))
        self.assertEqual(len(INTEL_TITLE + ' |   — ' + INTEL_TEASER), 308)   # 12-08 試跑素材 308 字
        self.assertTrue(M._is_paywall_teaser(JENSEN_TEASER, 'https://www.digitimes.com/news/a20261207VL227/x.html'))

    def test_real_fulltext_not_teaser(self):
        self.assertEqual(M._is_paywall_teaser(TSMC_FULL[:1100], TSMC_URL), '')
        self.assertEqual(M._is_paywall_teaser(TSMC_FULL[:1100], INTEL_URL), '')   # 付費牆網域但有全文
        self.assertEqual(M._is_paywall_teaser(SHORT_FULL, SHORT_URL), '')         # 短但完整（6 句）

    def test_short_complete_four_sentences_not_teaser(self):
        t = ('Arm licensed a new AI core. It targets phones. Three makers signed. Shipments start next year.'
             ' The design doubles performance per watt.')
        self.assertLess(len(t), M.PAYWALL_TEASER_MAX_CHARS)
        self.assertEqual(M._is_paywall_teaser(t, SHORT_URL), '')

    def test_short_two_sentence_page_is_teaser(self):
        t = 'Persistent Systems is embedding specialized AI teams within organizations to speed adoption.'
        self.assertTrue(M._is_paywall_teaser(t + ' ' + t, 'https://www.somesite.com/x'))

    def _enrich(self, entry, raw_text):
        with _patch(M, '_fetch_article_text_raw', lambda u, mc, to: raw_text[:mc] if raw_text else None):
            out = M.enrich_with_full_text({'hw': [entry], 'corp': [], 'app': []}, max_fetch=3)
        nbc = {'hw': '\n\n'.join(out['hw']), 'corp': '', 'app': ''}
        return out['hw'][0], M._fa_index_materials(nbc)

    def test_fetch_returns_none_with_reason(self):
        with _patch(M, '_fetch_article_text_raw', lambda u, mc, to: INTEL_TEASER):
            self.assertIsNone(M.fetch_article_text(INTEL_URL, title=INTEL_TITLE))
        self.assertEqual(M._FETCH_STATE['last_reason'], 'paywall_teaser')
        self.assertEqual(M._FETCH_STATE['last_teaser'], INTEL_TEASER)

    def test_digitimes_entry_becomes_desc_only(self):
        entry = f'[Semiconductor] {INTEL_TITLE} — Intel Foundry is expanding EMIB and Foveros. | SOURCE_URL:{INTEL_URL}'
        e, idx = self._enrich(entry, INTEL_TEASER)
        self.assertIsNone(M._FULLTEXT_ENTRY_PAT.search(e))
        mat = idx[M._norm_url(INTEL_URL)]
        self.assertFalse(mat['full'])
        self.assertTrue(mat['desc_only'])
        self.assertEqual(mat['desc'], INTEL_TEASER)       # 預告句比 RSS 描述長 → 當描述
        st = M.RUN_STATS['material_trim']
        self.assertEqual(st['paywall_teaser_downgraded'], 1)
        self.assertEqual(st['paywall_items'][0]['teaser_len'], len(INTEL_TEASER))

    def test_digitimes_card_marked_desc_only(self):
        entry = f'[Semiconductor] {INTEL_TITLE} — Intel Foundry is expanding EMIB and Foveros. | SOURCE_URL:{INTEL_URL}'
        e, _ = self._enrich(entry, INTEL_TEASER)
        data = {'hw': [{'title': 'Intel Foundry 擴大先進封裝布局', 'rating': 'core', 'source': INTEL_URL,
                        'body': 'Intel Foundry 擴大 EMIB 與 Foveros 封裝。', 'impact': 'x', 'insight': 'y'}],
                'corp': [], 'app': []}
        M.enforce_desc_only(data, {'hw': e, 'corp': '', 'app': ''})
        self.assertTrue(data['hw'][0].get('desc_only'))
        self.assertEqual(data['hw'][0]['rating'], 'opp')

    def test_real_fulltext_entry_stays_full(self):
        entry = f'[CSP/CapEx] {TSMC_TITLE} — TSMC wafers fully allocated. | SOURCE_URL:{TSMC_URL}'
        e, idx = self._enrich(entry, (TSMC_FULL + ' ') * 2)
        self.assertIsNotNone(M._FULLTEXT_ENTRY_PAT.search(e))
        self.assertTrue(idx[M._norm_url(TSMC_URL)]['full'])

    def test_short_complete_fulltext_entry_stays_full(self):
        entry = f'[App/AI] {SHORT_TITLE} — Arm licensed a new AI core. | SOURCE_URL:{SHORT_URL}'
        e, idx = self._enrich(entry, SHORT_FULL)
        self.assertTrue(idx[M._norm_url(SHORT_URL)]['full'])
        self.assertIn(SHORT_FULL, e)

    def test_deepen_and_context_callers_skip_teaser_gate(self):
        reuters = 'https://www.reuters.com/technology/tsmc-sales-2026-12-07/'
        t = ('TSMC reported November revenue of NT$330 billion, up 28 percent from a year earlier, as AI demand '
             'stayed strong. The chipmaker said sales for the first eleven months rose 35 percent. Analysts said '
             'December would likely set a new record. TSMC shares rose 1.2 percent in Taipei. The company will '
             'report fourth-quarter results in January. It has guided for full-year growth in the mid-30 percent '
             'range in US dollar terms. Demand for advanced packaging remains tight, executives said earlier. '
             'Customers including Nvidia and AMD have booked capacity into 2027, according to the company.')
        self.assertTrue(500 < len(t) < 700)
        with _patch(M, '_fetch_article_text_raw', lambda u, mc, to: t[:mc]):
            self.assertEqual(M.fetch_article_text(reuters, max_chars=2500, title='TSMC November revenue',
                                                  paywall_check=False), t)
            self.assertIsNone(M.fetch_article_text(reuters, title='TSMC November revenue'))   # 主素材仍判預告
        src = open(SCRIPT, encoding='utf-8').read()
        calls = re.findall(r'fetch_article_text\([^\n]*max_chars=(?:2500|CONTEXT_WEB_CHARS)[^\n]*\)', src)
        self.assertEqual(len(calls), 4)
        self.assertTrue(all('paywall_check=False' in c for c in calls), calls)

    def test_teaser_desc_keeps_rss_desc(self):
        entry = (f'[Semiconductor] {INTEL_TITLE} — Intel targets 2027 for glass substrate volume production. '
                 f'| SOURCE_URL:{INTEL_URL}')
        e, idx = self._enrich(entry, INTEL_TEASER)
        mat = idx[M._norm_url(INTEL_URL)]
        self.assertTrue(mat['desc_only'])
        self.assertIn(INTEL_TEASER, mat['text'])
        self.assertIn('Intel targets 2027 for glass substrate volume production.', mat['text'])

    def test_flag_off_teaser_is_full(self):
        M.PAYWALL_TEASER_GATE = False
        M.TRUNC_TAIL_TRIM = False
        entry = f'[Semiconductor] {INTEL_TITLE} — Intel Foundry is expanding EMIB and Foveros. | SOURCE_URL:{INTEL_URL}'
        e, idx = self._enrich(entry, INTEL_TEASER)
        self.assertTrue(idx[M._norm_url(INTEL_URL)]['full'])


# ══════════════════════════════════════════════════════════════════
#  4. D／A 代表案例
# ══════════════════════════════════════════════════════════════════
class GistDealTests(unittest.TestCase):
    def setUp(self):
        _reset(M)

    def test_tsmc_scramble_not_down_violation(self):
        src = TSMC_TITLE + ' — ' + TSMC_FULL
        item = {'title': '台積電先進製程晶圓滿載至 2027 年，AI 晶片客戶爭奪晶圓', 'rating': 'core',
                'body': '台積電表示先進製程晶圓產能至 2027 年已全數分配。',
                'impact': 'AI 晶片客戶爭奪晶圓，取得先進製程產能的難度↑。',
                'chain': [{'label': 'AI 晶片客戶 取得產能難度↑', 'type': 'up'}],
                'gist': {'main': '台積電先進晶圓產能滿載', 'who': 'AI 晶片客戶', 'dir': 'down', 'deg': '部分',
                         'main_q': 'advanced-node wafer capacity is fully allocated through 2027',
                         'deg_q': '', 'cause_q': ''}}
        out, notes, ver = M.gist_check(item, src)
        self.assertTrue(ver['main_q'])
        self.assertEqual(out, [])
        self.assertTrue(any('只記錄不重寫' in n for n in notes), notes)

    def test_direction_violation_when_quote_supports(self):
        src = 'Micron said HBM output will fall sharply next quarter as it cuts production at its Hiroshima fab.'
        item = {'title': 'Micron 削減 HBM 產量', 'rating': 'core', 'body': 'Micron 削減 HBM 產量。',
                'impact': 'HBM 供應商出貨↑。',
                'gist': {'main': 'Micron 削減 HBM 產量', 'who': 'HBM 供應商', 'dir': 'down', 'deg': '部分',
                         'main_q': 'HBM output will fall sharply next quarter', 'deg_q': '', 'cause_q': ''}}
        out, _, _ = M.gist_check(item, src)
        self.assertTrue(any(f == 'impact' for f, _, _ in out))

    def test_samsung_talks_written_as_acquire_violates(self):
        item = {'title': 'Samsung 收購德國資料中心冷卻廠 FlaktGroup', 'body': 'x'}
        v = M.deal_stage_check(item, SAMSUNG_TITLE + ' — ' + SAMSUNG_DESC)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0][0], 'title')

    def test_samsung_hedged_title_ok(self):
        for t in ('Samsung 洽談收購德國資料中心冷卻廠 FlaktGroup', 'Samsung 傳擬收購 FlaktGroup'):
            self.assertEqual(M.deal_stage_check({'title': t, 'body': 'x'}, SAMSUNG_TITLE + ' — ' + SAMSUNG_DESC), [])

    def test_completed_deal_ok(self):
        src = 'Samsung Electronics has completed its acquisition of FlaktGroup for 1.5 billion euros.'
        self.assertEqual(M.deal_stage_check({'title': 'Samsung 收購 FlaktGroup', 'body': 'x'}, src), [])


# ══════════════════════════════════════════════════════════════════
#  5. 開關全關＝main（端到端：假 RSS、假網頁、假 Groq、DRY_RUN）
# ══════════════════════════════════════════════════════════════════
def _rss_item(title, link, desc):
    from email.utils import format_datetime
    from datetime import datetime, timezone, timedelta
    pub = format_datetime(datetime.now(timezone.utc) - timedelta(hours=2))
    esc = lambda s: s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return (f'<item><title>{esc(title)}</title><link>{esc(link)}</link>'
            f'<description>{esc(desc)}</description><pubDate>{pub}</pubDate></item>')


def _rss(items):
    return ('<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
            + ''.join(items) + '</channel></rss>')


def _page(paras, og=''):
    meta = f'<meta property="og:description" content="{og}">' if og else ''
    return ('<html><head><title>x</title>' + meta + '</head><body><article>'
            + ''.join(f'<p>{p}</p>' for p in paras) + '</article></body></html>')


def build_fixture():
    feeds = {
        'https://www.digitimes.com/rss/daily.xml': _rss([
            _rss_item(META_TITLE, META_URL, META_ORIG),
            _rss_item(INTEL_TITLE, INTEL_URL, 'Intel Foundry is expanding EMIB and Foveros packaging for AI chips.'),
            _rss_item('A Singapore cloud firm came up more than Nvidia chips in Jensen Huang grilling',
                      'https://www.digitimes.com/news/a20261207VL227/nvidia-jensen-huang-chips-ceo-digitimes.html',
                      JENSEN_TEASER),
        ]),
        'https://www.datacenterdynamics.com/en/rss/': _rss([
            _rss_item(TSMC_TITLE, TSMC_URL, 'TSMC said its advanced wafer capacity for AI chips is fully allocated '
                                            'through 2027 as Nvidia and AMD scramble for supply at 3nm and 2nm.'),
        ]),
        'https://techcrunch.com/category/artificial-intelligence/feed/': _rss([
            _rss_item(SAMSUNG_TITLE, SAMSUNG_URL, SAMSUNG_DESC),
            _rss_item("Nvidia's secret deal with Beijing regulators helped Chinese AI labs catch up",
                      'https://techcrunch.com/2026/12/07/nvidias-secret-deal/', DEEPSEEK_DESC),
            _rss_item(SHORT_TITLE + ' for AI', SHORT_URL, 'Arm licensed its new AI core to three smartphone makers.'),
        ]),
    }
    pages = {
        META_URL: _page([], og=META_DESC200 + 'ud.'),
        INTEL_URL: _page([], og=INTEL_TEASER),
        'https://www.digitimes.com/news/a20261207VL227/nvidia-jensen-huang-chips-ceo-digitimes.html':
            _page([], og=JENSEN_TEASER),
        TSMC_URL: _page(TSMC_PARAS),
        SAMSUNG_URL: _page([SAMSUNG_DESC + ' The deal would be Samsung largest since Harman in 2017, the people said.',
                            'Talks are ongoing and may not result in a transaction, they said, asking not to be '
                            'identified because the discussions are private.']),
        'https://techcrunch.com/2026/12/07/nvidias-secret-deal/': _page([DEEPSEEK_DESC]),
        SHORT_URL: _page([SHORT_FULL]),
    }
    return {'feeds': feeds, 'pages': pages}


RUNNER = r'''
import json, os, sys, runpy, io, re, time, urllib.request, urllib.error, types
fx = json.load(open(sys.argv[2], encoding='utf-8'))
class _Resp(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body.encode('utf-8')); self.status = 200; self._u = url
    def geturl(self): return self._u
    def __enter__(self): return self
    def __exit__(self, *a): self.close()
def fake_urlopen(req, timeout=None, *a, **k):
    url = req.full_url if hasattr(req, 'full_url') else str(req)
    if url in fx['feeds']: return _Resp(fx['feeds'][url], url)
    if url in fx['pages']: return _Resp(fx['pages'][url], url)
    raise urllib.error.URLError('blocked in test: ' + url[:80])
urllib.request.urlopen = fake_urlopen
time.sleep = lambda s: None
sys.modules['ddgs'] = None; sys.modules['duckduckgo_search'] = None

def fake_content(prompt):
    if 'TARGET CATEGORY (generate items for THIS category only)' in prompt:
        cat = re.search(r'"(hw|corp|app)":\[ITEMS\]', prompt).group(1)
        news = prompt.split('NEWS:\n', 1)[1].split('\n\nTARGET CATEGORY', 1)[0]
        items = []
        for e in news.split('\n\n'):
            m = re.search(r'SOURCE_URL:(\S+)', e)
            if not m or len(items) >= 3: continue
            t = re.sub(r'^(?:\[[^\]]+\]\s*)+', '', e).split(' — ', 1)[0].split(' | ', 1)[0]
            rest = e.split(' — ', 1)[1] if ' — ' in e else t
            rest = rest.split(' | SOURCE_URL:', 1)[0]
            tail = rest.strip()[-70:]
            it = {'gist': {'main': t[:30], 'main_q': rest.strip()[:40], 'deg_q': '', 'cause_q': '',
                                   'who': 'AI 晶片客戶', 'dir': 'up', 'deg': '部分'}} if '"gist":{' in prompt else {}
            items.append(dict(it, **{
                          'title': '測試卡：' + t[:40], 'layer': 'capacity_commitment',
                          'body': '報導指出 ' + t[:50] + '，原文提到：' + tail + '。',
                          'impact': '' if 'tsmc' in m.group(1) else 'AI 晶片客戶需求↑，上游供應鏈產能利用率↑。',
                          'rating': 'core',
                          'insight': '' if 'tsmc' in m.group(1) else '留意後續產能配置。', 'source_label': 'Test', 'source': m.group(1)}))
        if not items:
            items = [{'title': '本日無相關新聞', 'body': '今日該分類無足夠具體新聞素材可供分析。', 'rating': 'noise',
                      'impact': '', 'insight': '', 'source': '', 'source_label': ''}]
        return json.dumps({'date': '', 'is_sunday': False, cat: items, 'glossary_new': [], 'weekly_summary': None},
                          ensure_ascii=False)
    return '{"items": []}'

class _Comp:
    def create(self, **kw):
        prompt = '\n'.join(m.get('content', '') for m in kw.get('messages', []))
        msg = types.SimpleNamespace(content=fake_content(prompt))
        ch = types.SimpleNamespace(message=msg, finish_reason='stop')
        return types.SimpleNamespace(choices=[ch], usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1,
                                                                               total_tokens=2))
class FakeGroq:
    def __init__(self, *a, **k):
        self.chat = types.SimpleNamespace(completions=_Comp())
import groq
groq.Groq = FakeGroq
sys.argv = [sys.argv[1]]
runpy.run_path(sys.argv[0], run_name='__main__')
'''

# dab＝分支新增的開關紀錄（記錄 D＋A＋B 開關值，不是輸出內容；開關全關時只多這一個 key）
VOLATILE_STATS = ('generated_at', 'gnews_feed_times', 'date', 'dab')


def run_e2e(script, env_extra, workdir):
    """在 workdir（含 scripts/ 與 data/ 複本）以 DRY_RUN 跑完整管線，回傳結果 JSON。"""
    fx_path = os.path.join(workdir, 'fixture.json')
    with open(fx_path, 'w', encoding='utf-8') as f:
        json.dump(build_fixture(), f, ensure_ascii=False)
    runner = os.path.join(workdir, 'runner.py')
    with open(runner, 'w', encoding='utf-8') as f:
        f.write(RUNNER)
    out_dir = os.path.join(workdir, 'dry')
    env = dict(os.environ)
    for k in list(env):
        if k in ALL_OFF or k in ('GROQ_API_KEY', 'GMAIL_USER', 'NOTION_TOKEN'):
            env.pop(k)
    env.update({'DRY_RUN': '1', 'DRY_RUN_DIR': out_dir, 'GROQ_API_KEY': 'test-fake', 'PYTHONHASHSEED': '0'})
    env.update(env_extra)
    p = subprocess.run([sys.executable, runner, script, fx_path], cwd=workdir, env=env,
                       capture_output=True, text=True, timeout=600)
    files = sorted(os.listdir(out_dir)) if os.path.isdir(out_dir) else []
    if p.returncode != 0 or not files:
        raise AssertionError(f'e2e 失敗 rc={p.returncode}\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}')
    with open(os.path.join(out_dir, files[-1]), encoding='utf-8') as f:
        res = json.load(f)
    res['_log'] = p.stdout
    return res


def _workdir(base, name, script_src):
    w = os.path.join(base, name)
    os.makedirs(os.path.join(w, 'scripts'))
    shutil.copy(script_src, os.path.join(w, 'scripts', 'update_data.py'))
    shutil.copytree(os.path.join(ROOT, 'data'), os.path.join(w, 'data'))
    return w


def _strip_log(s):
    return re.sub(r'\d{4}-\d{2}-\d{2}T[\d:.+]+|result_\d+_\d+\.json|/[^\s\']*dab_e2e_[^\s\']*', '', s)


class EquivalenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='dab_e2e_')
        main_src = main_script_path(os.path.join(cls.tmp, 'main_src'))
        cls.main_res = run_e2e(os.path.join(_workdir(cls.tmp, 'main', main_src), 'scripts', 'update_data.py'),
                               ALL_OFF, os.path.join(cls.tmp, 'main'))
        cls.off_res = run_e2e(os.path.join(_workdir(cls.tmp, 'new_off', SCRIPT), 'scripts', 'update_data.py'),
                              ALL_OFF, os.path.join(cls.tmp, 'new_off'))
        cls.on_res = run_e2e(os.path.join(_workdir(cls.tmp, 'new_on', SCRIPT), 'scripts', 'update_data.py'),
                             {}, os.path.join(cls.tmp, 'new_on'))

        # D＋A＋B 開（預設）、本次兩個開關關 → 須等同上一個 commit c785da1（含 missing_analysis 情境）
        prev_src = main_script_path(os.path.join(cls.tmp, 'prev_src'), ref='c785da1')
        new_flags_off = {'TRUNC_TAIL_TRIM': '0', 'PAYWALL_TEASER_GATE': '0'}
        cls.prev_res = run_e2e(os.path.join(_workdir(cls.tmp, 'prev', prev_src), 'scripts', 'update_data.py'),
                               {}, os.path.join(cls.tmp, 'prev'))
        cls.dab_off_res = run_e2e(os.path.join(_workdir(cls.tmp, 'dab_off', SCRIPT), 'scripts', 'update_data.py'),
                                  new_flags_off, os.path.join(cls.tmp, 'dab_off'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_missing_analysis_scenario_present(self):
        items = (self.prev_res['run_stats'].get('gate_rewrite') or {}).get('items') or []
        self.assertTrue(any('missing_analysis' in ' '.join(it.get('before') or []) for it in items), items)

    def test_new_flags_off_identical_to_prev_commit(self):
        self.assertEqual(self.dab_off_res['data'], self.prev_res['data'])
        self.assertEqual(self.dab_off_res['news_by_cat'], self.prev_res['news_by_cat'])
        self.assertEqual(self.dab_off_res['item_materials'], self.prev_res['item_materials'])
        a = {k: v for k, v in self.dab_off_res['run_stats'].items() if k not in VOLATILE_STATS}
        b = {k: v for k, v in self.prev_res['run_stats'].items() if k not in VOLATILE_STATS}
        self.assertEqual(a, b)
        self.assertEqual(_strip_log(self.dab_off_res['_log']), _strip_log(self.prev_res['_log']))

    def test_fixture_exercises_cases(self):
        nbc = self.main_res['news_by_cat']
        allm = '\n\n'.join(nbc.values())
        self.assertIn('Google Clo |', allm)                      # main：截斷殘詞進素材
        self.assertIn(INTEL_TEASER, allm)
        self.assertRegex(allm, re.escape(INTEL_URL) + r' — ')     # main：預告句被當全文
        cards = [c for s in ('hw', 'corp', 'app') for c in self.main_res['data'][s]]
        self.assertGreaterEqual(len([c for c in cards if c.get('rating') != 'noise']), 3)

    def test_all_flags_off_data_identical_to_main(self):
        self.assertEqual(self.off_res['data'], self.main_res['data'])

    def test_all_flags_off_materials_identical_to_main(self):
        self.assertEqual(self.off_res['news_by_cat'], self.main_res['news_by_cat'])
        self.assertEqual(self.off_res['item_materials'], self.main_res['item_materials'])

    def test_all_flags_off_run_stats_identical_to_main(self):
        a = {k: copy.deepcopy(v) for k, v in self.off_res['run_stats'].items() if k not in VOLATILE_STATS}
        b = {k: v for k, v in self.main_res['run_stats'].items() if k not in VOLATILE_STATS}
        self.assertNotIn('material_trim', a)
        # 分支 12-07 補寫分析新增的計數欄（D＋A＋B commit 既有，非本次改動）：開關全關時恆為 0
        for k, v in a.items():
            if isinstance(v, dict) and 'topic_fallback' in v and k in b and 'topic_fallback' not in b[k]:
                self.assertEqual(v.pop('topic_fallback'), 0)
        self.assertEqual(a, b)

    def test_all_flags_off_log_identical_to_main(self):
        self.assertEqual(_strip_log(self.off_res['_log']), _strip_log(self.main_res['_log']))

    def test_flags_on_trims_and_downgrades(self):
        nbc = self.on_res['news_by_cat']
        allm = '\n\n'.join(nbc.values())
        self.assertNotIn('Google Clo', allm)
        self.assertIsNone(re.search(re.escape(INTEL_URL) + r' — ', allm))
        st = self.on_res['run_stats'].get('material_trim') or {}
        self.assertGreaterEqual(st.get('truncated_trimmed', 0), 1)
        self.assertGreaterEqual(st.get('paywall_teaser_downgraded', 0), 1)
        mats = {m['source']: m for m in self.on_res['item_materials'] if m.get('source')}
        if INTEL_URL in mats and mats[INTEL_URL]['material']:
            self.assertFalse(mats[INTEL_URL]['material']['full'])
        for c in (c for s in ('hw', 'corp', 'app') for c in self.on_res['data'][s]):
            for f in ('title', 'body', 'impact', 'insight'):
                self.assertNotRegex(str(c.get(f) or ''), r'Google Clo\b')
        # 真全文（TSMC）仍是全文
        self.assertRegex(allm, re.escape(TSMC_URL) + r' — ')


class _patch:
    """最小 monkeypatch：with _patch(mod, 'name', value): ..."""
    def __init__(self, mod, name, value):
        self.mod, self.name, self.value = mod, name, value

    def __enter__(self):
        self.old = getattr(self.mod, self.name)
        setattr(self.mod, self.name, self.value)
        return self.value

    def __exit__(self, *a):
        setattr(self.mod, self.name, self.old)


if __name__ == '__main__':
    unittest.main(verbosity=2)
