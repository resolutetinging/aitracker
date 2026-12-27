"""12-23 半導體影響選卡 階段 0／1 單元測試：不連網、不呼叫 Groq。
執行：python3 -m unittest discover -s tests -v
題庫 tests/fixtures/semi_impact_cases.json：
  cards18      12-16～21 上線卡 18 張（使用者筆記判定 符合／部分／不符），規劃書 1.4 表格
  sample40     12-20 候選 random.seed(7) 抽樣 40 則（規劃書 1.4 精確率／召回率抽查用的同一份）
  baseline1222 12-22 批（使用者說「還不錯」）hw／corp 卡與其原文候選
"""
import os, sys, json, copy, unittest, importlib
from collections import Counter
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
ud = importlib.import_module('update_data')
si = importlib.import_module('semi_impact')

FX = json.load(open(os.path.join(HERE, 'fixtures', 'semi_impact_cases.json'), encoding='utf-8'))


def _ab(b):
    return b in ('A', 'B')


def _entry(text, url, label='gnews-chip'):
    return f'[{label}] {text} | SOURCE_URL:{url}'


class TestCards18(unittest.TestCase):
    """規劃書 1.4 表格：符合 5 張判 A/B 4、部分 5 張判 4、不符 8 張判 2；逐張分級與回測原型一致。"""

    def test_each_card_band(self):
        for c in FX['cards18']:
            with self.subTest(title=c['title'][:30]):
                _, b, _ = si.grade(si.card_text(c))
                self.assertEqual(b, c['expected'])

    def test_table_counts(self):
        n, ab = Counter(), Counter()
        for c in FX['cards18']:
            n[c['verdict']] += 1
            if _ab(si.grade(si.card_text(c))[1]):
                ab[c['verdict']] += 1
        self.assertEqual(dict(n), {'符合': 5, '部分': 5, '不符': 8})
        self.assertEqual(dict(ab), {'符合': 4, '部分': 4, '不符': 2})

    def test_card_ignores_impact_insight(self):
        """卡片打分不讀 impact／insight（12-18 Google COPPA 卡 insight 硬接晶片供應鏈）。"""
        c = next(x for x in FX['cards18'] if 'Google' in x['title'] and x['date'] == '2026-12-18')
        it = dict(c, impact='AI 晶片供應鏈 台積電 產能 短缺 出口管制 實體清單', insight='Nvidia 營收 100 億美元')
        self.assertEqual(si.grade(si.card_text(it))[1], 'C')


class TestSample40(unittest.TestCase):
    """規劃書 1.4：40 則抽樣判 A/B 12 則；已知漏網（Micron 1000 億、regional cloud、STMicro）與誤判（設備選股文）固定。"""

    def test_each_band(self):
        for s in FX['sample40']:
            with self.subTest(i=s['i']):
                self.assertEqual(si.grade(s['text'])[1], s['expected'])

    def test_ab_total(self):
        self.assertEqual(sum(1 for s in FX['sample40'] if _ab(si.grade(s['text'])[1])), 12)

    def test_known_misses_and_false_positive(self):
        by = {s['i']: s for s in FX['sample40']}
        for i in (9, 31, 36):   # STMicro 光通訊、Nvidia regional cloud 條款、Micron 1000 億建廠（地方報導寫法）
            self.assertEqual(si.grade(by[i]['text'])[1], 'C', by[i]['text'][:60])
        self.assertEqual(si.grade(by[30]['text'])[1], 'B')   # 「3 AI Chip Equipment Stocks」選股文誤判 B

    def test_candidate_text_strips_labels(self):
        s = FX['sample40'][0]
        e = _entry(s['text'], 'https://example.com/x', label='CSP/CapEx') .replace('[CSP/CapEx]', '[CSP/CapEx] [HEADLINE_ONLY]')
        self.assertEqual(si.candidate_text(e), s['text'])


class TestBaseline1222(unittest.TestCase):
    """12-22 批（全文權威來源、出口管制、HBM 產能）不可被判 C、不可被排到 C 後面。"""

    def setUp(self):
        self.bl = FX['baseline1222']
        self.conflict = set(self.bl['known_conflict'])

    def test_cards_ab(self):
        for c in self.bl['cards']:
            if c['source'] in self.conflict:
                continue
            with self.subTest(title=c['title'][:30]):
                self.assertTrue(_ab(si.grade(si.card_text(c))[1]))

    def test_candidates_ab(self):
        for c in self.bl['candidates']:
            if c['source'] in self.conflict:
                continue
            with self.subTest(src=c['source'][:50]):
                self.assertTrue(_ab(si.grade(si.candidate_text(c['text']))[1]))

    def test_amazon_instinct_corp_c_app_carries(self):
        """Amazon–Instinct（AI 購物代理新創，非晶片商）：使用者 12-24 核准的規則①是「巨頭與晶片商簽合約至少 B」，
        這則沒有晶片實體 → corp 候選與卡片都判 C（非晶片合約）。同一則新聞 12-22 在 app 區也有卡
        （history.json 12-22 app[0]「Instinct AI 代理人整合 Amazon 商品清單」），app 區不套 SIS，由 app 承接、不會消失。"""
        c = next(x for x in self.bl['candidates'] if x['source'] in self.conflict)
        self.assertEqual(si.grade(si.candidate_text(c['text']))[1], 'C')
        card = next(x for x in self.bl['cards'] if x['source'] in self.conflict)
        self.assertEqual(si.grade(si.card_text(card))[1], 'C')
        # app 桶不受重排影響（rank_buckets 只動 hw／corp）
        b = {'hw': [], 'corp': [c['text']], 'app': [c['text']]}
        self.assertEqual(si.rank_buckets(b)[0]['app'], [c['text']])

    def test_rank_keeps_baseline_ahead_of_c(self):
        """corp 桶：12-22 基準候選混在 30 則 C 之後，重排後全部排在所有 C 之前。"""
        cs = [_entry(s['text'], f'https://c.example/{s["i"]}') for s in FX['sample40'] if s['expected'] == 'C']
        base = [c['text'] for c in self.bl['candidates'] if c['source'] not in self.conflict]
        buckets = {'hw': [], 'corp': cs + base, 'app': []}
        new, _ = si.rank_buckets(buckets)
        pos = {e: i for i, e in enumerate(new['corp'])}
        first_c = min(pos[e] for e in cs)
        for e in base:
            self.assertLess(pos[e], first_c)


class TestUserRules1224(unittest.TestCase):
    """使用者 12-24 決定：①巨頭＋晶片實體＋合約／協議至少 B ②法案已通過＝執法 3 分；另修原型 232、May 兩個粗糙處。"""

    def b(self, t):
        return si.grade(t)[1]

    def test_rule1_bigtech_chip_deal_at_least_b(self):
        for t in ('OpenAI inks contract with Cerebras for AI chips',
                  'Meta signs agreement with AMD for MI450 GPUs',
                  'Google signs multibillion-dollar TPU supply deal with Broadcom',
                  'Microsoft 與 Intel 簽署長期供應協議，採用 EMIB 封裝'):
            with self.subTest(t=t):
                self.assertTrue(_ab(self.b(t)))

    def test_rule1_needs_chip_entity_and_not_retail(self):
        self.assertEqual(self.b('Amazon strikes AI shopping deal with Instinct'), 'C')   # 無晶片實體
        self.assertEqual(self.b('Mini PC with Intel chip gets $260 discount in Amazon Prime deal'), 'C')  # 零售促銷
        self.assertEqual(self.b('Microsoft signs cloud deal with a bank'), 'C')   # 無晶片實體

    def test_rule2_law_passed_is_enforce(self):
        for t in ('House passes CHIPS export control bill',
                  'U.S. Senate passes overnight chip export control package targeting China',
                  'President signs chip export bill into law',
                  '美國參議院通過晶片出口管制法案'):
            with self.subTest(t=t):
                s, b, main = si.grade(t)
                self.assertEqual(main, 'policy_enforce')
                self.assertGreaterEqual(s, 3)

    def test_rule2_introduced_hearing_talk_still_low(self):
        for t in ('Senators introduce bill to ban chip exports',
                  'Lawmakers hold hearing on chip export bill',
                  'Chip export bill has not passed yet',
                  '議員提出晶片出口管制法案',
                  '晶片出口管制法案未通過'):
            with self.subTest(t=t):
                s, b, main = si.grade(t)
                self.assertEqual(main, 'policy_talk')
                self.assertEqual(s, 1.5)

    def test_232_only_in_section_context(self):
        self.assertEqual(si.grade('AI chip loans hit $232 billion')[1], 'C')
        self.assertEqual(si.grade('Section 232 tariffs on chips')[2], 'policy_enforce')
        self.assertEqual(si.grade('美國啟動 232 條款晶片調查')[2], 'policy_enforce')

    def test_may_month_not_speculative(self):
        modal = si.score('Micron may raise DRAM prices')
        self.assertTrue(modal[2]['spec'])
        for t in ('Micron raised DRAM prices in May 2026', 'May 5: Micron raised DRAM prices',
                  'Micron DRAM prices up since May'):
            with self.subTest(t=t):
                self.assertFalse(si.score(t)[2]['spec'])


class TestRankAndOwnership(unittest.TestCase):
    SUP = _entry('Japan chip materials suppliers boost capacity for AI packaging — substrate capacity tenfold',
                 'https://x.example/supply')
    DEM = _entry('Apple signs $8.5 billion memory supply agreement with Micron', 'https://x.example/demand')
    POL = _entry('US adds Ubitus to Entity List over Nvidia chip smuggling', 'https://x.example/policy')
    C1 = _entry('Pocket says it has sold 600K devices', 'https://x.example/c1')
    C2 = _entry('Gaming PC stuffed inside an air conditioning unit', 'https://x.example/c2')

    def test_bands_of_probes(self):
        def own(e):
            t = si.candidate_text(e)
            return si.owner(t, si.grade(t)[2])
        self.assertEqual(si.grade(si.candidate_text(self.POL))[2], 'policy_enforce')
        # 「memory supply agreement」主類型是 supply（同分取先），但合約歸 corp
        self.assertEqual(si.grade(si.candidate_text(self.DEM))[2], 'supply')
        self.assertEqual((own(self.SUP), own(self.DEM), own(self.POL)), ('hw', 'corp', 'hw'))
        self.assertIsNone(own(self.C1))
        for e in (self.SUP, self.DEM, self.POL):
            self.assertTrue(_ab(si.grade(si.candidate_text(e))[1]))
        for e in (self.C1, self.C2):
            self.assertEqual(si.grade(si.candidate_text(e))[1], 'C')

    def test_ownership_yields_in_other_bucket(self):
        b = {'hw': [self.C1, self.DEM, self.SUP, self.POL], 'corp': [self.C2, self.SUP, self.POL, self.DEM], 'app': [self.C1]}
        new, st = si.rank_buckets(b)
        # hw：DEM（需求，歸 corp）讓位到 A/B 之後、C 之前
        self.assertEqual(new['hw'][-2:], [self.DEM, self.C1])
        self.assertEqual(set(new['hw'][:2]), {self.SUP, self.POL})
        # corp：SUP、POL（供給／出口管制，歸 hw）讓位
        self.assertEqual(new['corp'][0], self.DEM)
        self.assertEqual(new['corp'][1:3], [self.SUP, self.POL])
        self.assertEqual(new['corp'][3], self.C2)
        self.assertEqual(st['yielded'], {'hw': 1, 'corp': 2})
        self.assertEqual(new['app'], [self.C1])

    def test_no_yield_when_only_in_one_bucket(self):
        """歸屬 hw 的條目只進了 corp 桶：hw 不會選到它，corp 照分級排，不讓位。"""
        b = {'hw': [], 'corp': [self.C2, self.SUP], 'app': []}
        new, st = si.rank_buckets(b)
        self.assertEqual(new['corp'], [self.SUP, self.C2])
        self.assertEqual(st['yielded']['corp'], 0)

    def test_nothing_deleted_and_stable_within_band(self):
        cs = [_entry(s['text'], f'https://c.example/{s["i"]}') for s in FX['sample40']]
        for cat in ('hw', 'corp'):  # 只放一桶（不觸發讓位），檢查 A→B→C 與同級原順序
            b = {'hw': [], 'corp': [], 'app': list(cs)}
            b[cat] = list(cs) if cat == 'hw' else list(reversed(cs))
            orig = copy.deepcopy(b)
            new, _ = si.rank_buckets(b)
            self.assertEqual(b, orig)  # 不改傳入物件
            self.assertEqual(Counter(new[cat]), Counter(orig[cat]))  # 不刪不增
            bands = [si.grade(si.candidate_text(e))[1] for e in new[cat]]
            self.assertEqual(bands, sorted(bands))  # A→B→C
            for band in 'ABC':
                self.assertEqual([e for e in new[cat] if si.grade(si.candidate_text(e))[1] == band],
                                 [e for e in orig[cat] if si.grade(si.candidate_text(e))[1] == band])
            self.assertEqual(new['app'], orig['app'])


class TestSwitches(unittest.TestCase):
    def setUp(self):
        ud.RUN_STATS.pop('semi_impact', None)
        self.cs = [_entry(s['text'], f'https://c.example/{s["i"]}') for s in FX['sample40']]

    def tearDown(self):
        ud.RUN_STATS.pop('semi_impact', None)

    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('SEMI_PRESELECT', None)
            os.environ.pop('SEMI_SCORE_LOG', None)
            m = importlib.reload(importlib.import_module('update_data'))
            self.assertFalse(m.SEMI_PRESELECT)
            self.assertTrue(m.SEMI_SCORE_LOG)
        importlib.reload(ud)

    def test_preselect_off_is_identity(self):
        b = {'hw': list(self.cs), 'corp': list(reversed(self.cs)), 'app': list(self.cs)}
        orig = copy.deepcopy(b)
        with mock.patch.object(ud, 'SEMI_PRESELECT', False):
            out = ud.rank_by_semi_impact(b)
        self.assertIs(out, b)
        self.assertEqual(out, orig)
        self.assertNotIn('yielded', ud.RUN_STATS.get('semi_impact', {}))

    def test_preselect_on_reorders_hw_corp_only(self):
        b = {'hw': list(self.cs), 'corp': list(self.cs), 'app': list(self.cs)}
        with mock.patch.object(ud, 'SEMI_PRESELECT', True):
            out = ud.rank_by_semi_impact(b)
        self.assertNotEqual(out['hw'], self.cs)
        self.assertEqual(out['app'], self.cs)
        self.assertIn('yielded', ud.RUN_STATS['semi_impact'])

    def test_preselect_failure_falls_back(self):
        b = {'hw': list(self.cs), 'corp': [], 'app': []}
        with mock.patch.object(ud, 'SEMI_PRESELECT', True), \
                mock.patch.object(ud._semi, 'rank_buckets', side_effect=RuntimeError('boom')):
            out = ud.rank_by_semi_impact(b)
        self.assertIs(out, b)

    def test_log_candidates_and_sent(self):
        with mock.patch.object(ud, 'SEMI_SCORE_LOG', True):
            ud.semi_log_entries('candidates', 'hw', self.cs)
            ud.semi_log_entries('sent', 'corp', self.cs)
            ud.semi_log_entries('sent', 'app', self.cs)
        st = ud.RUN_STATS['semi_impact']
        self.assertEqual(st['candidates']['hw'], {'A': 8, 'B': 4, 'C': 28})
        self.assertEqual(st['sent']['corp'], {'A': 8, 'B': 4, 'C': 28})
        self.assertEqual(len(st['sent_detail']['corp']), ud.SEMI_DETAIL_MAX)
        self.assertNotIn('app', st['sent_detail'])
        self.assertEqual(st['version'], 'sis-v0')

    def test_log_off_writes_nothing(self):
        with mock.patch.object(ud, 'SEMI_SCORE_LOG', False):
            ud.semi_log_entries('candidates', 'hw', self.cs)
            ud.semi_log_final({'hw': [{'title': 't', 'body': 'b', 'rating': 'core'}], 'corp': [], 'app': []})
        self.assertNotIn('semi_impact', ud.RUN_STATS)

    def test_log_final(self):
        cards = FX['cards18']
        data = {'hw': [dict(c, rating='core') for c in cards if c['sec'] == 'hw'],
                'corp': [dict(c, rating='opp') for c in cards if c['sec'] == 'corp'],
                'app': [{'title': '今日無相關應用新聞', 'body': '', 'rating': 'noise'}]}
        data['corp'].append({'title': 'x', 'body': 'y', 'rating': 'noise'})
        with mock.patch.object(ud, 'SEMI_SCORE_LOG', True):
            ud.semi_log_final(data)
        fin = ud.RUN_STATS['semi_impact']['final']
        exp_hw = Counter(c['expected'] for c in cards if c['sec'] == 'hw')
        exp_corp = Counter(c['expected'] for c in cards if c['sec'] == 'corp')
        self.assertEqual({k: fin['hw'][k] for k in 'ABC'}, {k: exp_hw.get(k, 0) for k in 'ABC'})
        self.assertEqual({k: fin['corp'][k] for k in 'ABC'}, {k: exp_corp.get(k, 0) for k in 'ABC'})
        self.assertEqual(fin['corp']['noise'], 1)
        self.assertEqual(fin['app'], {'A': 0, 'B': 0, 'C': 0, 'noise': 0})  # 佔位卡不計
        self.assertLessEqual(len(ud.RUN_STATS['semi_impact']['final_detail']), ud.SEMI_DETAIL_MAX)


class TestFetchNewsIntegration(unittest.TestCase):
    """fetch_news：SEMI_PRESELECT=0 時與「沒有半導體模組」逐字相同；=1 時只改 hw／corp 順序，交給全文抓取的是重排後的桶。"""

    def setUp(self):
        ud.RUN_STATS.pop('semi_impact', None)
        self.rss = [_entry(s['text'], f'https://c.example/{s["i"]}', label='Semiconductor') for s in FX['sample40']]
        self.seen = []

    def tearDown(self):
        ud.RUN_STATS.pop('semi_impact', None)

    def _run(self, preselect, semi_mod):
        self.seen = []

        def fake_enrich(buckets, max_fetch=12):
            self.seen.append(copy.deepcopy(buckets))
            return buckets
        with mock.patch.object(ud, 'fetch_rss', return_value=list(self.rss)), \
                mock.patch.object(ud, 'fetch_ddg', return_value=[]), \
                mock.patch.object(ud, 'enrich_with_full_text', side_effect=fake_enrich), \
                mock.patch.object(ud, 'GATE_REJECT_FILTER', False), \
                mock.patch.object(ud, 'SEMI_PRESELECT', preselect), \
                mock.patch.object(ud, '_semi', semi_mod):
            return ud.fetch_news()

    def test_off_equals_no_module(self):
        a = self._run(False, si)
        b = self._run(False, None)
        self.assertEqual(a, b)

    def test_on_reorders_only(self):
        off = self._run(False, si)
        on = self._run(True, si)
        self.assertEqual(on['app'], off['app'])
        for cat in ('hw', 'corp'):
            self.assertEqual(Counter(on[cat].split('\n\n')), Counter(off[cat].split('\n\n')))
        hw = self.seen[0]['hw']
        bands = [si.grade(si.candidate_text(e))[1] for e in hw]
        self.assertEqual(bands, sorted(bands))
        self.assertIn('candidates', ud.RUN_STATS['semi_impact'])


class TestStage2(unittest.TestCase):
    """12-27 階段 2：三晚 DRY_RUN 的誤判降 C、漏判至少 B，以及不可誤傷的反例。"""

    def test_regress_cases(self):
        for c in FX['stage2']['regress']:
            with self.subTest(night=c['night'], kind=c['kind'], text=c['text'][:40]):
                self.assertIn(si.grade(c['text'])[1], c['allowed'])

    def test_guard_cases(self):
        for c in FX['stage2']['guards']:
            with self.subTest(name=c['name']):
                self.assertIn(si.grade(c['text'])[1], c['allowed'])

    def test_counts(self):
        r = FX['stage2']['regress']
        self.assertEqual(sum(1 for c in r if c['kind'] == 'false_pos'), 4)
        self.assertEqual(sum(1 for c in r if c['kind'] == 'miss'), 3)
        self.assertGreaterEqual(len(FX['stage2']['guards']), 4)

    def test_exclusion_yields_to_policy_and_law(self):
        # 排除詞出現但同時有政策／供需決策詞或法案已通過 → 不排除
        for t in ('Nvidia GeForce driver update delayed by export control rule on GPUs',
                  'Smuggling ring busted as new export control rule takes effect on Nvidia chips',
                  'House passes bill banning GPU smuggling to China'):
            with self.subTest(t=t):
                self.assertNotEqual(si.grade(t)[1], 'C')

    def test_floor_needs_semiconductor_context(self):
        for t in ('Amazon to invest $20 billion in new retail logistics centers',
                  'Hotel utilization tops 90% in Taipei',
                  'Streaming service raises prices again'):
            with self.subTest(t=t):
                self.assertEqual(si.grade(t)[1], 'C')


if __name__ == '__main__':
    unittest.main()
