"""Writes index.html: a table of totals from tips.py. Run it after changing tips.py."""
import sys

sys.dont_write_bytecode = True

from tips import total  # noqa: E402

BILLS = (20, 50, 80)
PERCENTS = (10, 15, 20)

rows = "".join(
    "<tr><th scope='row'>$%.2f</th>%s</tr>" % (bill, "".join("<td>$%.2f</td>" % total(bill, p) for p in PERCENTS))
    for bill in BILLS)
heads = "".join("<th scope='col'>%d%% tip</th>" % p for p in PERCENTS)
page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tip calculator</title>
<style>
body{{margin:0;background:#F6F5F1;color:#1B1D21;font:17px/1.5 -apple-system,'Helvetica Neue',sans-serif}}
main{{max-width:560px;margin:0 auto;padding:48px 20px}}
h1{{font-size:28px;margin:0 0 6px}}
p{{color:#4A4D55;margin:0 0 24px}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #E4E4E0;border-radius:14px;overflow:hidden}}
th,td{{padding:14px 16px;text-align:right;border-top:1px solid #EFEFEA}}
thead th{{border-top:0;font-size:14px;color:#6E7079;font-weight:600}}
tbody th{{text-align:left;font-weight:600}}
</style>
</head>
<body>
<main>
<h1>Tip calculator</h1>
<p>What to pay in total, for each bill and tip.</p>
<table>
<thead><tr><th scope="col">Bill</th>{heads}</tr></thead>
<tbody>{rows}</tbody>
</table>
</main>
</body>
</html>
"""
with open("index.html", "w", encoding="utf-8") as stream:
    stream.write(page)
print("wrote index.html")
