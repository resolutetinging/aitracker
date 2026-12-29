"""12-29 半導體選卡 第二階段（使用者 12-29 同意的 ①②③④⑤⑥）單元測試：不連網、不呼叫 Groq。
執行：python3 -m unittest discover -s tests -v
  ① 選材依來源可信度排序，且與 deepen_thin_cards 的網域判定一致（同一個 _source_authoritative）
  ② 閘門後補抓（含 corp、只取可信網域、過全部閘門、失敗不拋例外、記 run_stats.retry）
  ③ SIS 只對 hw 硬排序、corp 保留原排序名額；全文條目評分納入內文開頭；詞幹化正規化
  ④ run_stats 新增送出候選／LLM 回傳標題，有上限
  ⑤ DRY_RUN 不再印「run_stats.json 已更新」  ⑥ glossary_new category 允許 policy|finance
"""
import os, sys, copy, unittest, importlib, io, contextlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
with contextlib.redirect_stdout(io.StringIO()):
    ud = importlib.import_module('update_data')
si = importlib.import_module('semi_impact')

T1 = 'https://www.eetimes.com/t1'          # 可信（RSS 網域）
T2 = 'https://www.digitimes.com/news/t2'   # 可信
T3 = 'https://www.tomshardware.com/t3'     # 可信
U1 = 'https://finance.yahoo.com/u1'        # 不可信
U2 = 'https://247wallst.com/u2'            # 不可信
GN = 'https://news.google.com/rss/articles/zzz'  # 無法判定（沒記到來源網域）

A_TXT = 'US adds Ubitus to Entity List over Nvidia chip smuggling'               # A
B_TXT = 'Japan chip materials suppliers boost capacity for AI packaging'        # B
C_TXT = 'Pocket says it has sold 600K devices'                                   # C


def _e(text, url, label='gnews-chip'):
    return f'[{label}] {text} | SOURCE_URL:{url}'


def _q(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


class TestTrustConsistency(unittest.TestCase):
    """① 排序、補抓過濾與補深刪卡用同一把尺：_trust_of 就是 _source_authoritative。"""

    URLS = [T1, T2, T3, U1, U2, GN, 'https://www.pbs.org/x', 'https://www.cnbc.com/x', 'https://shattered.io/x']

    def test_trust_of_equals_source_authoritative(self):
        for u in self.URLS:
            with self.subTest(u=u):
                self.assertEqual(ud._trust_of(u), ud._source_authoritative(u))

    def test_rank_groups_match_deepen_removal(self):
        """同一批網域：排序分組（T/U）與 deepen_thin_cards 是否刪卡（找不到替代來源時）結果一致。"""
        urls = [T1, U1, T2, U2, T3]
        entries = [_e(A_TXT + f' {i}', u) for i, u in enumerate(urls)]
        with mock.patch.object(ud, 'SEMI_PRESELECT', True):
            out = _q(ud.rank_by_semi_impact, {'hw': list(entries), 'corp': [], 'app': []})
        codes = [ud._trust_code(si.entry_url(e)) for e in out['hw']]
        self.assertEqual(codes, sorted(codes, key=lambda c: {'T': 0, '?': 1, 'U': 2}[c]))
        # deepen：素材給全文（不是薄卡、不抓網路），替代來源一律找不到
        news = {'hw': '\n\n'.join(f'[x] title {i} | SOURCE_URL:{u} — ' + 'body text ' * 40
                                  for i, u in enumerate(urls)), 'corp': '', 'app': ''}
        data = {'hw': [{'title': f'卡{i}', 'body': 'b' * 50, 'rating': 'core', 'source': u}
                       for i, u in enumerate(urls)], 'corp': [], 'app': []}
        saved = copy.deepcopy(ud.RUN_STATS)
        try:
            with mock.patch.object(ud, 'SOURCE_AUTHORITY_GATE', True), \
                    mock.patch.object(ud, '_deepen_find_alt', return_value=None), \
                    mock.patch.object(ud, 'call_groq', side_effect=AssertionError('不應呼叫 Groq')), \
                    mock.patch.object(ud.time, 'sleep'):
                _q(ud.deepen_thin_cards, data, news)
        finally:
            ud.RUN_STATS.clear()
            ud.RUN_STATS.update(saved)
        kept = {c['source'] for c in data['hw']}
        for u in urls:
            with self.subTest(u=u):
                self.assertEqual(u in kept, ud._trust_of(u) is not False)


class TestRankStage3(unittest.TestCase):
    """①③：可信 → 無法判定 → 不可信；hw SIS 硬排序；corp 組內 SIS 與原排序交錯。"""

    def test_hw_hard_trusted_first(self):
        b = {'hw': [_e(A_TXT, U1), _e(C_TXT, T1), _e(B_TXT, T2), _e(A_TXT + ' x', GN), _e(A_TXT + ' y', T3)],
             'corp': [], 'app': []}
        out, st = si.rank_buckets(b, cats=('hw',), trust=ud._trust_of, hard_cats=('hw',))
        hosts = [si.entry_url(e) for e in out['hw']]
        self.assertEqual(hosts, [T3, T2, T1, GN, U1])  # 可信 A→B→C，再無法判定，再不可信（即使 A）
        self.assertEqual(st['trust']['hw'], {'T': 3, '?': 1, 'U': 1})

    def test_corp_keeps_original_slots(self):
        orig = [_e(C_TXT + ' 1', T1), _e(C_TXT + ' 2', T2), _e(A_TXT, U1), _e(B_TXT, T3), _e(A_TXT + ' z', 'https://www.cnbc.com/a')]
        out, _ = si.rank_buckets({'hw': [], 'corp': list(orig), 'app': []}, cats=('corp',),
                                 trust=ud._trust_of, hard_cats=('hw',))
        corp = out['corp']
        # 交錯：SIS 第一（可信 A）、原排序第一（可信 C 1）、SIS 第二（可信 B）、原排序第二（可信 C 2）
        self.assertEqual(corp[:4], [orig[4], orig[0], orig[3], orig[1]])
        self.assertEqual(corp[-1], orig[2])  # 不可信 A 排最後
        # 同一批若當硬排序（hw 規則），C 會排在所有 A/B 之後
        out2, _ = si.rank_buckets({'hw': [], 'corp': list(orig), 'app': []}, cats=('corp',),
                                  trust=ud._trust_of, hard_cats=('corp',))
        self.assertEqual(out2['corp'][:2], [orig[4], orig[3]])

    def test_preselect_hw_only_hard(self):
        """update_data 的重排：hw 硬排序、corp 不是（corp 第二名額給原排序第一則）。"""
        orig = [_e(C_TXT + ' 1', T1), _e(A_TXT, T2), _e(B_TXT, T3)]
        with mock.patch.object(ud, 'SEMI_PRESELECT', True):
            out = _q(ud.rank_by_semi_impact, {'hw': list(orig), 'corp': list(orig), 'app': []})
        self.assertEqual(out['hw'][-1], orig[0])
        self.assertEqual(out['corp'][:2], [orig[1], orig[0]])
        self.assertIn('pre', ud.RUN_STATS['semi_impact']['trust'])

    def test_base_order_by_title_survives_url_change(self):
        """全文抓取後 GN 網址被換掉：原排序以標題鍵對回。"""
        pre = [_e('Alpha note', GN), _e('Beta note', T1), _e('Gamma note', T3)]
        bo = {'corp': si.order_index(pre)}
        post = [_e('Gamma note', T3), _e('Beta note', T1), f'[gnews-chip] Alpha note | SOURCE_URL:{T2} — body']
        out, _ = si.rank_buckets({'hw': [], 'corp': post, 'app': []}, cats=('corp',), hard_cats=(), base_order=bo)
        # 全是 C：SIS 序＝目前順序（Gamma, Beta, Alpha）；原排序＝Alpha, Beta, Gamma（Alpha 靠標題對回）→ 交錯
        self.assertEqual([si.title_key(e) for e in out['corp']], ['t:gamma note', 't:alpha note', 't:beta note'])

    def test_no_trust_is_old_behaviour(self):
        b = {'hw': [_e(C_TXT, U1), _e(A_TXT, T1)], 'corp': [], 'app': []}
        self.assertEqual(si.rank_buckets(b)[0]['hw'], [b['hw'][1], b['hw'][0]])


class TestFullTextScoring(unittest.TestCase):
    """③ 全文條目評分＝標題＋內文前 CANDIDATE_BODY_CHARS 字；摘要條目不變。"""

    def test_body_used(self):
        head = "[Semiconductor] Intel's new AI chip has 2 million China orders"
        body = ('ByteDance and Alibaba have reportedly committed to accelerators. '
                'The average analyst price target is $86.81 for the stock.')
        e = f'{head} | SOURCE_URL:{U2} — {body}'
        txt = si.candidate_text(e)
        self.assertIn('price target', txt)
        self.assertEqual(si.grade(txt)[2], 'stock')   # 內文的選股規則看得到 → C
        self.assertEqual(si.grade(si.candidate_text(f'{head} | SOURCE_URL:{U2}'))[1], 'A')

    def test_body_capped(self):
        e = f'[x] Title | SOURCE_URL:{T1} — ' + 'a' * 450 + ' price target ' + 'b' * 300
        txt = si.candidate_text(e)
        self.assertLessEqual(len(txt), len('Title') + 1 + si.CANDIDATE_BODY_CHARS)
        self.assertNotIn('price target', txt)

    def test_summary_entry_unchanged(self):
        e = f'[x] Title — desc words | SOURCE_URL:{T1}'
        self.assertEqual(si.candidate_text(e), 'Title — desc words')


class TestStemNormalisation(unittest.TestCase):
    """③ 詞幹化（結構性）：複數／第三人稱 -s 去掉後也比對，既有規則不必逐條補複數。"""

    def test_plural_hits_existing_rule(self):
        self.assertTrue(si.TYPES['policy_enforce'][1].search(si._augment('AI chips export bill')))
        self.assertFalse(si.TYPES['policy_enforce'][1].search('AI chips export bill'))

    def test_only_adds_matches(self):
        t = 'Nvidia orders 10,000 GPUs'
        self.assertTrue(si._augment(t).startswith(t))
        self.assertEqual(si._augment('no plural here'), 'no plural here')

    def test_no_cross_copy_span(self):
        self.assertIn('\n', si._augment('chips news'))


class _RetryBase(unittest.TestCase):
    def setUp(self):
        self.saved = copy.deepcopy(ud.RUN_STATS)
        ud.RUN_STATS['marker'] = 'first-run'
        ud.RUN_STATS['gate_removed'] = []
        self.sent = [_e('Sent one chip', T1)]
        self.rem_t = [_e('Trusted chip capacity news', T2), _e('Trusted fab expansion news', T3)]
        self.rem_u = [_e('Untrusted chip order news', U1), _e('Untrusted chip stock', U2)]
        self.ctx = '\n\n'.join(self.sent + self.rem_u + self.rem_t)
        self.prompts = []

    def tearDown(self):
        ud.RUN_STATS.clear()
        ud.RUN_STATS.update(self.saved)

    def _data(self, corp=None):
        return {'date': '2026-12-29', 'is_sunday': False,
                'hw': [{'title': 'hw 卡', 'body': 'x', 'rating': 'core', 'source': 'https://www.eetimes.com/hw'}],
                'corp': corp if corp is not None else [ud.make_placeholder_item('corp')],
                'app': [{'title': 'app 卡', 'body': 'y', 'rating': 'opp', 'source': 'https://www.zdnet.com/app'}]}

    def _fake_prompt(self, news, cat, *a, **k):
        self.prompts.append((cat, news))
        if k.get('sent_out') is not None:
            k['sent_out'].extend(e for e in news.split('\n\n') if e.strip())
        return 'PROMPT'

    def _run(self, data, groq=None, gates=None):
        def passthrough(d, *a):
            ud.RUN_STATS.setdefault('gate_removed', []).append({'section': 'corp', 'title': 'x', 'gate': 'g'})
            ud.RUN_STATS['deepen'] = {'overwritten': True}
        with mock.patch.object(ud, 'make_prompt', side_effect=self._fake_prompt), \
                mock.patch.object(ud, 'call_groq', side_effect=groq or (lambda p: {'corp': []})) as cg, \
                mock.patch.object(ud, 'run_generation_gates', side_effect=gates or passthrough), \
                mock.patch.object(ud.time, 'sleep') as sl:
            out = _q(ud.post_gate_retry, data, {'hw': '', 'corp': self.ctx, 'app': ''},
                     {'corp': list(self.sent)}, [], [], [])
        return out, cg, sl


class TestPostGateRetry(_RetryBase):
    CARD = {'title': '補抓卡', 'body': 'z' * 50, 'rating': 'opp', 'source': T2,
            'impact': 'i', 'insight': 'j'}

    def test_triggers_and_uses_trusted_only(self):
        data = self._data()
        out, cg, sl = self._run(data, groq=lambda p: {'corp': [dict(self.CARD)]})
        st = out['corp']
        self.assertTrue(st['tried'] and st['used'])
        self.assertEqual(st['reason'], 'used')
        self.assertEqual(st['trusted_remaining'], 2)
        sent_cat, news = self.prompts[0]
        self.assertEqual(sent_cat, 'corp')
        for e in news.split('\n\n'):
            self.assertIs(ud._trust_of(si.entry_url(e)), True)
        self.assertNotIn(T1, news)  # 第一批已送出的不再送
        self.assertEqual(cg.call_count, 1)
        sl.assert_any_call(ud.POST_RETRY_GAP_SEC)
        self.assertEqual(data['corp'][0]['title'], '補抓卡')
        self.assertFalse(any(ud._is_placeholder(x) for x in data['corp']))
        # 第一輪統計被還原（補抓那輪的 deepen 不覆蓋），補抓閘門紀錄標 retry 後附加
        self.assertEqual(ud.RUN_STATS['marker'], 'first-run')
        self.assertNotIn('deepen', ud.RUN_STATS)
        self.assertTrue(ud.RUN_STATS['gate_removed'][-1].get('retry'))
        self.assertIs(ud.RUN_STATS['retry']['corp'], st)
        # hw、app 已有 core／opp → 不補抓
        self.assertEqual(out['hw']['reason'], 'has_core_opp')
        self.assertFalse(out['app']['tried'])

    def test_cards_must_pass_gates(self):
        """補上的卡被閘門刪光 → 佔位卡照舊。閘門收到的是只含本桶新卡的資料。"""
        seen = []

        def kill_all(d, news, rt, ri, hist):
            seen.append({k: list(d.get(k) or []) for k in ('hw', 'corp', 'app')})
            d['corp'] = [ud.make_placeholder_item('corp')]
        data = self._data()
        out, _, _ = self._run(data, groq=lambda p: {'corp': [dict(self.CARD)]}, gates=kill_all)
        self.assertEqual(seen[0]['hw'], [])
        self.assertEqual([x['title'] for x in seen[0]['corp']], ['補抓卡'])
        self.assertEqual(out['corp']['reason'], 'gates_removed_all')
        self.assertFalse(out['corp']['used'])
        self.assertTrue(ud._is_placeholder(data['corp'][0]))

    def test_groq_failure_no_exception(self):
        def boom(p):
            raise RuntimeError('429 rate limit')
        data = self._data()
        out, _, _ = self._run(data, groq=boom)
        self.assertTrue(out['corp']['tried'])
        self.assertIn('429', out['corp']['error'])
        self.assertTrue(ud._is_placeholder(data['corp'][0]))
        self.assertEqual(ud.RUN_STATS['marker'], 'first-run')
        self.assertIn('error', ud.RUN_STATS['retry']['corp'])

    def test_llm_returns_nothing(self):
        data = self._data()
        out, _, _ = self._run(data, groq=lambda p: {'corp': [ud.make_placeholder_item('corp')]})
        self.assertEqual(out['corp']['reason'], 'llm_no_core_opp')
        self.assertTrue(ud._is_placeholder(data['corp'][0]))

    def test_too_few_trusted_no_call(self):
        self.ctx = '\n\n'.join(self.sent + self.rem_u + self.rem_t[:1])
        data = self._data()
        out, cg, _ = self._run(data)
        self.assertEqual(out['corp']['reason'], 'too_few_trusted')
        self.assertFalse(out['corp']['tried'])
        self.assertEqual(cg.call_count, 0)

    def test_noise_only_bucket_triggers(self):
        noise = {'title': 'n', 'body': 'n', 'rating': 'noise', 'source': 'https://www.kedglobal.com/n'}
        data = self._data(corp=[noise])
        out, _, _ = self._run(data, groq=lambda p: {'corp': [dict(self.CARD)]})
        self.assertTrue(out['corp']['used'])
        self.assertEqual([x['title'] for x in data['corp']], ['補抓卡', 'n'])

    def test_candidates_exclude_gate_removed_urls(self):
        """今天第一輪被閘門整卡刪掉的卡所用網址，不再列為補抓候選（白花 Groq）。"""
        ud.RUN_STATS['gate_removed'] = [{'section': 'corp', 'title': 'x', 'gate': 'g', 'action': 'removed', 'url': T2},
                                        {'section': 'corp', 'title': 'y', 'gate': 'g', 'action': 'rating core→opp', 'url': T3}]
        c = ud.post_retry_candidates('corp', self.ctx, self.sent, self._data())
        urls = [si.entry_url(e) for e in c]
        self.assertNotIn(T2, urls)
        self.assertIn(T3, urls)  # 只是降評的不排除

    def test_retry_noise_cards_not_ahead_of_old_real(self):
        """補抓結果只放通過閘門的 core／opp；noise 卡不併入，既有真卡順序不變。"""
        old = {'title': '舊真卡', 'body': 'o', 'rating': 'noise', 'source': 'https://www.kedglobal.com/o'}
        noise_new = dict(self.CARD, title='補抓noise', rating='noise', source=T3)
        data = self._data(corp=[old])
        out, _, _ = self._run(data, groq=lambda p: {'corp': [dict(self.CARD), noise_new]})
        self.assertTrue(out['corp']['used'])
        self.assertEqual([x['title'] for x in data['corp']], ['補抓卡', '舊真卡'])
        self.assertEqual(out['corp']['kept'], 1)

    def test_same_url_as_other_bucket_dropped(self):
        card = dict(self.CARD, source='https://www.eetimes.com/hw')
        data = self._data()
        self.ctx = '\n\n'.join(self.sent + self.rem_t + [_e('dup', 'https://www.eetimes.com/hw')])
        out, _, _ = self._run(data, groq=lambda p: {'corp': [card]})
        self.assertNotIn('https://www.eetimes.com/hw', self.prompts[0][1])  # 今天已用的網址不再送
        self.assertEqual(out['corp']['reason'], 'gates_removed_all')

    def test_flag_off_skips_in_main(self):
        src = open(os.path.join(HERE, '..', 'scripts', 'update_data.py'), encoding='utf-8').read()
        self.assertIn('    if POST_GATE_RETRY:\n        post_gate_retry(', src)
        self.assertIn('            if not POST_GATE_RETRY:\n', src)
        self.assertEqual(ud.POST_RETRY_CATEGORIES, ('hw', 'corp', 'app'))


class TestRunStatsLogs(unittest.TestCase):
    """④ 送出候選標題＋網域、LLM 回傳標題：欄位存在且有上限。"""

    def setUp(self):
        self.saved = copy.deepcopy(ud.RUN_STATS)

    def tearDown(self):
        ud.RUN_STATS.clear()
        ud.RUN_STATS.update(self.saved)

    def test_sent_candidates(self):
        ents = [_e('X' * 200 + f' {i}', T1 if i % 2 else U1) for i in range(40)]
        rec = ud.log_sent_candidates('corp', ents)
        self.assertIs(ud.RUN_STATS['sent_candidates']['corp'], rec)
        self.assertEqual(rec['n'], 40)
        self.assertEqual(rec['trust'], {'T': 20, 'U': 20, '?': 0})
        self.assertEqual(len(rec['items']), ud.SENT_LOG_MAX)
        for it in rec['items']:
            self.assertLessEqual(len(it['t']), ud.SENT_LOG_TITLE)
            self.assertIn(it['a'], ('T', 'U', '?'))
            self.assertTrue(it['d'])

    def test_llm_titles(self):
        items = [{'title': 'Y' * 300, 'rating': 'core', 'source': T1}] * 20 + ['bad']
        out = ud.log_llm_titles('hw', items)
        self.assertEqual(len(out), ud.LLM_TITLE_LOG_MAX)
        self.assertLessEqual(len(out[0]['t']), ud.LLM_TITLE_LOG_TITLE)
        self.assertEqual(out[0]['d'], ud._host_of(T1))
        self.assertIs(ud.RUN_STATS['llm_titles']['hw'], out)

    def test_main_records_both(self):
        src = open(os.path.join(HERE, '..', 'scripts', 'update_data.py'), encoding='utf-8').read()
        self.assertIn('log_sent_candidates(cat, _funnel_sent)', src)
        self.assertIn('log_llm_titles(cat, (result or {}).get(cat))', src)


class TestMisc(unittest.TestCase):
    def test_dry_run_message(self):
        """⑤ DRY_RUN 時不再印「data/run_stats.json 已更新」。"""
        src = open(os.path.join(HERE, '..', 'scripts', 'update_data.py'), encoding='utf-8').read()
        self.assertIn('if DRY_RUN:  # 12-29 ⑤', src)
        self.assertIn('if not DRY_RUN:  # 12-29 ⑤', src)

    def test_glossary_category(self):
        """⑥ glossary_new category 允許值含 policy|finance。"""
        src = open(os.path.join(HERE, '..', 'scripts', 'update_data.py'), encoding='utf-8').read()
        self.assertIn('"category":"semiconductor|ai_technique|hardware|role|policy|finance"', src)


if __name__ == '__main__':
    unittest.main()
