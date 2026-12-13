# Semgrep rule fixture for lp-no-skip (CLAUDE.md section 5.6: never skip or xfail a test).
import pytest


# ruleid: lp-no-skip
@pytest.mark.skip(reason="flaky")
def test_a():
    pass


# ruleid: lp-no-skip
@pytest.mark.skipif(True, reason="windows")
def test_b():
    pass


# ruleid: lp-no-skip
@pytest.mark.xfail(reason="known bug")
def test_c():
    pass


def test_d():
    # ruleid: lp-no-skip
    pytest.skip("not today")


def test_e():
    # ruleid: lp-no-skip
    pytest.importorskip("duckdb")


def test_f():
    # ruleid: lp-no-skip
    pytest.xfail("later")


# ok: lp-no-skip
@pytest.mark.parametrize("x", [1, 2])
def test_g(x):
    # ok: lp-no-skip
    pytest.fail("explicit failure is allowed")
