# -*- coding: utf-8 -*-
"""官方开奖时刻口径：双色球每周二、四、日 21:15；超级大乐透每周一、三、六 21:25。"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import lottery_sim as E


class DrawClockTests(unittest.TestCase):
    def tearDown(self):
        E.set_game("ssq")

    def test_ssq_official_schedule(self):
        E.set_game("ssq")
        self.assertEqual(E.SP.schedule["draw_clock"], "21:15")
        self.assertEqual(sorted(E.SP.draw_weekdays), [1, 3, 6])
        self.assertEqual(E.SP.gate_hour, 22)

    def test_dlt_official_schedule(self):
        E.set_game("dlt")
        self.assertEqual(E.SP.schedule["draw_clock"], "21:25")
        self.assertEqual(sorted(E.SP.draw_weekdays), [0, 2, 5])
        self.assertEqual(E.SP.gate_hour, 22)


if __name__ == "__main__":
    unittest.main()
