"""
Tests that hybrid/risk_hybrid.py gives the same results as Axioma Portfolio
Optimizer (APO), by running the checks of sql/test_sql.py on it: the six
cases in ax_risk_analytics-main/tests/data, compared with the library's
tolerance. Jordan's project is only read, never changed.

These run live in Snowflake. Run from the root folder:

    python "hybrid/test_hybrid.py"

The role only needs SELECT on FOREMART_PROD.EQUITY_RISK_MODELS_DATA.
"""

import os
import sys
import unittest

sys.dont_write_bytecode = True

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'sql'), os.path.join(ROOT, 'hybrid')]

import risk_hybrid  # noqa: E402
import test_sql  # noqa: E402


class TestHybridMatchesApo(test_sql.TestSqlMatchesApo):

    analytics = staticmethod(risk_hybrid.run)


if __name__ == '__main__':
    unittest.main()
