"""Check one Store SKU, Internet # or barcode at every store in mystores.txt."""
import os, re, sys
from pathlib import Path
import penny_finder as pf

def stores():
    f = Path(__file__).resolve().parent / "mystores.txt"
    lines = [l.replace(",", " ").split() for l in f.read_text().splitlines()]
    return [(l[0], l[1]) for l in lines if len(l) > 1]

def one_store(number, store, zipcode):
    # 9 digits is an Internet #; anything else is treated as a Store SKU
    field = "product_id" if len(number) == 9 else "store_sku"
    p = pf.api({"engine": "home_depot_product", field: number, "store_id": store,
                "delivery_zip": zipcode}).get("product_results")
    if not p:
        return None, "not found in online data: scan it in store"
    price = p.get("price")
    stock = p.get("fulfillment") or {}
    if str(stock.get("store_id")) == store and stock.get("quantity") is not None:
        count = f"stock shown: {stock['quantity']}"
    else:
        count = "no stock shown for this store (may still be on a shelf)"
    if not isinstance(price, (int, float)):
        return p, f"no price listed, {count}: scan it in store"
    _, why = pf.score(price, (p.get("promotion") or {}).get("original"), None)
    saved = pf.load(pf.HISTORY, {}).get(f"{store}:{p.get('product_id')}")
    last = saved.get("price") if isinstance(saved, dict) else saved
    if last and last != price:
        why += f"; morning list last saw ${last:.2f}"
    return p, f"**${price:.2f}**, {count}" + (f" ({why.strip('; ')})" if why else "")

def from_barcode(code, store, zipcode):
    """Turn a 12 or 13 digit barcode into an Internet #, only if the UPC matches."""
    base = {"store_id": store, "delivery_zip": zipcode}
    for hit in pf.api({**base, "engine": "home_depot", "q": code}).get("products", [])[:3]:
        pid = str(hit.get("product_id", ""))
        p = pf.api({**base, "engine": "home_depot_product", "product_id": pid}).get("product_results", {})
        if str(p.get("upc", "")).lstrip("0") == code.lstrip("0"):
            return pid
    message = f"No exact match for barcode {code}. Try the Store SKU from the shelf tag."
    Path("lookup.md").write_text(message, encoding="utf-8")
    print(message)
    sys.exit(0)

def pick(text):
    """Find the SKU, Internet # or UPC in typed, scanned or photographed text."""
    if re.fullmatch(r"[\d\s-]+", text.strip()):
        return re.sub(r"\D", "", text)
    for pattern in (r"\d{4}-\d{3}-\d{3}|100\d{7}", r"\d{12,13}", r"\d{9}", r"\d{3}-\d{3}", r"\d{6}"):
        found = re.search(rf"(?<![\d.$-])(?:{pattern})(?![\d-]|\.\d)", text)
        if found:
            return found.group().replace("-", "")
    return ""

def main():
    number = pick(sys.argv[1] if len(sys.argv) > 1 else "")
    if not number:
        sys.exit("Enter a Store SKU or Internet number.")
    Path("number.txt").write_text(number)
    if len(number) in (12, 13):
        number = from_barcode(number, *stores()[0])
    lines, item = [], None
    for store, zipcode in stores():
        try:
            p, text = one_store(number, store, zipcode)
        except Exception as e:
            p, text = None, "check failed: " + str(e).replace(os.environ["SERPAPI_KEY"], "***")
        item = item or p
        lines.append(f"- {pf.STORE_NAMES.get(store, 'Store ' + store)}: {text}")
    if item:
        lines = [f"**{item.get('title', '')}**", item.get("link", ""),
                 f"Where: {pf.location(item)}", ""] + lines
    lines = [f"Number checked: {number}", ""] + lines
    lines += ["", "Online data. A penny price may only show when the item is scanned in store."]
    Path("lookup.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))

if __name__ == "__main__":
    main()
