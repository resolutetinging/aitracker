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


if __name__ == '__main__':
    unittest.main()
