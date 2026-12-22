#!/usr/bin/env python3
"""Flag possible Home Depot clearance / penny candidates for a chosen store.

Setup:  pip install requests
        set the SERPAPI_KEY environment variable (key from serpapi.com)
Use:    python penny_finder.py                          # Lower Paxton, 17112
        python penny_finder.py --zip 17050 --store 1234 # save and use another area
        python penny_finder.py --zip 17050              # remembered afterwards
        python penny_finder.py --watch skus.txt         # one Internet # per line
        python penny_finder.py --every 12               # repeat every 12 hours
"""
import argparse, csv, json, os, re, sys, time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORES, HISTORY, RESULTS = HERE / "stores.json", HERE / "history.json", HERE / "results.csv"
TERMS = ["clearance", "seasonal christmas", "christmas lights", "discontinued",
         "tools clearance", "lighting clearance", "garden clearance", "hardware clearance"]

# Rough department guesses from words in the title. Order matters: first match wins.
AREAS = [
    (r"christmas|holiday|wreath|garland|ornament|inflatable", "Seasonal area / Garden Center"),
    (r"patio|grill|planter|mower|trimmer|blower|hose|soil|garden|solar|path light|landscape", "Garden Center / outside"),
    (r"drill|saw|wrench|socket|hammer|tool|battery|sander", "Tools"),
    (r"light|lamp|chandelier|sconce|ceiling fan|bulb", "Lighting / Electrical"),
    (r"faucet|toilet|shower|sink|valve|pipe|water heater", "Plumbing / Bath"),
    (r"paint|stain|caulk|primer|sealant", "Paint"),
    (r"screw|nail|anchor|hinge|lock|knob|bolt", "Hardware"),
    (r"tile|floor|rug|vinyl plank", "Flooring"),
]

def location(p):
    if p.get("aisle"):
        bay = f", bay {p['bay']}" if p.get("bay") else ""
        return f"Aisle {p['aisle']}{bay} (from store data)"
    title = str(p.get("title", "")).lower()
    for words, area in AREAS:
        if re.search(rf"\b(?:{words})", title):
            return f"ESTIMATE: {area}"
    return "ESTIMATE: unknown, check the clearance endcaps"

def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default

def api(params):
    import requests
    r = requests.get("https://serpapi.com/search.json",
                     params={**params, "api_key": os.environ["SERPAPI_KEY"]}, timeout=60)
    r.raise_for_status()
    data = r.json()
    if "hasn't returned any results" in data.get("error", ""):
        print("No results:", params.get("q") or params.get("product_id"))
        return {}
    if "error" in data:
        raise RuntimeError(data["error"])
    return data

def score(price, was, last):
    points, why = 0, []
    cents = round(price * 100) % 100
    if price <= 0.01:
        points, why = 100, ["shows $0.01"]
    elif cents == 3:
        points, why = 60, ["ends in .03 (often a late markdown)"]
    elif cents == 6:
        points, why = 40, ["ends in .06 (often clearance)"]
    if was and was > price:
        off = 1 - price / was
        if off >= 0.5:
            points += int(off * 40)
            why.append(f"{off:.0%} off")
    if last and price < last:
        points += 20
        why.append(f"dropped from ${last:.2f}")
    return points, "; ".join(why)

def collect(store, zipcode, watch, pages):
    base = {"store_id": store, "delivery_zip": zipcode}
    if watch:
        for pid in watch:
            yield api({**base, "engine": "home_depot_product", "product_id": pid}).get("product_results", {})
        return
    for term in TERMS:
        for page in range(pages):
            found = api({**base, "engine": "home_depot", "q": term, "nao": page * 24}).get("products", [])
            print(f"{term}: {len(found)} results")
            yield from found
            if len(found) < 24:
                break

RECHECK = 10  # earlier leads looked up again each day (1 search credit each)

def check(p, old, today):
    """Return (price, points, why, record) from an item's history."""
    if not isinstance(old, dict):
        old = {"price": old} if old else {}
    price, last = p.get("price"), old.get("price")
    if not isinstance(price, (int, float)):
        if old.get("flagged"):
            return last, 70, "price disappeared since it was a lead: scan in store", {**old, "checked": today}
        return None
    since = old.get("since", today) if price == last else today
    points, why = score(price, p.get("price_was"), last)
    if last and round(last * 100) % 100 == 6 and round(price * 100) % 100 == 3:
        points, why = points + 30, why + "; moved from .06 to .03"
    days = (datetime.fromisoformat(today) - datetime.fromisoformat(since)).days
    if points and days >= 14:
        points, why = points + 10, why + f"; same price {days} days"
    stock = (p.get("pickup") or {}).get("quantity")
    if points and stock is not None:
        why += f"; stock shown: {stock}"
    first = old.get("first") or (old.get("since") if old.get("flagged") else None)
    return price, points, why, {"first": first or (today if points > 0 else None),
            "price": price, "since": since, "checked": today,
                                "flagged": points > 0, "title": p.get("title") or old.get("title", ""),
                                "where": location(p) if p.get("title") or p.get("aisle") else old.get("where", ""),
                                "link": p.get("link") or old.get("link", "")}

def run(store, zipcode, watch, pages):
    history, rows, seen = load(HISTORY, {}), [], set()
    today = datetime.now().date().isoformat()

    def add(pid, p):
        key = f"{store}:{pid}"
        result = check(p, history.get(key), today)
        if not result:
            return
        price, points, why, record = result
        seen.add(pid)
        history[key] = record
        if points or watch:
            rows.append([points, f"{price:.2f}", record.get("title", ""), pid, why, record.get("link", "")])

    for p in collect(store, zipcode, watch, pages):
        pid = str(p.get("product_id", ""))
        if pid and pid not in seen:
            add(pid, p)
    if not seen:
        raise RuntimeError("Every search came back empty, so no list was made.")
    old = [(v.get("checked", ""), k.split(":", 1)[1]) for k, v in history.items()
           if k.startswith(f"{store}:") and isinstance(v, dict) and v.get("flagged")]
    for _, pid in sorted(x for x in old if x[1] not in seen)[:0 if watch else RECHECK]:
        found = api({"engine": "home_depot_product", "product_id": pid, "store_id": store,
                     "delivery_zip": zipcode}).get("product_results")
        if found:
            add(pid, found)
    rows.sort(key=lambda r: -r[0])
    HISTORY.write_text(json.dumps(history))
    def line(r):
        return f"- **${r[1]}** [{r[2][:70].replace('[','(').replace(']',')')}]({r[5]}) (#{r[3]}) {r[4]}"
    drops = [r for r in rows if "dropped" in r[4]]
    others = [r for r in rows if "dropped" not in r[4]]
    report = ["## Price drops since last check", *([line(r) for r in drops[:25]] or ["None today."]),
              "", "## Other possible leads", *([line(r) for r in others[:40]] or ["None today."]),
              "", f"Store {store}, {len(seen)} items checked. Verify prices in store."]
    print(f"\n{datetime.now():%m/%d %H:%M} store {store}: {len(seen)} checked, {len(rows)} listed -> {RESULTS.name}")
    for points, price, title, pid, why, _ in rows[:15]:
        print(f"  [{points:>3}] ${price}  {title[:60]}  #{pid}  {why}")
    return "\n".join(report), rows

STORE_NAMES = {"4138": "Lower Paxton", "4113": "Swatara", "4120": "Mechanicsburg", "4149": "Carlisle",
               "4141": "Lebanon", "4125": "York", "4131": "Lancaster", "4168": "Hanover",
               "4177": "New Freedom", "4110": "Wyomissing", "4185": "Saint Clair"}
ROTATE = 2  # farther stores checked per day, on top of the "daily" ones

def todays(lines, day):
    """All stores marked daily, plus the next few of the others."""
    daily = [l for l in lines if "daily" in l[2:]]
    rest = [l for l in lines if "daily" not in l[2:]]
    start = day * ROTATE
    return daily + [rest[(start + i) % len(rest)] for i in range(min(ROTATE, len(rest)))]

def combined(items, failed):
    """One entry per item, listing every store that has it."""
    sections = {"New today": [], "Price drops": [], "Seen before": []}
    for pid, hits in sorted(items.items(), key=lambda kv: -max(h["score"] for h in kv[1])):
        title = hits[0]["title"][:70].replace("[", "(").replace("]", ")")
        text = f"- [{title}]({hits[0]['link']}) (#{pid})"
        for h in hits:
            name = STORE_NAMES.get(h["store"], "Store " + h["store"])
            text += f"\n  - {name}: **${h['price']}** {h['why']}"
        if all(h["new"] for h in hits):
            sections["New today"].append(text)
        elif any("dropped" in h["why"] for h in hits):
            sections["Price drops"].append(text)
        else:
            sections["Seen before"].append(text)
    out = failed + ["Verify prices in store."]
    for name, lines in sections.items():
        out += ["", f"## {name} ({len(lines)})", *(lines[:40] or ["None today."])]
    return "\n".join(out)[:64000]

def run_all(targets, watch, pages):
    items, rows, failed = {}, [], []
    today = datetime.now().date().isoformat()
    for store, zipcode in targets:
        try:
            _, found = run(store, zipcode, watch, pages)
        except Exception as e:
            failed.append(f"Store {store} failed: " + str(e).replace(os.environ["SERPAPI_KEY"], "***"))
            print(failed[-1])
            continue
        history = load(HISTORY, {})
        for points, price, title, pid, why, link in found:
            rows.append([store, points, price, title, pid, why, link])
            saved = history.get(f"{store}:{pid}", {})
            new = saved.get("first") == today
            where = saved.get("where") or location({"title": title})
            why = f"{why}\n    - Where: {where}"
            items.setdefault(pid, []).append({"store": store, "score": points, "price": price,
                                              "title": title, "why": why, "link": link, "new": new})
    if len(failed) == len(targets):
        sys.exit("No store returned a list.")
    with RESULTS.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["store", "score", "price", "title", "internet_number", "why", "link"])
        w.writerows(rows)
    checked = "Stores checked today: " + ", ".join(STORE_NAMES.get(s, s) for s, _ in targets)
    (HERE / "report.md").write_text((checked + "\n\n" + combined(items, failed))[:64000], encoding="utf-8")

def main():
    a = argparse.ArgumentParser()
    a.add_argument("--zip", default="17112")
    a.add_argument("--store", help="Home Depot store number for that ZIP")
    a.add_argument("--watch", help="text file of Internet #s")
    a.add_argument("--pages", type=int, default=1, help="pages per search term (uses API credits)")
    a.add_argument("--every", type=float, help="hours between runs")
    args = a.parse_args()
    stores = {"17112": "4138", "17111": "4113", **load(STORES, {})}
    if args.store:
        stores[args.zip] = args.store
        STORES.write_text(json.dumps(stores))
    store = stores.get(args.zip)
    if not store:
        sys.exit(f"No store saved for {args.zip}. Add --store NUMBER (it's in the store page URL on homedepot.com).")
    if "SERPAPI_KEY" not in os.environ:
        sys.exit("Set SERPAPI_KEY first.")
    watch = [l.strip() for l in open(args.watch) if l.strip()] if args.watch else None
    targets = [(store, args.zip)]
    listing = HERE / "mystores.txt"
    if listing.exists() and not args.store:
        lines = [l.replace(",", " ").split() for l in listing.read_text().splitlines()]
    else:
        lines = []
    while True:
        if any(lines):
            picked = todays([l for l in lines if l], datetime.now().date().toordinal())
            targets = [(l[0], l[1] if len(l) > 1 else args.zip) for l in picked]
        run_all(targets, watch, args.pages)
        if not args.every:
            break
        time.sleep(args.every * 3600)

if __name__ == "__main__":
    main()
