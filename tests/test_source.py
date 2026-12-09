#!/usr/bin/env python3
"""12-09 source-fix-1209：上游素材改善的測試（不連網、不呼叫真實 Groq）。

執行：python3 -m unittest tests.test_source（在 repo 根目錄）
- 單元測試：每項改法至少一個（RSS 內容欄、名額計數、全文字數門檻、優先序與上限、app 閘門後補抓、
  feed 解析清洗、移除 UA 重試與 GN 解碼、來源清單）。
- 端到端：以假 RSS／假網頁／假 Groq 跑整支 update_data.py（DRY_RUN），比對「新開關全關」與
  origin/main 版本輸出相同；另以故意改一處的副本證明比對抓得到差異。
"""
import copy
import email.message
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
SCRIPT = os.path.join(ROOT, 'scripts', 'update_data.py')

# 新開關全關＝回到 main 行為
ALL_OFF = {'RSS_CONTENT_AS_FULLTEXT': '0', 'ENRICH_GN_FIRST': '1', 'FULLTEXT_MIN_CHARS': '0',
           'SOURCE_PRIORITY_V2': '0', 'RSS_FEEDS_V2': '0', 'APP_RETRY_AFTER_GATES': '0',
           'RSS_PARSE_SANITIZE': '0', 'RSS_UA_RETRY': '1', 'GNEWS_DECODE': '1', 'GNEWS_BROWSER_UA': '1',
           'DDG_SEARCH': '1'}
SWITCH_NAMES = list(ALL_OFF)
FULL_UA_MARK = 'Chrome/124.0'


def _install_fake_groq():
    if 'groq' in sys.modules and getattr(sys.modules['groq'], '_IS_FAKE', False):
        return
    m = types.ModuleType('groq')
    m._IS_FAKE = True

    class APIStatusError(Exception):
        status_code = 500

    class Groq:
        def __init__(self, *a, **k):
            raise RuntimeError('單元測試不應呼叫 Groq')
    m.Groq = Groq
    m.APIStatusError = APIStatusError
    sys.modules['groq'] = m


_LOADED = {}


def load_module(env=None, name=None):
    """以指定環境變數載入一份獨立的 update_data 模組（模組層級開關在載入時讀取）。"""
    _install_fake_groq()
    env = dict(env or {})
    key = name or ('ud_' + '_'.join(f'{k}{v}' for k, v in sorted(env.items())) or 'ud_default')
    key = re.sub(r'\W', '_', key)
    if key in _LOADED:
        return _LOADED[key]
    saved = {k: os.environ.get(k) for k in SWITCH_NAMES + list(env)}
    try:
        for k in SWITCH_NAMES:
            os.environ.pop(k, None)
        os.environ.update(env)
        spec = importlib.util.spec_from_file_location(key, SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, 'argv', ['update_data.py']):
            spec.loader.exec_module(mod)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    _LOADED[key] = mod
    return mod


# ── 假網路 ─────────────────────────────────────────────────────────
class FakeResp(io.BytesIO):
    def __init__(self, body, url, status=200):
        super().__init__(body)
        self.status = status
        self._url = url
        self.headers = email.message.Message()

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def http_error(url, code):
    return urllib.error.HTTPError(url, code, 'err', email.message.Message(), io.BytesIO(b''))


class FakeNet:
    """routes：{網址: bytes 或 callable(req)->bytes 或 int(HTTP 錯誤碼)}；未列網址回 404。記錄所有請求。"""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, req, timeout=None, **kw):
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        ua = req.get_header('User-agent') if isinstance(req, urllib.request.Request) else ''
        self.calls.append((url, ua))
        r = self.routes.get(url)
        if r is None:
            for k, v in self.routes.items():
                if k.endswith('*') and url.startswith(k[:-1]):
                    r = v
                    break
        if callable(r):
            r = r(req)
        if r is None:
            raise http_error(url, 404)
        if isinstance(r, int):
            raise http_error(url, r)
        return FakeResp(r, url)


def para(sentence, n):
    return ''.join(f'<p>{sentence} Paragraph {i} adds further concrete detail for readers today.</p>' for i in range(n))


def rss_feed(items, atom=False):
    """items：[(title, link, desc, content)]；content 為 None 表示沒有內容欄。"""
    from xml.sax.saxutils import escape
    if atom:
        out = ['<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">']
        for t, l, d, c in items:
            out.append(f'<entry><title>{escape(t)}</title><link href="{l}"/>'
                       f'<published>{PUB_ISO}</published><summary>{escape(d)}</summary>'
                       + (f'<content type="html">{escape(c)}</content>' if c else '') + '</entry>')
        out.append('</feed>')
    else:
        out = ['<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
               'xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>']
        for t, l, d, c in items:
            out.append(f'<item><title>{escape(t)}</title><link>{l}</link><pubDate>{PUB_RFC}</pubDate>'
                       f'<description>{escape(d)}</description>'
                       + (f'<content:encoded><![CDATA[{c}]]></content:encoded>' if c else '') + '</item>')
        out.append('</channel></rss>')
    return ''.join(out).encode('utf-8')


def _pub_times():
    from datetime import datetime, timedelta, timezone
    tw = timezone(timedelta(hours=8))
    d = (datetime.now(tw) - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    from email.utils import format_datetime
    return format_datetime(d), d.strftime('%Y-%m-%dT%H:%M:%S+08:00')


PUB_RFC, PUB_ISO = _pub_times()

LONG_NV = ('Nvidia reported record data center revenue as TSMC expanded CoWoS packaging capacity for '
           'Blackwell GPU shipments to Microsoft and Meta.')


# ══════════════════════════════════════════════════════════════════
#  單元測試
# ══════════════════════════════════════════════════════════════════
class TestRssContent(unittest.TestCase):
    """改法 1：RSS_CONTENT_AS_FULLTEXT"""

    def _run_fetch(self, mod, feeds):
        net = FakeNet(feeds)
        with mock.patch.object(mod, 'RSS_FEEDS', [(lbl, u) for u, lbl in
                                                  [(u, 'Semiconductor') for u in feeds]]), \
                mock.patch.object(urllib.request, 'urlopen', net):
            mod._RSS_FULLTEXT.clear()
            snips = mod.fetch_rss()
        return snips, net

    def test_content_encoded_becomes_fulltext_without_fetch(self):
        mod = load_module()
        title = 'Nvidia Blackwell GPU shipments lift TSMC CoWoS demand'
        link = 'https://www.tomshardware.com/a/nvidia-blackwell'
        content = para(LONG_NV, 12)
        short_title = 'Nvidia HBM memory short note'
        short_link = 'https://www.tomshardware.com/a/short'
        feed = rss_feed([(title, link, 'Nvidia Blackwell GPU shipments are rising. ' * 8, content),
                         (short_title, short_link, 'Nvidia HBM memory note.', '<p>Nvidia HBM memory short.</p>')])
        snips, _ = self._run_fetch(mod, {'https://www.tomshardware.com/feeds/all': feed})
        self.assertEqual(len(snips), 2)
        self.assertNotIn(' | SOURCE_URL:' + link + ' — ', snips[0])     # 素材字串仍是描述格式（分流不變）
        self.assertIn(mod._norm_url(link), mod._RSS_FULLTEXT)
        self.assertNotIn(mod._norm_url(short_link), mod._RSS_FULLTEXT)   # < 600 字不算
        self.assertLessEqual(len(mod._RSS_FULLTEXT[mod._norm_url(link)]), 1100)
        net = FakeNet({})
        with mock.patch.object(urllib.request, 'urlopen', net):
            out = mod.enrich_with_full_text({'hw': list(snips), 'corp': [], 'app': []}, max_fetch=0)
        self.assertTrue(out['hw'][0].startswith('[Semiconductor] ' + title + ' | SOURCE_URL:' + link + ' — '))
        self.assertTrue(mod._FULLTEXT_ENTRY_PAT.search(out['hw'][0]))
        self.assertEqual([c for c in net.calls if 'tomshardware' in c[0]], [])   # 不另抓網頁
        self.assertEqual(mod.RUN_STATS['enriched'], 0)                            # 不佔抓取名額

    def test_atom_content(self):
        mod = load_module()
        title = 'Nvidia and TSMC GPU supply update'
        link = 'https://www.theregister.com/2026/12/08/nvidia_tsmc/'
        feed = rss_feed([(title, link, 'Nvidia TSMC GPU summary', para(LONG_NV, 10))], atom=True)
        self._run_fetch(mod, {'https://www.theregister.com/headlines.atom': feed})
        self.assertIn(mod._norm_url(link), mod._RSS_FULLTEXT)

    def test_switch_off_keeps_main(self):
        mod = load_module()
        title = 'Nvidia Blackwell GPU shipments lift TSMC CoWoS demand'
        link = 'https://www.tomshardware.com/a/x'
        desc = ('Nvidia GPU word ' * 30)
        feed = rss_feed([(title, link, desc, para(LONG_NV, 12))])
        with mock.patch.object(mod, 'RSS_CONTENT_AS_FULLTEXT', False):
            snips, _ = self._run_fetch(mod, {'https://www.tomshardware.com/feeds/all': feed})
        self.assertEqual(mod._RSS_FULLTEXT, {})
        self.assertIn(' — ' + desc[:200] + ' | SOURCE_URL:', snips[0])   # main：硬切 200 字

    def test_desc_truncate_whole_word(self):
        mod = load_module()
        text = ('alpha beta gamma delta ' * 20).strip()
        cut = mod._truncate_whole(text, 200)
        self.assertLessEqual(len(cut), 200)
        self.assertTrue(text.startswith(cut))
        self.assertTrue(text[len(cut)] == ' ')                        # 切在詞邊界
        sent = 'First sentence is here. ' * 12
        self.assertTrue(mod._truncate_whole(sent, 200).endswith('.'))
        cjk = '台積電擴產' * 60
        self.assertEqual(len(mod._truncate_whole(cjk, 200)), 200)
        self.assertEqual(mod._truncate_whole('short', 200), 'short')


class TestEnrichQuota(unittest.TestCase):
    """改法 2：ENRICH_GN_FIRST=0（名額以不重複網址計、GN 不優先）"""

    def _buckets(self):
        e = lambda n: f'[Semiconductor] Nvidia earnings item {n} — Nvidia revenue rises {n}. | SOURCE_URL:https://www.cnbc.com/a{n}'
        gn = '[gnews-chip] Nvidia earnings gn story - Reuters — Nvidia earnings gn story Reuters | SOURCE_URL:https://news.google.com/rss/articles/CBMabc'
        return {'hw': [e(1), e(2), gn], 'corp': [e(1), e(3)], 'app': []}

    def _fake_fetch(self, url, max_chars=1100, timeout=6, title=None):
        return ('Nvidia earnings revenue rises item detail. ' * 30)[:1100]

    def test_unique_url_counting(self):
        mod = load_module()
        with mock.patch.object(mod, 'fetch_article_text', side_effect=self._fake_fetch) as f, \
                mock.patch.object(mod, 'ENRICH_GN_FIRST', False):
            out = mod.enrich_with_full_text(self._buckets(), max_fetch=2)
        fetched_urls = sorted(c.args[0] for c in f.call_args_list)
        self.assertEqual(fetched_urls, ['https://www.cnbc.com/a1', 'https://www.cnbc.com/a2'])
        self.assertEqual(mod.RUN_STATS['enriched'], 2)
        # a1 在 hw 與 corp 都換成全文，只算 1 個名額
        self.assertTrue(any('a1 — ' in s for s in out['corp']))

    def test_main_behaviour_counts_duplicates_and_gn_first(self):
        mod = load_module()
        dec_calls = []

        def fake_dec(url, state):
            dec_calls.append(url)
            return 'https://www.reuters.com/x'
        with mock.patch.object(mod, 'fetch_article_text', side_effect=self._fake_fetch) as f, \
                mock.patch.object(mod, 'ENRICH_GN_FIRST', True), mock.patch.object(mod, 'GNEWS_DECODE', True), \
                mock.patch.object(mod, 'gnews_decode_limited', side_effect=fake_dec):
            mod.enrich_with_full_text(self._buckets(), max_fetch=2)
        # main：GN 先處理（解碼＋抓），之後 a1 在 hw 抓、在 corp 命中快取也計 1 → 共 3 次成功但上限 2
        self.assertEqual(dec_calls, ['https://news.google.com/rss/articles/CBMabc'])
        self.assertEqual(f.call_args_list[0].args[0], 'https://www.reuters.com/x')
        self.assertEqual(mod.RUN_STATS['enriched'], 2)
        self.assertEqual(len(f.call_args_list), 2)   # GN 1 篇＋a1 1 篇就用完名額


class TestFulltextMinChars(unittest.TestCase):
    """改法 3：FULLTEXT_MIN_CHARS"""

    def _run(self, mod, text, min_chars):
        s = ('[Semiconductor] TSMC Nvidia capacity news — Taiwan foundry expands advanced packaging lines in Chiayi '
             'and Kaohsiung to meet accelerator orders next year. | SOURCE_URL:https://www.digitimes.com/news/a1')
        with mock.patch.object(mod, 'fetch_article_text', return_value=text), \
                mock.patch.object(mod, 'FULLTEXT_MIN_CHARS', min_chars):
            mod._SOURCE_FIX_STATS['desc_only_short'] = 0
            mod._SOURCE_FIX_STATS['desc_only_ellipsis'] = 0
            out = mod.enrich_with_full_text({'hw': [s], 'corp': [], 'app': []}, max_fetch=5)
        return out['hw'][0]

    def test_short_paywall_lead_is_desc_only(self):
        mod = load_module()
        lead = ('TSMC Nvidia capacity paywall lead sentence. ' * 6)[:250]
        e = self._run(mod, lead, 400)
        self.assertFalse(mod._FULLTEXT_ENTRY_PAT.search(e))
        self.assertEqual(mod._SOURCE_FIX_STATS['desc_only_short'], 1)
        self.assertEqual(mod.RUN_STATS['headline_only']['fail_reasons'].get('too_short'), 1)
        self.assertIsNotNone(mod._material_for({'source': 'https://www.digitimes.com/news/a1', 'title': 'x'},
                                               mod._fa_index_materials({'hw': e})))

    def test_ellipsis_end_is_desc_only(self):
        mod = load_module()
        e = self._run(mod, 'TSMC Nvidia capacity real text sentence. ' * 15 + 'and then…', 400)
        self.assertFalse(mod._FULLTEXT_ENTRY_PAT.search(e))
        self.assertEqual(mod._SOURCE_FIX_STATS['desc_only_ellipsis'], 1)

    def test_long_text_is_fulltext_and_zero_restores_main(self):
        mod = load_module()
        self.assertTrue(mod._FULLTEXT_ENTRY_PAT.search(self._run(mod, 'TSMC Nvidia capacity text. ' * 30, 400)))
        lead = ('TSMC Nvidia capacity paywall lead sentence. ' * 6)[:250]
        self.assertTrue(mod._FULLTEXT_ENTRY_PAT.search(self._run(mod, lead, 0)))   # 0＝main：>80 字即全文

    def test_desc_only_flag_on_card(self):
        mod = load_module()
        lead = ('TSMC Nvidia capacity paywall lead sentence. ' * 6)[:250]
        e = self._run(mod, lead, 400)
        data = {'hw': [{'title': '台積電', 'body': 'a。b。c。', 'rating': 'core',
                        'source': 'https://www.digitimes.com/news/a1'}], 'corp': [], 'app': []}
        mod.enforce_desc_only(data, {'hw': e, 'corp': '', 'app': ''})
        self.assertTrue(data['hw'][0].get('desc_only'))
        self.assertEqual(data['hw'][0]['rating'], 'opp')


class TestPriority(unittest.TestCase):
    """改法 4：SOURCE_PRIORITY_V2"""

    def test_tables(self):
        v2 = load_module()
        old = load_module({'SOURCE_PRIORITY_V2': '0'})
        self.assertEqual(v2.HW_SOURCE_PRIORITY['theregister.com'], 0)
        self.assertEqual(v2.HW_SOURCE_PRIORITY['cnbc.com'], 1)
        self.assertEqual(v2.HW_SOURCE_PRIORITY['digitimes.com'], 1)
        self.assertEqual(v2.HW_SOURCE_PRIORITY['datacenterdynamics.com'], 1)
        self.assertEqual(old.HW_SOURCE_PRIORITY, {'gnews-chip': 0, 'tomshardware.com': 0, 'datacenterdynamics.com': 0,
                                                  'digitimes.com': 0, 'eetimes.com': 0,
                                                  'semiengineering.com': 2, 'cnbc.com': 2})
        self.assertIs(v2.BUCKET_SOURCE_PRIORITY['hw'], v2.HW_SOURCE_PRIORITY)

    def test_caps(self):
        mod = load_module()
        cn = [f'[Semiconductor] Nvidia chip story {i} — d | SOURCE_URL:https://www.cnbc.com/c{i}' for i in range(5)]
        dg = [f'[Semiconductor] TSMC Nvidia capex item {i} — d | SOURCE_URL:https://www.digitimes.com/d{i}' for i in range(6)]
        gn = [f'[gnews-dc] Nvidia data center {i} — d | SOURCE_URL:https://news.google.com/rss/articles/g{i}' for i in range(6)]
        out = mod.apply_source_caps({'hw': cn[:2], 'corp': cn + dg + gn, 'app': cn[3:]})
        cnbc_urls = {mod._snippet_url(s) for c in out for s in out[c] if 'cnbc' in s}
        self.assertEqual(len(cnbc_urls), 3)
        self.assertEqual(sum(1 for s in out['corp'] if 'digitimes' in s), 4)
        self.assertEqual(sum(1 for s in out['corp'] if 'news.google' in s), 6)   # GN 不以網域計
        self.assertEqual(out['app'], [])

    def test_route_respects_switch(self):
        mod = load_module()
        snips = [f'[CSP/CapEx] Microsoft Azure data center capex plan {i} — Microsoft capex | '
                 f'SOURCE_URL:https://www.digitimes.com/x{i}' for i in range(7)]
        mod.RUN_STATS.pop('corp_layers', None)
        self.assertEqual(sum(1 for s in mod.route_snippets(snips)['corp'] if 'digitimes' in s), 4)
        with mock.patch.object(mod, 'SOURCE_PRIORITY_V2', False):
            self.assertEqual(sum(1 for s in mod.route_snippets(snips)['corp'] if 'digitimes' in s), 7)


class TestFeedsV2(unittest.TestCase):
    """使用者決定 5：加 Becker's、移除 venturebeat"""

    def test_feed_list(self):
        v2 = load_module()
        old = load_module({'RSS_FEEDS_V2': '0'})
        urls = [u for _, u in v2.RSS_FEEDS]
        self.assertIn('https://www.beckershospitalreview.com/feed/', urls)
        self.assertFalse(any('venturebeat' in u for u in urls))
        self.assertTrue(any('venturebeat' in u for _, u in old.RSS_FEEDS))
        self.assertFalse(any('beckers' in u for _, u in old.RSS_FEEDS))
        self.assertTrue(v2._source_in_rss_feeds('https://www.beckershospitalreview.com/x')
                        if hasattr(v2, '_source_in_rss_feeds') else
                        'beckershospitalreview.com' in v2._rss_feed_hosts())


class TestAppRetryAfterGates(unittest.TestCase):
    """改法 5：APP_RETRY_AFTER_GATES"""

    def _ctx(self, n=80):
        return '\n\n'.join(f'[App/AI] Hospital AI adoption story {i} — Hospital deploys AI tool {i}. | '
                           f'SOURCE_URL:https://www.beckershospitalreview.com/s{i}' for i in range(n))

    def _card(self, src):
        return {'title': '醫院導入 AI', 'body': '某醫院導入 AI 工具。', 'rating': 'opp', 'source': src,
                'impact': 'x', 'insight': 'y'}

    def test_threshold(self):
        mod = load_module()
        self.assertEqual(mod._retry_min_candidates('app'), 10)
        self.assertEqual(mod._retry_min_candidates('hw'), 20)
        with mock.patch.object(mod, 'APP_RETRY_AFTER_GATES', False):
            self.assertEqual(mod._retry_min_candidates('app'), 20)

    def _run(self, mod, gate_effect):
        data = {'date': '2026-12-09', 'is_sunday': False, 'hw': [], 'corp': [],
                'app': [mod.make_placeholder_item('app')]}
        news = {'hw': '', 'corp': '', 'app': self._ctx()}
        mod.RUN_STATS['gate_removed'] = []
        mod.RUN_STATS['marker'] = 'keep'
        mod._SOURCE_FIX_STATS['app_retry_after_gates'] = {'triggered': False}
        prompts = []

        def fake_prompt(ctx, cat, rt, avoid_items=None, exclude_entries=None, sent_out=None):
            prompts.append(list(exclude_entries or []))
            rem = [e for e in ctx.split('\n\n') if e not in set(exclude_entries or [])]
            if sent_out is not None:
                sent_out.extend(rem[:3])
            return 'PROMPT'

        def fake_gates(d, *a):
            mod.RUN_STATS['marker'] = 'overwritten'
            mod.RUN_STATS['gate_removed'].append({'section': 'app', 'gate': 'x', 'action': 'removed'})
            gate_effect(d)
        with mock.patch.object(mod, 'make_prompt', side_effect=fake_prompt), \
                mock.patch.object(mod, 'call_groq', return_value={'app': [self._card('https://www.beckershospitalreview.com/s79')]}), \
                mock.patch.object(mod, '_post_generation_gates', side_effect=fake_gates) as g, \
                mock.patch.object(mod, '_groq_wait_window'):
            mod.retry_app_after_gates(data, news, [], [], [])
        return data, prompts, g, mod._SOURCE_FIX_STATS['app_retry_after_gates']

    def test_retry_used_after_gates(self):
        mod = load_module()
        data, prompts, g, st = self._run(mod, lambda d: None)
        self.assertTrue(st['triggered'])
        self.assertEqual(st['result'], 'used')
        self.assertEqual(g.call_count, 1)                      # 補抓結果跑完整閘門
        self.assertEqual(data['app'][0]['source'], 'https://www.beckershospitalreview.com/s79')
        self.assertTrue(len(prompts[0]) > 0)                   # 排除第一次已送過的候選
        self.assertEqual(mod.RUN_STATS['marker'], 'keep')       # 第二輪閘門統計已還原
        self.assertEqual(len(st['gate_events']), 1)

    def test_retry_removed_by_gates(self):
        mod = load_module()
        data, _, _, st = self._run(mod, lambda d: d.__setitem__('app', [mod.make_placeholder_item('app')]))
        self.assertEqual(st['result'], 'removed_by_gates')
        self.assertTrue(mod._is_placeholder(data['app'][0]))

    def test_no_retry_when_real_cards(self):
        mod = load_module()
        data = {'app': [self._card('https://www.theverge.com/a')]}
        with mock.patch.object(mod, 'call_groq') as cg:
            mod.retry_app_after_gates(data, {'app': self._ctx()}, [], [], [])
        cg.assert_not_called()


class TestParseSanitize(unittest.TestCase):
    """改法 6：非 UTF-8／非法 XML 字元清洗，單一 feed 失敗不影響其他"""

    def _feeds(self):
        bad = rss_feed([('Nvidia TSMC chip update', 'https://www.digitimes.com/n1', 'TSMC desc', None)])
        bad = bad.replace(b'TSMC desc', b'TSMC\xa1\xa6s desc & more \x0b')
        good = rss_feed([('Nvidia GPU supply chain story', 'https://www.eetimes.com/n2', 'GPU desc', None)])
        return {'https://www.digitimes.com/rss/daily.xml': bad, 'https://www.eetimes.com/feed/': good}

    def _run(self, mod):
        feeds = self._feeds()
        with mock.patch.object(mod, 'RSS_FEEDS', [('Semiconductor', u) for u in feeds]), \
                mock.patch.object(urllib.request, 'urlopen', FakeNet(feeds)):
            return mod.fetch_rss()

    def test_sanitized(self):
        mod = load_module()
        snips = self._run(mod)
        self.assertEqual(len(snips), 2)
        self.assertIn('digitimes.com/n1', snips[0])
        self.assertEqual(mod.RUN_STATS['feed_errors'], [])

    def test_switch_off_feed_lost_others_kept(self):
        mod = load_module()
        with mock.patch.object(mod, 'RSS_PARSE_SANITIZE', False):
            snips = self._run(mod)
        self.assertEqual(len(snips), 1)
        self.assertIn('eetimes.com/n2', snips[0])
        self.assertEqual(mod.RUN_STATS['feed_errors'][0]['error'], 'ParseError')


class TestNoUaRetryNoGnDecode(unittest.TestCase):
    """改法 7：移除 UA 重試、移除 GN batchexecute 解碼；GN 同事件改用直接來源"""

    def _tc(self, req):
        ua = req.get_header('User-agent') or ''
        if FULL_UA_MARK in ua:
            return rss_feed([('Nvidia GPU startup raises funding', 'https://techcrunch.com/a', 'GPU desc', None)])
        return 403

    def test_no_ua_retry(self):
        mod = load_module()
        url = 'https://techcrunch.com/category/artificial-intelligence/feed/'
        net = FakeNet({url: self._tc})
        with mock.patch.object(mod, 'RSS_FEEDS', [('CSP/CapEx', url)]), mock.patch.object(urllib.request, 'urlopen', net):
            snips = mod.fetch_rss()
        self.assertEqual(snips, [])
        self.assertEqual(len(net.calls), 1)
        self.assertEqual(mod.RUN_STATS['feed_errors'][0]['error'], 'HTTP 403')
        net2 = FakeNet({url: self._tc})
        with mock.patch.object(mod, 'RSS_FEEDS', [('CSP/CapEx', url)]), mock.patch.object(urllib.request, 'urlopen', net2), \
                mock.patch.object(mod, 'RSS_UA_RETRY', True):
            self.assertEqual(len(mod.fetch_rss()), 1)
        self.assertEqual(len(net2.calls), 2)

    def test_no_gn_decode(self):
        mod = load_module()
        self.assertFalse(mod.GNEWS_DECODE)
        gn = ('[gnews-app] Hospital AI rollout expands - Fierce — Hospital AI rollout expands Fierce | '
              'SOURCE_URL:https://news.google.com/rss/articles/CBMxyz')
        net = FakeNet({})
        with mock.patch.object(urllib.request, 'urlopen', net), \
                mock.patch.object(mod, 'decode_gnews_url', side_effect=AssertionError('不應解碼')):
            out = mod.enrich_with_full_text({'hw': [], 'corp': [], 'app': [gn]}, max_fetch=5)
        self.assertEqual(net.calls, [])
        self.assertIn(mod.HEADLINE_ONLY_TAG, out['app'][0])          # 維持標題層級處理
        self.assertFalse(mod._FULLTEXT_ENTRY_PAT.search(out['app'][0]))
        self.assertEqual(mod.RUN_STATS['headline_only']['fail_reasons'].get('gn_lead_only'), 1)

    def test_gn_same_event_prefers_direct(self):
        mod = load_module()
        gn = ('[gnews-chip] Micron raises HBM4 output for Nvidia Rubin 2026 - Reuters — x | '
              'SOURCE_URL:https://news.google.com/rss/articles/CBMa')
        direct = ('[Semiconductor] Micron raises HBM4 output for Nvidia Rubin in 2026 — Micron HBM4 details. | '
                  'SOURCE_URL:https://www.theregister.com/m')
        other = ('[gnews-chip] Intel foundry wins Apple order - Bloomberg — y | '
                 'SOURCE_URL:https://news.google.com/rss/articles/CBMb')
        with mock.patch.object(urllib.request, 'urlopen', FakeNet({})), \
                mock.patch.object(mod, 'fetch_article_text', return_value=None):
            mod._SOURCE_FIX_STATS['gn_dropped_same_event'] = 0
            out = mod.enrich_with_full_text({'hw': [gn, direct, other], 'corp': [], 'app': []}, max_fetch=5)
        self.assertEqual(len(out['hw']), 2)
        self.assertTrue(any('theregister.com/m' in s for s in out['hw']))
        self.assertTrue(any('CBMb' in s for s in out['hw']))
        self.assertEqual(mod._SOURCE_FIX_STATS['gn_dropped_same_event'], 1)

class TestReviewFixes(unittest.TestCase):
    """12-09 審查修正"""

    def _register_bucket(self, mod, n=16):
        """n 則 The Register 條目（皆有 RSS 全文），描述約 300 字。"""
        mod._RSS_FULLTEXT.clear()
        out = []
        for i in range(n):
            a, b = ['Nvidia', 'Micron', 'Intel', 'AMD', 'Microsoft', 'Google', 'Meta', 'Amazon'][i % 8], i
            title = f'{a} GPU chip supply deal number {b} with TSMC'
            link = f'https://www.theregister.com/2026/12/08/story_{i}/'
            desc = (f'{a} signed GPU chip supply deal {b} with TSMC covering packaging and wafers. ' * 4)[:280]
            mod._RSS_FULLTEXT[mod._norm_url(link)] = (title + '. ' + f'{a} TSMC GPU chip supply deal detail sentence {b}. ' * 30)[:1100]
            out.append(f'[Semiconductor] {title} — {desc} | SOURCE_URL:{link}')
        return out

    def _sent(self, mod, on, n=16, keep=True):
        snips = self._register_bucket(mod, n)
        with mock.patch.object(mod, 'RSS_CONTENT_AS_FULLTEXT', on), \
                mock.patch.object(mod, 'RSS_FULLTEXT_KEEP_COUNT', keep), \
                mock.patch.object(mod, 'fetch_article_text', return_value=None):
            mod._RSS_DESC_ALT.clear()
            b = mod.enrich_with_full_text({'hw': snips, 'corp': [], 'app': []}, max_fetch=0)
            sent = []
            _, st = mod._fit_news_context('\n\n'.join(b['hw']), 'hw', mod._category_char_budget('hw'), sent_out=sent)
        return {mod._snippet_url(e) for e in sent}, st

    def test_rss_fulltext_does_not_reduce_sent_events(self):
        mod = load_module()
        for n in (16, 8, 4):
            off, st_off = self._sent(mod, False, n)
            on, st_on = self._sent(mod, True, n)
            self.assertGreaterEqual(len(on), len(off), f'{n} 條：開 {len(on)}／關 {len(off)}')
            if n <= 8:
                self.assertGreater(st_on['full_text_sent'], 0)   # 預算有餘裕時仍會送全文
            print(f'\n  [hw {n} 條候選 KEEP_COUNT=1] RSS 全文關 送出 {len(off)}／開 送出 {len(on)}（其中全文 {st_on["full_text_sent"]}）')

    def test_keep_count_off_only_overflow_to_desc(self):
        mod = load_module()
        self.assertTrue(mod.RSS_FULLTEXT_KEEP_COUNT)
        self.assertTrue(load_module({'RSS_FULLTEXT_KEEP_COUNT': '0'}).RSS_FULLTEXT_KEEP_COUNT is False)
        for n in (16, 8, 4):
            off, _ = self._sent(mod, False, n)
            on, st = self._sent(mod, True, n, keep=False)
            on1, st1 = self._sent(mod, True, n, keep=True)
            self.assertGreater(st['full_text_sent'], 0)                       # 佔比內全文照送
            self.assertGreaterEqual(st['full_text_sent'], st1['full_text_sent'])
            self.assertEqual(st['sent'] + st['dropped'], n)
            if n == 16:
                # 超出佔比改送描述版：比「超出的仍以縮短全文延後」送得多，但可能少於全描述
                self.assertGreater(st['sent'], 0)
            print(f'\n  [hw {n} 條候選 KEEP_COUNT=0] RSS 全文關 送出 {len(off)}／開 送出 {len(on)}（其中全文 {st["full_text_sent"]}）')

    def test_desc_version_sent_but_full_kept_for_gates(self):
        mod = load_module()
        snips = self._register_bucket(mod)
        mod._RSS_DESC_ALT.clear()
        with mock.patch.object(mod, 'fetch_article_text', return_value=None):
            b = mod.enrich_with_full_text({'hw': snips, 'corp': [], 'app': []}, max_fetch=0)
        ctx = '\n\n'.join(b['hw'])
        text, st = mod._fit_news_context(ctx, 'hw', mod._category_char_budget('hw'))
        self.assertTrue(any(s in text for s in snips))             # 有條目以描述版送出
        self.assertTrue(all(mod._FULLTEXT_ENTRY_PAT.search(e) for e in b['hw']))   # news_by_cat 仍是全文

    def test_gnews_get_default_ua(self):
        mod = load_module()
        net = FakeNet({'https://news.google.com/rss/search?q=x': b'<rss/>'})
        with mock.patch.object(urllib.request, 'urlopen', net):
            mod._gnews_get('https://news.google.com/rss/search?q=x')
            with mock.patch.object(mod, 'GNEWS_BROWSER_UA', True):
                mod._gnews_get('https://news.google.com/rss/search?q=x')
        self.assertEqual(net.calls[0][1], 'Mozilla/5.0')
        self.assertIn(FULL_UA_MARK, net.calls[1][1])
        self.assertTrue(load_module(ALL_OFF).GNEWS_BROWSER_UA)

    def test_ddg_search_switch(self):
        """DDG_SEARCH=0（預設）：不呼叫 ddgs、回空結果、不拋例外；=1 行為同 main。"""
        calls = []

        class FakeDDGS:
            def news(self, q, max_results=5, timelimit='w'):
                calls.append(q)
                return [{'title': 'T', 'url': 'https://x.test/a', 'date': '2026-12-08', 'body': 'B'}]
        fake = types.ModuleType('ddgs')
        fake.DDGS = FakeDDGS
        with mock.patch.dict(sys.modules, {'ddgs': fake}):
            off = load_module({'DDG_SEARCH': '0'}, name='ddg_off')
            self.assertFalse(off.DDG_SEARCH)
            self.assertEqual(off.fetch_ddg(), [])
            self.assertEqual(off._ddgs_news('q'), [])
            st = {}
            self.assertEqual(off._alt_cands_from_ddgs('https://a.test/1', 'Nvidia Blackwell Rubin delay', set(), st), [])
            self.assertEqual(st.get('ddgs_queries', 0), 0)
            self.assertEqual(calls, [])
            on = load_module({'DDG_SEARCH': '1'}, name='ddg_on')
            self.assertTrue(on.DDG_SEARCH)
            self.assertEqual(len(on._ddgs_news('q')), 1)
            self.assertTrue(any('x.test/a' in x for x in on.fetch_ddg()))
            self.assertGreater(len(calls), 0)
        self.assertFalse(load_module({}, name='ddg_default').DDG_SEARCH)
        self.assertTrue(load_module(ALL_OFF).DDG_SEARCH)

    def test_rss_content_all_filtered_is_empty(self):
        mod = load_module()
        html = '<p>Short.</p><p><a href="/x">Related: Nvidia story link text that is long enough here</a></p><figure>caption</figure>'
        self.assertEqual(mod._rss_content_text(html), '')
        self.assertTrue(mod._rss_content_text('Plain text body without tags ' * 30).startswith('Plain'))

    def test_sanitize_keeps_cdata_and_declared_encoding(self):
        mod = load_module()
        raw = ('<?xml version="1.0" encoding="utf-8"?><rss><channel><item><title><![CDATA[AT&T &nbsp; deal]]></title>'
               '<description>x &nbsp; y & z</description></item></channel></rss>').encode() + b'\xa1'
        raw = raw.replace(b'</rss>\xa1', b'<!-- \xa1\xa6 --></rss>')
        root = mod._sanitize_parse_feed(raw, 'h')
        self.assertEqual(root.find('.//title').text, 'AT&T &nbsp; deal')
        self.assertEqual(root.find('.//description').text, 'x \xa0 y & z')
        big5 = '<?xml version="1.0" encoding="big5"?><rss><channel><item><title>台積電 & 輝達</title></item></channel></rss>'
        root2 = mod._sanitize_parse_feed(big5.encode('big5'), 'h')
        self.assertEqual(root2.find('.//title').text, '台積電 & 輝達')
        root3 = mod._sanitize_parse_feed(big5.replace(' encoding="big5"', '').encode('big5'), 'h', 'big5')
        self.assertEqual(root3.find('.//title').text, '台積電 & 輝達')

    def test_app_retry_event_dedup(self):
        mod = load_module()
        hw_card = {'title': '美光擴產 HBM4 供輝達 Rubin', 'body': '美光宣布擴大 HBM4 產能，供應輝達 Rubin 平台，預計明年量產。',
                   'insight': '關注記憶體供需', 'rating': 'opp', 'source': 'https://www.theregister.com/m'}
        dup = {'title': '美光擴產 HBM4 供輝達 Rubin 平台', 'body': '美光宣布擴大 HBM4 產能，供應輝達 Rubin 平台，預計明年量產。',
               'insight': '關注記憶體供需', 'rating': 'opp', 'source': 'https://www.reuters.com/other', 'impact': 'x'}
        fresh = {'title': '醫院導入 AI 病歷摘要', 'body': '某醫療體系導入生成式 AI 病歷摘要工具，涵蓋十家醫院。',
                 'insight': '觀察導入成效', 'rating': 'opp', 'source': 'https://www.beckershospitalreview.com/s',
                 'impact': 'y'}
        ctx = '\n\n'.join(f'[App/AI] Hospital AI adoption story {i} — Hospital deploys AI tool {i}. | '
                           f'SOURCE_URL:https://www.beckershospitalreview.com/s{i}' for i in range(80))
        for items, expect in (([dup], 'removed_by_gates'), ([dup, fresh], 'used')):
            data = {'date': '2026-12-09', 'is_sunday': False, 'hw': [dict(hw_card)], 'corp': [],
                    'app': [mod.make_placeholder_item('app')]}
            mod._SOURCE_FIX_STATS['app_retry_after_gates'] = {'triggered': False}
            with mock.patch.object(mod, 'make_prompt', return_value='P'), \
                    mock.patch.object(mod, 'call_groq', return_value={'app': [dict(x) for x in items]}), \
                    mock.patch.object(mod, '_post_generation_gates'), mock.patch.object(mod, '_groq_wait_window'):
                mod.retry_app_after_gates(data, {'app': ctx}, [], [], [])
            st = mod._SOURCE_FIX_STATS['app_retry_after_gates']
            self.assertEqual(st['result'], expect)
            self.assertGreaterEqual(st['cross_event_removed'], 1)
            if expect == 'used':
                self.assertEqual([x['source'] for x in data['app']], ['https://www.beckershospitalreview.com/s'])


# ══════════════════════════════════════════════════════════════════
#  端到端：假 RSS／假網頁／假 Groq 跑整支腳本（DRY_RUN）
# ══════════════════════════════════════════════════════════════════
RUNNER = r'''
import sys, os, io, re, json, types, time, runpy, email.message, urllib.request, urllib.error
sys.path.insert(0, os.environ['FIX_DIR'])
import fixtures
time.sleep = lambda s: None
m = types.ModuleType('groq')
class APIStatusError(Exception):
    status_code = 500
class _Msg:
    def __init__(self, c): self.content = c
class _Choice:
    def __init__(self, c): self.message = _Msg(c); self.finish_reason = 'stop'
class _Resp:
    def __init__(self, c): self.choices = [_Choice(c)]; self.usage = None
class _Comp:
    def create(self, **kw):
        return _Resp(fixtures.fake_llm(kw.get('messages') or []))
class _Chat:
    completions = _Comp()
class Groq:
    def __init__(self, *a, **k): self.chat = _Chat()
m.Groq = Groq; m.APIStatusError = APIStatusError
sys.modules['groq'] = m
sys.modules['ddgs'] = None
sys.modules['duckduckgo_search'] = None
urllib.request.urlopen = fixtures.FakeNet()
sys.argv = [sys.argv[1], '--force']
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit:
    pass
'''

FIXTURES = r'''
import io, re, json, email.message, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape
TW = timezone(timedelta(hours=8))
_D = (datetime.now(TW) - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
PUB_RFC, PUB_ISO = format_datetime(_D), _D.strftime('%Y-%m-%dT%H:%M:%S+08:00')

def para(s, n):
    return ''.join('<p>%s Paragraph %d adds further concrete detail for readers today.</p>' % (s, i) for i in range(n))

def rss(items, atom=False):
    if atom:
        o = ['<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">']
        for t, l, d, c in items:
            o.append('<entry><title>%s</title><link href="%s"/><published>%s</published><summary>%s</summary>%s</entry>'
                     % (escape(t), l, PUB_ISO, escape(d), ('<content type="html">%s</content>' % escape(c)) if c else ''))
        o.append('</feed>')
    else:
        o = ['<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>']
        for t, l, d, c in items:
            src = ''
            if 'news.google.com' in l:
                src = '<source url="https://www.reuters.com">Reuters</source>'
            o.append('<item><title>%s</title><link>%s</link><pubDate>%s</pubDate><description>%s</description>%s%s</item>'
                     % (escape(t), l, PUB_RFC, escape(d), src, ('<content:encoded><![CDATA[%s]]></content:encoded>' % c) if c else ''))
        o.append('</channel></rss>')
    return ''.join(o).encode('utf-8')

TOPICS = [
 ('Nvidia', 'Blackwell GPU orders', 'TSMC CoWoS capacity'),
 ('Micron', 'HBM4 memory output', 'Nvidia Rubin platform'),
 ('Microsoft', 'Azure data center capex', '$80 billion investment'),
 ('Intel', 'foundry 18A wafer', 'Apple order'),
 ('AMD', 'MI400 accelerator revenue', 'OpenAI deal'),
 ('Meta', 'Hyperion data center', 'Louisiana power'),
 ('Google', 'TPU Ironwood chips', 'Anthropic cloud'),
 ('Amazon', 'Trainium3 servers', 'AWS capex'),
 ('SK Hynix', 'HBM revenue record', 'Nvidia supply'),
 ('Samsung foundry', '2nm yield', 'Tesla AI chip'),
 ('Hospital', 'AI scribe rollout', 'Epic integration'),
 ('Bank', 'agentic AI adoption', 'fraud detection'),
]

def title_of(host, i):
    a, b, c = TOPICS[i % len(TOPICS)]
    return '%s %s lift %s as %s reports (%d)' % (a, b, c, host.split('.')[-2].capitalize(), i)

def body_of(t):
    s = t + ' The company said shipments rose and analysts expect further growth in the next quarter.'
    return para(s, 12)

FEEDS = {}
ARTICLES = {}
def feed(url, host, n, atom=False, content=False, desc_long=False, status=None, ua_gate=False, bad=False, article='long'):
    items = []
    for i in range(n):
        t = title_of(host, i)
        link = 'https://www.%s/2026/story-%d' % (host, i)
        d = (t + '. ' + 'Further reporting adds context on supply, pricing and demand. ' * (6 if desc_long else 1))
        items.append((t, link, d, body_of(t) if content else None))
        ARTICLES[link] = article
    body = rss(items, atom)
    if bad:
        body = body.replace(b'</description>', b' it\xa1\xa6s & more</description>', 1)
    FEEDS[url] = ('ua' if ua_gate else status) or body
    if ua_gate:
        FEEDS[url + '#body'] = body

feed('https://semiengineering.com/feed/', 'semiengineering.com', 3, content=True)
feed('https://www.eetimes.com/feed/', 'eetimes.com', 3)
feed('https://www.digitimes.com/rss/daily.xml', 'digitimes.com', 8, bad=True, article='paywall')
feed('https://www.theregister.com/headlines.atom', 'theregister.com', 5, atom=True, content=True)
feed('https://www.cnbc.com/id/19854910/device/rss/rss.html', 'cnbc.com', 6)
feed('https://www.datacenterdynamics.com/en/rss/', 'datacenterdynamics.com', 3, article=403)
feed('https://techcrunch.com/category/artificial-intelligence/feed/', 'techcrunch.com', 3, ua_gate=True)
feed('https://feeds.arstechnica.com/arstechnica/technology-lab', 'arstechnica.com', 2)
feed('https://www.theverge.com/rss/ai-artificial-intelligence/index.xml', 'theverge.com', 3, content=True)
FEEDS['https://venturebeat.com/category/ai/feed/'] = 429
feed('https://spectrum.ieee.org/feeds/topic/artificial-intelligence.rss', 'spectrum.ieee.org', 2, desc_long=True)
feed('https://www.technologyreview.com/feed/', 'technologyreview.com', 3, content=True)
feed('https://www.datacenterknowledge.com/rss.xml', 'datacenterknowledge.com', 3)
feed('https://www.tomshardware.com/feeds/all', 'tomshardware.com', 4, content=True)
feed('https://www.beckershospitalreview.com/feed/', 'beckershospitalreview.com', 4, content=True)
for lbl in ('chip', 'dc', 'app'):
    pass
GN = {}
def gn_feed(key, n, offset):
    items = []
    for i in range(n):
        t = title_of('reuters.com', i + offset) + ' - Reuters'
        aid = 'CBM%s%d' % (key, i)
        link = 'https://news.google.com/rss/articles/' + aid
        items.append((t, link, t, None))
        GN[aid] = 'https://www.reuters.com/tech/%s-%d' % (key, i)
        ARTICLES[GN[aid]] = 'long'
    return rss(items)
FEEDS['https://news.google.com/rss/search?q=AI+chip+OR+semiconductor+when:1d&hl=en-US&gl=US&ceid=US:en'] = gn_feed('chip', 3, 0)
FEEDS['https://news.google.com/rss/search?q=%22data+center%22+AI+when:1d&hl=en-US&gl=US&ceid=US:en'] = gn_feed('dc', 3, 2)
FEEDS['https://news.google.com/rss/search?q=AI+adoption+enterprise+OR+healthcare+OR+fintech+when:1d&hl=en-US&gl=US&ceid=US:en'] = gn_feed('app', 3, 10)

class Resp(io.BytesIO):
    def __init__(self, b, url):
        super().__init__(b); self.status = 200; self._u = url; self.headers = email.message.Message()
    def geturl(self): return self._u
    def __enter__(self): return self
    def __exit__(self, *a): self.close()

def err(url, code):
    return urllib.error.HTTPError(url, code, 'err', email.message.Message(), io.BytesIO(b''))

def article_html(url, kind):
    t = None
    m = re.search(r'story-(\d+)$', url)
    host = re.sub(r'^https?://(www\.)?', '', url).split('/')[0]
    if m:
        t = title_of(host, int(m.group(1)))
    else:
        for aid, u in GN.items():
            if u == url:
                k = re.match(r'CBM([a-z]+)(\d+)', aid)
                off = {'chip': 0, 'dc': 2, 'app': 10}[k.group(1)]
                t = title_of('reuters.com', int(k.group(2)) + off)
    if kind == 'paywall':
        txt = '<article><p>%s. The report details new orders and pricing for the coming quarter.</p></article>' % t
    else:
        txt = '<article>' + body_of(t) + '</article>'
    return ('<html><head><meta property="og:type" content="article"></head><body>%s</body></html>' % txt).encode()

class FakeNet:
    def __call__(self, req, timeout=None, **kw):
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        ua = (req.get_header('User-agent') or '') if isinstance(req, urllib.request.Request) else ''
        data = req.data if isinstance(req, urllib.request.Request) else None
        if url in FEEDS:
            v = FEEDS[url]
            if v == 'ua':
                if 'Chrome/124.0' in ua:
                    return Resp(FEEDS[url + '#body'], url)
                raise err(url, 403)
            if isinstance(v, int):
                raise err(url, v)
            return Resp(v, url)
        m = re.match(r'https://news\.google\.com/(?:rss/)?articles/([^?/#]+)', url)
        if m and m.group(1) in GN:
            return Resp(('<div data-n-a-sg="SG%s" data-n-a-ts="1700000000"></div>' % m.group(1)).encode(), url)
        if url.startswith('https://news.google.com/_/DotsSplashUi/data/batchexecute'):
            aid = re.search(r'CBM[a-z]+\d+', urllib.parse.unquote_plus(data.decode())).group(0)
            inner = json.dumps(['garturlres', GN[aid], 1])
            return Resp((")]}'\n\n" + json.dumps([['wrb.fr', 'Fbv4je', inner, None, None, None, 'generic']])).encode(), url)
        base = url.split('#')[0]
        if base in ARTICLES:
            kind = ARTICLES[base]
            if isinstance(kind, int):
                raise err(url, kind)
            return Resp(article_html(base, kind), url)
        raise err(url, 404)

import urllib.parse

def fake_llm(messages):
    sysm = messages[0]['content'] if messages else ''
    user = messages[-1]['content'] if messages else ''
    if 'noise 鐵律' not in sysm:
        return '{}'
    items = []
    for line in user.split('\n'):
        u = re.search(r'SOURCE_URL:(\S+)', line)
        mt = re.match(r'^(?:\[[^\]]+\]\s*)+(.*?)(?: — | \| SOURCE_URL:)', line)
        if u and mt:
            t = mt.group(1).strip()
            items.append({'title': t[:60], 'body': t + '。相關內容依素材所述。', 'rating': 'opp',
                          'source': u.group(1), 'impact': '供應鏈影響：' + t[:20], 'insight': '注意：' + t[:20],
                          'chain': [{'label': '晶片供應商'}, {'label': '雲端服務業者'}]})
        if len(items) >= 2:
            break
    return json.dumps({'hw': items, 'corp': items, 'app': items, 'glossary_new': []}, ensure_ascii=False)
'''


def _norm_output(obj):
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    s = re.sub(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:?\d{2}|Z)?', '<ts>', s)
    s = re.sub(r'"(started_at|generated_at|elapsed_sec|duration_sec)": [^,}]+', r'"\1": "<x>"', s)
    s = re.sub(r'(/[^"\s]*?/e2e_[a-z0-9_]+)', '<tmp>', s)
    return json.loads(s)


class EndToEnd(unittest.TestCase):
    tmp = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='aitracker_src_')
        cls.fix = os.path.join(cls.tmp, 'fix')
        os.makedirs(cls.fix)
        with open(os.path.join(cls.fix, 'fixtures.py'), 'w', encoding='utf-8') as f:
            f.write(FIXTURES)
        with open(os.path.join(cls.fix, 'runner.py'), 'w', encoding='utf-8') as f:
            f.write(RUNNER)
        main_src = subprocess.run(['git', 'show', 'origin/main:scripts/update_data.py'], cwd=ROOT,
                                  capture_output=True, check=True).stdout
        cls.main_src = main_src
        with open(SCRIPT, 'rb') as f:
            cls.cur_src = f.read()

    @classmethod
    def tearDownClass(cls):
        if os.environ.get('KEEP_E2E'):
            print('E2E 暫存保留於', cls.tmp)
            return
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _run(self, name, src, env):
        d = os.path.join(self.tmp, 'e2e_' + name)
        shutil.copytree(os.path.join(ROOT, 'scripts'), os.path.join(d, 'scripts'),
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(os.path.join(ROOT, 'data'), os.path.join(d, 'data'))
        shutil.copy(os.path.join(ROOT, 'ai_tracker_v6.html'), d)
        with open(os.path.join(d, 'scripts', 'update_data.py'), 'wb') as f:
            f.write(src)
        out = os.path.join(d, 'out')
        e = {k: v for k, v in os.environ.items() if k not in SWITCH_NAMES}
        e.update({'DRY_RUN': '1', 'DRY_RUN_DIR': out, 'GROQ_API_KEY': 'fake', 'FIX_DIR': self.fix,
                  'PYTHONHASHSEED': '0'})
        for k in ('GMAIL_USER', 'GMAIL_APP_PASSWORD', 'NOTION_TOKEN', 'NOTION_DB_ID', 'GIST_TOKEN', 'GH_TOKEN'):
            e.pop(k, None)
        e.update(env)
        p = subprocess.run([sys.executable, os.path.join(self.fix, 'runner.py'),
                            os.path.join(d, 'scripts', 'update_data.py')],
                           cwd=d, env=e, capture_output=True, text=True, timeout=600)
        with open(os.path.join(d, 'log.txt'), 'w', encoding='utf-8') as f:
            f.write(p.stdout + '\n----STDERR----\n' + p.stderr)
        files = sorted(os.listdir(out)) if os.path.isdir(out) else []
        self.assertTrue(files, f'{name}：沒有 DRY_RUN 結果，log 尾段：\n{(p.stdout + p.stderr)[-3000:]}')
        with open(os.path.join(out, files[-1]), encoding='utf-8') as f:
            res = json.load(f)
        return res, p.stdout

    def _diff(self, a, b, path=''):
        if type(a) != type(b):
            return [path]
        if isinstance(a, dict):
            out = []
            for k in sorted(set(a) | set(b)):
                if k not in a or k not in b:
                    out.append(f'{path}.{k}')
                else:
                    out += self._diff(a[k], b[k], f'{path}.{k}')
            return out
        if isinstance(a, list):
            if len(a) != len(b):
                return [path + '[len]']
            out = []
            for i, (x, y) in enumerate(zip(a, b)):
                out += self._diff(x, y, f'{path}[{i}]')
            return out
        return [] if a == b else [path]

    def test_all_switches_off_equals_main_and_detects_mutation(self):
        res_main, log_main = self._run('main', self.main_src, {})
        res_off, log_off = self._run('off', self.cur_src, ALL_OFF)
        n_main, n_off = _norm_output(res_main), _norm_output(res_off)
        diff = self._diff(n_main, n_off)
        self.assertEqual(diff, [], f'開關全關與 main 不同：{diff[:20]}')
        # 素材確實走過關鍵路徑（避免「兩邊都空」的假相等）
        rs = n_main['run_stats']
        self.assertGreater(rs['enriched'], 0)
        self.assertGreater(rs['gnews_decode']['ok'], 0)                  # main 有解碼
        self.assertIn('techcrunch.com', json.dumps(n_main['news_by_cat']))  # main 的 UA 重試抓回 TechCrunch
        self.assertTrue(any(e.get('host') == 'www.digitimes.com' for e in rs['feed_errors']))  # main 的 Digitimes 解析失敗
        self.assertTrue(n_main['data']['hw'] or n_main['data']['corp'])
        self.assertNotIn('source_fix', rs)
        # 故意改一處（描述截斷 200→199）：比對必須抓到差異
        mutated = self.cur_src.replace(b"desc = re.sub(r'<[^>]+>', '', desc)[:200]",
                                       b"desc = re.sub(r'<[^>]+>', '', desc)[:199]")
        self.assertNotEqual(mutated, self.cur_src)
        res_mut, _ = self._run('mut', mutated, ALL_OFF)
        self.assertNotEqual(self._diff(n_main, _norm_output(res_mut)), [], '比對沒抓到故意改的差異')

    def test_new_defaults_end_to_end(self):
        res, log = self._run('new', self.cur_src, {})
        rs = res['run_stats']
        sf = rs['source_fix']
        nb = json.dumps(res['news_by_cat'], ensure_ascii=False)
        self.assertEqual(rs['gnews_decode'].get('attempted', 0), 0)        # 不解碼
        self.assertNotIn('techcrunch.com/2026', nb)                         # 不換 UA
        self.assertIn('digitimes.com/2026', nb)                              # 解析清洗後 Digitimes 回來
        self.assertIn('www.digitimes.com', sf['parse_sanitized'])
        self.assertIn('beckershospitalreview.com', nb)
        self.assertGreater(sf['enrich']['rss_content_unique'], 0)
        self.assertGreater(sf['desc_only_judged'], 0)                       # Digitimes 付費牆前導句
        self.assertTrue(any(v.get('full_rss_content') for v in sf['by_domain'].values()))
        self.assertIn('app_retry_after_gates', sf)
        self.assertNotIn('digitimes.com/2026/story-0 — ', nb)                # 前導句不當全文


if __name__ == '__main__':
    unittest.main()
