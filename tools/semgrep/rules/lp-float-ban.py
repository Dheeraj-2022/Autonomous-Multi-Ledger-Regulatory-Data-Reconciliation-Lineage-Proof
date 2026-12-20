# Semgrep rule fixture for lp-float-ban (run: python -m tools.semgrep --test).
# Intentionally violates the engineering law; excluded from ruff/mypy/pytest.
import json
import math
from decimal import Decimal

import pyarrow as pa

# ruleid: lp-float-ban
x = 1.5
# ruleid: lp-float-ban
big = 1e3
# ruleid: lp-float-ban
half = .5
# ruleid: lp-float-ban
y = float("1.2")
# ruleid: lp-float-ban
z: float = 0


# ruleid: lp-float-ban
def ratio() -> float:
    return 0


# ruleid: lp-float-ban
def scale(amount: float) -> Decimal:
    return Decimal(0)


# ruleid: lp-float-ban
maybe: list[float] = []


def draws(rng):
    # ruleid: lp-float-ban
    a = rng.random()
    # ruleid: lp-float-ban
    b = rng.uniform(1, 2)
    # ruleid: lp-float-ban
    c = rng.gauss(0, 1)
    # ruleid: lp-float-ban
    d = rng.choices([1, 2], weights=[1, 1])
    # ok: lp-float-ban
    e = rng.randint(1, 2)
    # ok: lp-float-ban
    f = rng.randrange(10)
    return a, b, c, d, e, f


# ruleid: lp-float-ban
total = math.fsum([1, 2])
# ruleid: lp-float-ban
col = pa.float64()
# ruleid: lp-float-ban
parsed = json.loads("1.5")
# ok: lp-float-ban
parsed_ok = json.loads("1.5", parse_float=Decimal)
# ok: lp-float-ban
amount = Decimal("1.5")
# ok: lp-float-ban
label = "1.5"
# ok: lp-float-ban
count = 15
# ok: lp-float-ban
version_like = "v1.2.3"


def es6_prefix(digits):
    # ok: lp-float-ban
    return "0." + "0" * 3 + digits


# ruleid: lp-float-ban
interpolated = f"{2.5}"
