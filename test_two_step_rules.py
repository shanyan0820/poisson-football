import os, sys, unittest
_LOCAL_ROOT = '/home/user/Doubao/chats/38418163557338370/poisson-football'
# 云主机上补一个兜底路径；必须 append，否则会把仓库里更新的同名模块遮住。
if os.path.isdir(_LOCAL_ROOT) and _LOCAL_ROOT not in sys.path:
    sys.path.append(_LOCAL_ROOT)
import two_step_rules as T

class TestMatch(unittest.TestCase):
    def test_rule1(self):
        # 主让0.25，受方低水，水差0.25
        self.assertEqual(T.match_rule(-0.25, 0.95, 0.70), 1)
    def test_rule2(self):
        self.assertEqual(T.match_rule(-0.25, 0.77, 1.02), 2)
    def test_rule5(self):
        self.assertEqual(T.match_rule(-0.50, 0.95, 0.80), 5)
    def test_rule22(self):
        self.assertEqual(T.match_rule(1.50, 0.95, 0.80), 22)
    def test_flat_line(self):
        self.assertIsNone(T.match_rule(0.0, 0.80, 1.00))
    def test_band_gap(self):
        # 主让0.75 受方低水 0.26 落在 0.25-0.30 空档
        self.assertIsNone(T.match_rule(-0.75, 0.70, 0.96))
    def test_low_gap(self):
        # 水差 0.08 < 全局下限 0.10
        self.assertIsNone(T.match_rule(-0.50, 0.90, 0.98))

class TestJudge(unittest.TestCase):
    def test_league(self):
        self.assertEqual(T.judge('T1', -0.50, 1.80, 2.00)['status'], 'league')
    def test_ok_side(self):
        v = T.judge('F1', -0.50, 1.95, 1.80)
        self.assertEqual(v['side'], 'away')
        self.assertEqual(v['rule'], 5)
    def test_no_rule(self):
        v = T.judge('E0', -2.25, 1.90, 2.00)
        self.assertEqual(v['status'], 'no_rule')

class TestHint(unittest.TestCase):
    def test_whole(self):
        self.assertEqual(T.late_hint(9, -0.75, -0.50, 0.75, 0.90)['tier'], 'maintain')
    def test_state_hit(self):
        self.assertEqual(T.late_hint(2, -0.25, -0.25, 0.77, 0.85)['tier'], 'maintain')
    def test_state_miss(self):
        self.assertEqual(T.late_hint(2, -0.25, -0.50, 0.77, 0.85)['tier'], 'drop')
    def test_rule1_flat_any(self):
        self.assertEqual(T.late_hint(1, -0.25, -0.25, 0.75, 0.70)['tier'], 'maintain')
        self.assertEqual(T.late_hint(1, -0.25, -0.50, 0.75, 0.80)['tier'], 'drop')
    def test_reverse(self):
        self.assertEqual(T.late_hint(18, -1.00, -1.25, 0.85, 0.92)['tier'], 'reverse')
    def test_no_exec(self):
        self.assertEqual(T.late_hint(17, -1.00, -1.00, 0.80, 0.90)['tier'], 'drop')

class TestLabel(unittest.TestCase):
    def test_maintain_label(self):
        v = T.late_hint(5, -0.50, -0.50, 0.86, 0.95, buy_team='阿森纳', other_team='布莱顿')
        self.assertEqual(v['tier'], 'maintain'); self.assertEqual(v['label'], '维持 阿森纳')
    def test_reverse_label(self):
        v = T.late_hint(18, -1.00, -1.25, 0.85, 0.92, buy_team='里昂', other_team='摩纳哥')
        self.assertEqual(v['tier'], 'reverse'); self.assertEqual(v['label'], '反手 摩纳哥')
    def test_drop_label(self):
        v = T.late_hint(5, -0.50, -0.75, 0.95, 0.86, buy_team='阿森纳', other_team='布莱顿')
        self.assertEqual(v['label'], '放弃')

if __name__ == '__main__':
    unittest.main(verbosity=1)
