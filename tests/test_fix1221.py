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
        with open(p, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['records'], [])

    def test_workflow_commits_new_file(self):
        p = os.path.join(HERE, '..', '.github', 'workflows', 'daily-update.yml')
        with open(p, encoding='utf-8') as f:
            self.assertIn('data/gate_rejected.json', f.read())


if __name__ == '__main__':
    unittest.main()
