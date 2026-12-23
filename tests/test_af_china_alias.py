"""12-23 analysis_fill 中國別名補漏（在華／中資／中企／chinese）單元測試：不連網、不呼叫 Groq。
執行：python3 -m unittest discover -s tests -v"""
import os, sys, unittest, importlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
ud = importlib.import_module('update_data')

# 12-23 corp 卡（digitimes a20261222VL226，被 analysis_fill 以「impact 名稱 中國 不在 title/body」整卡刪除）
TITLE = '美國許可將於12月31日到期　三星與SK hynix在華升級記憶體產能計畫成疑'
BODY = '三星與SK hynix在華記憶體廠的設備許可將於12月31日到期，NAND 產線升級計畫可能延後。'
IMPACT = '三星與SK hynix在中國的 NAND 產線升級若延後，記憶體設備出貨 ↓，全球 NAND 供給擴張放緩。'
OLD_CN = ('china', '大陸', '陸廠')


class TestChinaAlias(unittest.TestCase):
    def test_1223_card_now_passes(self):
        self.assertIsNone(ud._af_check_text('impact', IMPACT, TITLE + '\n' + BODY))

    def test_1223_card_failed_before(self):
        names = dict(ud._AF_ZH_NAMES)
        names['中國'] = OLD_CN
        with mock.patch.object(ud, '_AF_ZH_NAMES', names):
            r = ud._af_check_text('impact', IMPACT, TITLE + '\n' + BODY)
        self.assertIsNotNone(r)
        self.assertIn('中國', r)

    def test_other_aliases(self):
        imp = '中國記憶體需求若轉向本土供應商，海外 NAND 廠商在當地市占 ↓，價格競爭加劇。'
        for src in ('中資基金入股記憶體廠\n中資基金宣布入股一家 NAND 廠。',
                    '中企擴大採購 NAND\n多家中企宣布擴大採購。',
                    'Chinese buyers boost NAND orders\nChinese buyers placed more NAND orders.'):
            with self.subTest(src=src[:12]):
                self.assertIsNone(ud._af_check_text('impact', imp, src))

    def test_washington_not_china(self):
        """「在華盛頓」「在華府」是美國，不可讓「中國」通過。"""
        imp = '中國記憶體需求若轉向本土供應商，海外 NAND 廠商在當地市占 ↓，價格競爭加劇。'
        for src in ('官員在華盛頓說明 NAND 管制\n官員在華盛頓舉行記者會說明 NAND 管制。',
                    '官員在華府說明 NAND 管制\n官員在華府說明 NAND 管制。'):
            with self.subTest(src=src[:8]):
                self.assertIsNotNone(ud._af_check_text('impact', imp, src))

    def test_still_needs_source_support(self):
        src = '三星擴產 NAND\n三星宣布擴產 NAND。'
        self.assertIsNotNone(ud._af_check_text('impact', IMPACT.replace('SK hynix', '三星'), src))

    def test_flag_off_keeps_old_aliases(self):
        """AF_GENERIC_EXT=0 時中國別名維持舊清單（重新載入模組驗證）。"""
        with mock.patch.dict(os.environ, {'AF_GENERIC_EXT': '0'}):
            m = importlib.reload(ud)
            self.assertEqual(m._AF_ZH_NAMES['中國'], OLD_CN)
        importlib.reload(ud)
        self.assertIn('在華', ud._AF_ZH_NAMES['中國'])


if __name__ == '__main__':
    unittest.main()
