"""12-21 fix-1221 單元測試：不連網（網路部分全部 mock）。
執行：python3 -m unittest discover -s tests -v"""
import os, sys, json, socket, tempfile, unittest, importlib
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
ud = importlib.import_module('update_data')


def _reset_stats():
    ud.RUN_STATS.pop('source_kept', None)
    ud.RUN_STATS['gate_removed'] = []


class TestKeepSourceOnTimeout(unittest.TestCase):
    """第 1 項：素材網址遇逾時／連線錯誤保留來源；非素材網址照舊清空。"""

    def setUp(self):
        _reset_stats()
        ud._MATERIAL_URLS.clear()
        self.mat = 'https://www.eetimes.com/tsmc-to-build-22-6b-fab-in-texas/'
        ud._MATERIAL_URLS.add(ud._norm_url(self.mat))

    def _data(self, url):
        return {'hw': [{'title': 't', 'source': url, 'source_label': 'EE Times'}], 'corp': [], 'app': []}

    def _run(self, url, exc):
        with mock.patch('urllib.request.urlopen', side_effect=exc):
            d = self._data(url)
            ud.validate_sources(d)
            return d['hw'][0]

    def test_timeout_material_kept(self):
        it = self._run(self.mat, urllib.error.URLError(socket.timeout('timed out')))
        self.assertEqual(it['source'], self.mat)
        self.assertEqual(ud.RUN_STATS['source_kept']['kept_on_timeout'], 1)
        self.assertEqual(ud.RUN_STATS['source_kept']['items'][0]['why'], 'timeout')

    def test_raw_socket_timeout_kept(self):
        it = self._run(self.mat, socket.timeout('timed out'))
        self.assertEqual(it['source'], self.mat)

    def test_conn_error_material_kept(self):
        import http.client
        it = self._run(self.mat, http.client.RemoteDisconnected('closed'))
        self.assertEqual(it['source'], self.mat)
        self.assertEqual(ud.RUN_STATS['source_kept']['items'][0]['why'], 'conn_error')

    def test_timeout_non_material_cleared(self):
        it = self._run('https://example.com/not-in-material', urllib.error.URLError(socket.timeout('timed out')))
        self.assertEqual(it['source'], '')

    def test_404_material_cleared(self):
        err = urllib.error.HTTPError(self.mat, 404, 'nf', {}, None)
        it = self._run(self.mat, err)
        self.assertEqual(it['source'], '')

    def test_other_error_material_cleared(self):
        it = self._run(self.mat, ValueError('unknown url type'))
        self.assertEqual(it['source'], '')

    def test_switch_off(self):
        with mock.patch.object(ud, 'KEEP_SOURCE_ON_TIMEOUT', False):
            it = self._run(self.mat, urllib.error.URLError(socket.timeout('timed out')))
        self.assertEqual(it['source'], '')

    def test_bot_block_still_kept(self):
        err = urllib.error.HTTPError(self.mat, 403, 'forbidden', {}, None)
        it = self._run(self.mat, err)
        self.assertEqual(it['source'], self.mat)
        self.assertEqual(ud.RUN_STATS['source_kept']['bot_block'], 1)


def _days_ago(n):
    return (ud.NOW - ud.timedelta(days=n)).strftime('%Y-%m-%d')


UY = 'https://www.datacenterdynamics.com/en/news/google-launches-850m-data-center-in-uruguay/'
UY_HEAD = '[CSP/CapEx] Google launches $850m data center in Uruguay — Construction began in 2024 | SOURCE_URL:' + UY
UY_FULL = ('[CSP/CapEx] Google launches $850m data center in Uruguay | SOURCE_URL:' + UY + ' — '
           + 'Google has opened its first data center in Uruguay, a facility in Canelones. ' * 12)


class TestGateRejected(unittest.TestCase):
    """第 2 項：閘門短期黑名單。"""

    def setUp(self):
        _reset_stats()
        ud.RUN_STATS.pop('gate_reject', None)
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, 'gate_rejected.json')

    def _write(self, obj):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))

    def _rec(self, level, length, days=1, url=UY, title='Google launches $850m data center in Uruguay'):
        return {'date': _days_ago(days), 'url': url, 'title': title, 'gate': 'title_echo_gate',
                'level': level, 'length': length}

    def test_missing_file_no_filter(self):
        self.assertEqual(ud.load_gate_rejected(os.path.join(self.tmp, 'nope.json')), [])
        b = {'hw': [], 'corp': [UY_HEAD], 'app': []}
        self.assertEqual(ud.filter_gate_rejected(b, []), b)

    def test_corrupt_file_no_filter(self):
        self._write('{not json')
        self.assertEqual(ud.load_gate_rejected(self.path), [])
        self.assertIn('load_error', ud.RUN_STATS['gate_reject'])
        self._write({'records': 'oops'})
        self.assertEqual(ud.load_gate_rejected(self.path), [])
        self._write({'records': [{'date': 'x', 'url': 5}]})   # 壞紀錄略過
        self.assertEqual(ud.load_gate_rejected(self.path), [])

    def test_fetch_news_survives_corrupt_file(self):
        """整條 fetch_news 在黑名單壞檔時照常回傳素材（不中斷 pipeline）。"""
        self._write('garbage')
        with mock.patch.object(ud, 'GATE_REJECT_PATH', self.path), \
                mock.patch.object(ud, 'fetch_rss', return_value=[UY_HEAD]), \
                mock.patch.object(ud, 'fetch_ddg', return_value=[]), \
                mock.patch.object(ud, 'enrich_with_full_text', side_effect=lambda b, max_fetch=12: b):
            out = ud.fetch_news([], set())
        self.assertIn(UY, out['corp'])

    def test_fetch_news_filters_and_loader_raises(self):
        with mock.patch.object(ud, 'fetch_rss', return_value=[UY_HEAD]), \
                mock.patch.object(ud, 'fetch_ddg', return_value=[]), \
                mock.patch.object(ud, 'enrich_with_full_text', side_effect=lambda b, max_fetch=12: b), \
                mock.patch.object(ud, 'load_gate_rejected', side_effect=RuntimeError('boom')):
            out = ud.fetch_news([], set())
        self.assertIn(UY, out['corp'])
        with mock.patch.object(ud, 'fetch_rss', return_value=[UY_HEAD]), \
                mock.patch.object(ud, 'fetch_ddg', return_value=[]), \
                mock.patch.object(ud, 'enrich_with_full_text', side_effect=lambda b, max_fetch=12: b), \
                mock.patch.object(ud, 'load_gate_rejected', return_value=[self._rec(*ud._entry_richness(UY_HEAD)[:2])]):
            out = ud.fetch_news([], set())
        self.assertNotIn(UY, out['corp'])

    def test_same_material_filtered(self):
        rich = ud._entry_richness(UY_HEAD)
        b = ud.filter_gate_rejected({'hw': [], 'corp': [UY_HEAD], 'app': []}, [self._rec(rich[0], rich[1])])
        self.assertEqual(b['corp'], [])
        self.assertEqual(ud.RUN_STATS['gate_reject']['filtered'], 1)

    def test_richer_material_kept(self):
        b = ud.filter_gate_rejected({'hw': [], 'corp': [UY_FULL], 'app': []}, [self._rec(0, 80)])
        self.assertEqual(b['corp'], [UY_FULL])
        self.assertEqual(ud.RUN_STATS['gate_reject']['kept_richer'], 1)

    def test_same_level_longer_rule(self):
        lvl, ln = ud._entry_richness(UY_FULL)[:2]
        # 字數只多一點 → 仍過濾
        b = ud.filter_gate_rejected({'corp': [UY_FULL]}, [self._rec(2, ln - 50)])
        self.assertEqual(b['corp'], [])
        # 字數 ≥1.5 倍且多 ≥200 → 保留
        b = ud.filter_gate_rejected({'corp': [UY_FULL]}, [self._rec(2, int(ln / 1.6))])
        self.assertEqual(b['corp'], [UY_FULL])

    def test_title_aux_match(self):
        gn = UY_HEAD.replace(UY, 'https://news.google.com/rss/articles/CBMiXYZ')
        b = ud.filter_gate_rejected({'corp': [gn]}, [self._rec(*ud._entry_richness(gn)[:2])])
        self.assertEqual(b['corp'], [])

    def test_window_and_today_excluded(self):
        self._write({'records': [self._rec(0, 80, days=0), self._rec(0, 80, days=1),
                                 self._rec(0, 80, days=ud.GATE_REJECT_DAYS)]})
        recs = ud.load_gate_rejected(self.path)
        self.assertEqual([r['date'] for r in recs], [_days_ago(1)])

    def test_update_records_removed_cards(self):
        self._write({'records': [self._rec(0, 80, days=2, url='https://a.example/x'),
                                 self._rec(0, 80, days=9, url='https://old.example/x')]})
        ud.RUN_STATS['gate_removed'] = [
            {'section': 'corp', 'title': '烏拉圭', 'gate': 'title_echo_gate', 'action': 'removed',
             'reason': '內文只重講標題', 'url': UY},
            {'section': 'hw', 'title': 'x', 'gate': 'analysis_fill', 'action': 'removed',
             'reason': 'impact 英文詞 PC 不在 title/body', 'url': UY},
            {'section': 'hw', 'title': 'y', 'gate': 'deepen_thin_cards', 'action': 'rating core→opp', 'url': UY},
            {'section': 'hw', 'title': 'z', 'gate': 'title_echo_gate', 'action': 'removed',
             'reason': 'r', 'url': 'https://not-in-material.example/a'},
        ]
        with mock.patch.object(ud, 'DRY_RUN', False), mock.patch.object(ud, 'GATE_REJECT_FILTER', True):
            recs = ud.update_gate_rejected({'hw': '', 'corp': UY_HEAD, 'app': ''}, self.path)
        urls = [r['url'] for r in recs]
        self.assertEqual(urls, ['https://a.example/x', ud._norm_url(UY)])
        self.assertEqual(recs[-1]['level'], 1)   # 只有 RSS 描述
        with open(self.path, encoding='utf-8') as f:
            self.assertEqual(len(json.load(f)['records']), 2)

    def test_update_survives_corrupt_and_switch_off(self):
        self._write('garbage')
        ud.RUN_STATS['gate_removed'] = [{'gate': 'title_echo_gate', 'action': 'removed', 'reason': 'r', 'url': UY}]
        with mock.patch.object(ud, 'DRY_RUN', False), mock.patch.object(ud, 'GATE_REJECT_FILTER', True):
            recs = ud.update_gate_rejected({'corp': UY_HEAD}, self.path)
        self.assertEqual(len(recs), 1)
        with mock.patch.object(ud, 'GATE_REJECT_FILTER', False):
            self.assertIsNone(ud.update_gate_rejected({'corp': UY_HEAD}, self.path))
        with mock.patch.object(ud, 'DRY_RUN', True):
            self.assertIsNone(ud.update_gate_rejected({'corp': UY_HEAD}, self.path))

    def test_repo_initial_file_valid(self):
        p = os.path.join(HERE, '..', 'data', 'gate_rejected.json')
        # 12-29：上線後排程每晚會寫入紀錄，改驗「格式有效」（records 為陣列且每筆通過 _gr_valid），不再要求為空
        with open(p, encoding='utf-8') as f:
            recs = json.load(f)['records']
        self.assertIsInstance(recs, list)
        self.assertTrue(all(ud._gr_valid(r) for r in recs))

    def test_workflow_commits_new_file(self):
        p = os.path.join(HERE, '..', '.github', 'workflows', 'daily-update.yml')
        with open(p, encoding='utf-8') as f:
            self.assertIn('data/gate_rejected.json', f.read())


# 第 3 項回測素材：12-16／12-18／12-21 四張被 analysis_fill 誤刪的卡（run_stats 只留 title 與理由，
# impact 原文未保存 → 以「卡片標題＋依標題事實寫的 body」為 src，impact 含當天被判不合格的那個詞）。
# Micron 卡 body 取自 dryrun/cmp-main-1220 同一則新聞的真實卡。
AF_CASES = [
    ('美國',
     'OpenAI 高層說明 AI 安全標準與新聯邦機構構想',
     'OpenAI 高層說明公司的 AI 安全標準，並提出設立新聯邦機構監管前沿模型的構想。',
     'OpenAI 提出由新聯邦機構制定 AI 安全標準，若美國採納，前沿模型業者的合規成本 ↑，雲端與晶片採購規劃需納入審查時程。'),
    ('IoT',
     'Anthropic 將 Model Hardware Standard 擴展至網路裝置與低功耗晶片，Arm 為共同開發者',
     'Anthropic 將其 Model Hardware Standard 擴展到網路裝置與低功耗晶片，Arm 為共同開發者。',
     'Anthropic 與 Arm 把硬體標準延伸到低功耗晶片，IoT 與網路裝置端的 AI 推論晶片設計需求 ↑，Arm 架構授權受惠。'),
    ('PC',
     'Micron 公布 Q1 FY27 營收 636 億美元 並警示 2027 記憶體供應更緊張',
     'Micron 於2027財年第一季報告營收達 636 億美元；CEO Sanjay Mehrotra 表示，2027 年 DRAM 供應將較 2026 年更為緊張，NAND 亦持續短缺。',
     'Micron 警示 2027 年 DRAM 供應更緊張，記憶體優先供給 AI 伺服器，PC 與手機的記憶體採購成本 ↑，終端品牌毛利承壓。'),
    ('IT',
     '開源大型語言模型在故障根因診斷中達到 100% 正確率',
     '研究顯示開源權重大型語言模型在故障根因診斷測試中達到 100% 正確率，與前沿模型相當。',
     '開源模型在故障根因診斷達 100% 正確率，企業 IT 維運可改用自架模型，降低對前沿模型 API 的依賴。'),
]


class TestAnalysisFillGeneric(unittest.TestCase):
    """第 3a 項：_AF_GENERIC 補 pc／it／iot、美國別名補 聯邦 等；真正新增的公司／數字仍擋。"""

    def test_four_cases_now_pass(self):
        for word, title, body, impact in AF_CASES:
            self.assertIsNone(ud._af_check_text('impact', impact, title + '\n' + body), word)

    def test_four_cases_failed_before(self):
        old_generic = ud._AF_GENERIC - {'pc', 'pcs', 'it', 'iot'}
        old_names = dict(ud._AF_ZH_NAMES)
        old_names['美國'] = ('u.s.', 'us', 'united states', '華府', '白宮', '商務部')
        with mock.patch.object(ud, '_AF_GENERIC', old_generic), mock.patch.object(ud, '_AF_ZH_NAMES', old_names):
            for word, title, body, impact in AF_CASES:
                r = ud._af_check_text('impact', impact, title + '\n' + body)
                self.assertIsNotNone(r, word)
                self.assertIn(word, r)

    def test_still_blocks_new_entities_and_numbers(self):
        title, body = AF_CASES[2][1], AF_CASES[2][2]
        src = title + '\n' + body
        bad = [
            'Micron 警示 2027 年 DRAM 供應更緊張，Samsung 與 PC 品牌的記憶體採購成本 ↑，終端毛利承壓。',
            'Micron 警示 2027 年 DRAM 供應更緊張，三星與 PC 品牌的記憶體採購成本 ↑，終端毛利承壓。',
            'Micron 警示 DRAM 供應更緊張，PC 出貨將減少 15%，終端品牌的記憶體採購成本 ↑，毛利承壓。',
            'Micron 警示 DRAM 供應更緊張，中國 PC 品牌的記憶體採購成本 ↑，終端品牌毛利承壓明顯。',
            'Micron 警示 DRAM 供應更緊張，PC 品牌的記憶體採購成本 ↑，相關股價可能承壓下跌。',
            '記憶體 ↑',   # 太短（空泛）
        ]
        for t in bad:
            self.assertIsNotNone(ud._af_check_text('impact', t, src), t)

    def test_us_alias_needs_source_support(self):
        src = 'OpenAI 說明 AI 安全標準\nOpenAI 高層說明公司的 AI 安全標準。'
        self.assertIsNotNone(ud._af_check_text('impact', 'OpenAI 的 AI 安全標準若被美國採納，前沿模型業者合規成本 ↑。', src))

    def test_mei_yuan_not_alias(self):
        """「美元」不可讓「美國」通過（別名不收單字「美」）。"""
        src = 'X 公司投資 10 億美元\nX 公司投資 10 億美元擴產。'
        self.assertIsNotNone(ud._af_check_text('impact', 'X 公司投資 10 億美元擴產，美國供應鏈在地化需求 ↑，相關設備採購增加。', src))


class TestAbcNewsDomain(unittest.TestCase):
    """第 3b 項：abcnews.com 可信；比對為「網域等於或為其子網域」，不誤放行相似網域。"""

    def test_abcnews(self):
        self.assertTrue(ud._alt_domain_allowed('https://abcnews.com/Business/nvidia-subpoena/story?id=1'))
        self.assertTrue(ud._alt_domain_allowed('https://www.abcnews.com/x'))
        self.assertTrue(ud._alt_domain_allowed('https://abcnews.go.com/x'))
        self.assertTrue(ud._source_authoritative('https://abcnews.com/x'))

    def test_lookalike_rejected(self):
        for u in ('https://evilabcnews.com/x', 'https://abcnews.com.evil.io/x', 'https://notreuters.com/a',
                  'https://reuters.com.example.net/a', 'https://fakecnn.com/a'):
            self.assertFalse(ud._alt_domain_allowed(u), u)

    def test_subdomains_ok(self):
        for u in ('https://www.reuters.com/a', 'https://edition.cnn.com/a', 'https://asia.nikkei.com/a',
                  'https://en.yna.co.kr/a', 'https://english.kyodonews.net/a'):
            self.assertTrue(ud._alt_domain_allowed(u), u)


class TestAppMainstream(unittest.TestCase):
    """第 4 項：gnews-app 主流網域查詢、app 分流關鍵字、gnews-app 只進 app、掃描上限。"""

    def test_feeds(self):
        feeds = dict(ud.RSS_FEEDS)
        self.assertIn('site%3Acnbc.com', feeds['gnews-app'])
        self.assertIn('when%3A1d', feeds['gnews-app'])
        self.assertIn('AI+adoption+enterprise', feeds['gnews-app-vertical'])
        self.assertEqual(ud.APP_SOURCE_PRIORITY['gnews-app-vertical'], 1)
        for d in ud.APP_MAINSTREAM_SITES:   # 查詢網域都必須是可信網域
            self.assertTrue(ud._alt_domain_allowed('https://' + d), d)

    def test_route_mainstream_app_news(self):
        cases = [
            '[App/AI] OpenAI adds live video chat to ChatGPT — users can show ChatGPT | SOURCE_URL:https://techcrunch.com/a',
            '[App/AI] Kodiak launches daily driverless freight runs in Texas — x | SOURCE_URL:https://www.theverge.com/b',
            '[App/AI] Google launches Gemini minis, AI assistants for work — x | SOURCE_URL:https://techcrunch.com/c',
        ]
        b = ud.route_snippets(cases)
        self.assertEqual(len(b['app']), 3)

    def test_route_hw_not_app(self):
        s = '[Semiconductor] TSMC ramps 2nm wafer output — capacity | SOURCE_URL:https://www.digitimes.com/x'
        b = ud.route_snippets([s])
        self.assertNotIn(s, b['app'])

    def test_gnews_app_only_app(self):
        good = '[gnews-app] Anthropic rolls out dictation tool for desktop - Reuters — x | SOURCE_URL:https://news.google.com/rss/articles/A'
        bad = '[gnews-app] Microsoft speeds up post-quantum encryption overhaul - Reuters — x | SOURCE_URL:https://news.google.com/rss/articles/B'
        b = ud.route_snippets([good, bad])
        self.assertIn(good, b['app'])
        self.assertNotIn(good, b['corp'])
        self.assertFalse(any(bad in v for v in b.values()))
        # 標題沒有 AI 字樣的 gnews-app 結果（Google News 鬆散比對）不進任何桶
        noai = ('[gnews-app] Luigi Mangione gets more than 35 years in prison in the killing of '
                "UnitedHealthcare's CEO - AP News — x | SOURCE_URL:https://news.google.com/rss/articles/C")
        b = ud.route_snippets([noai])
        self.assertFalse(any(noai in v for v in b.values()))

    def test_scan_limit(self):
        from email.utils import format_datetime
        now = ud.datetime.now(ud.timezone.utc)
        old = format_datetime(now - ud.timedelta(days=10))
        new = format_datetime(now - ud.timedelta(hours=2))
        items = ''.join('<item><title>OpenAI app %d</title><description>d</description><link>https://x.example/%d</link>'
                        '<pubDate>%s</pubDate></item>' % (i, i, old if i < 30 else new) for i in range(60))
        raw = ('<rss><channel>' + items + '</channel></rss>').encode()

        class R:
            def __init__(self, b): self.b = b
            def read(self): return self.b
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with mock.patch.object(ud, 'RSS_FEEDS', [('gnews-app', 'https://news.google.com/rss/search?q=a'),
                                                 ('App/AI', 'https://feed.example/rss')]), \
                mock.patch('urllib.request.urlopen', side_effect=lambda *a, **k: R(raw)):
            out = ud.fetch_rss()
        self.assertEqual(sum(1 for x in out if x.startswith('[gnews-app]')), ud.RSS_ITEM_KEEP_MAX)
        self.assertEqual(sum(1 for x in out if x.startswith('[App/AI]')), 0)   # 其他 feed 仍只掃前 25 則

    def test_switch_off(self):
        import subprocess
        code = ('import sys; sys.path.insert(0, %r); import update_data as u; d = dict(u.RSS_FEEDS); '
                'print("gnews-app-vertical" in d, "site%%3A" in d["gnews-app"], u.RSS_ITEM_SCAN, '
                'bool(u.CATEGORY_ROUTE_PATS["app"].search("OpenAI adds live video chat to ChatGPT")))'
                % os.path.join(HERE, '..', 'scripts'))
        env = dict(os.environ, APP_MAINSTREAM='0')
        out = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip().splitlines()[-1], 'False False {} False')


if __name__ == '__main__':
    unittest.main()
