# Semgrep rule fixture for lp-no-implicit-round.
from decimal import ROUND_HALF_EVEN, Decimal

value = Decimal("2.345")
# ruleid: lp-no-implicit-round
a = round(value, 2)
# ruleid: lp-no-implicit-round
b = round(value)
# ruleid: lp-no-implicit-round
c = value.quantize(Decimal("0.01"))
# ok: lp-no-implicit-round
d = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
