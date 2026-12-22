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
import argparse, csv, json, os, sys, time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORES, HISTORY, RESULTS = HERE / "stores.json", HERE / "history.json", HERE / "results.csv"
TERMS = ["clearance", "seasonal christmas", "christmas lights", "discontinued",
         "tools clearance", "lighting clearance", "garden clearance", "hardware clearance"]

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

def run(store, zipcode, watch, pages):
    history, rows, seen = load(HISTORY, {}), [], set()
    for p in collect(store, zipcode, watch, pages):
        pid, price = str(p.get("product_id", "")), p.get("price")
        if not pid or pid in seen or not isinstance(price, (int, float)):
            continue
        seen.add(pid)
        key = f"{store}:{pid}"
        points, why = score(price, p.get("price_was"), history.get(key))
        history[key] = price
        if points or watch:
            rows.append([points, f"{price:.2f}", p.get("title", ""), pid, why, p.get("link", "")])
    if not seen:
        raise RuntimeError("Every search came back empty, so no list was made.")
    rows.sort(key=lambda r: -r[0])
    HISTORY.write_text(json.dumps(history))
    with RESULTS.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["score", "price", "title", "internet_number", "why", "link"])
        w.writerows(rows)
    def line(r):
        return f"- **${r[1]}** [{r[2][:70].replace('[','(').replace(']',')')}]({r[5]}) (#{r[3]}) {r[4]}"
    drops = [r for r in rows if "dropped" in r[4]]
    others = [r for r in rows if "dropped" not in r[4]]
    report = ["## Price drops since last check", *([line(r) for r in drops[:25]] or ["None today."]),
              "", "## Other possible leads", *([line(r) for r in others[:40]] or ["None today."]),
              "", f"Store {store}, {len(seen)} items checked. Verify prices in store."]
    (HERE / "report.md").write_text("\n".join(report), encoding="utf-8")
    print(f"\n{datetime.now():%m/%d %H:%M} store {store}: {len(seen)} checked, {len(rows)} listed -> {RESULTS.name}")
    for points, price, title, pid, why, _ in rows[:15]:
        print(f"  [{points:>3}] ${price}  {title[:60]}  #{pid}  {why}")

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
    while True:
        try:
            run(store, args.zip, watch, args.pages)
        except Exception as e:
            if not args.every:
                raise
            print("Run failed:", str(e).replace(os.environ["SERPAPI_KEY"], "***"))
        if not args.every:
            break
        time.sleep(args.every * 3600)

if __name__ == "__main__":
    main()
