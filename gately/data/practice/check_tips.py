"""The practice run's check: the totals must be right. It only reads; it changes no files."""
import sys

sys.dont_write_bytecode = True

from tips import total  # noqa: E402

EXPECTED = ((50, 20, 60.0), (80, 15, 92.0), (20, 10, 22.0))
problems = [f"total({bill}, {percent}) gives {total(bill, percent)}, it should be {want}"
            for bill, percent, want in EXPECTED if round(total(bill, percent), 2) != want]
if problems:
    print("\n".join(problems))
    sys.exit(1)
print("ok")
