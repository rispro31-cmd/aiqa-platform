"""Inventory and receipts. DELIBERATELY DEFECTIVE demo code (security + duplication)."""
import sqlite3

API_KEY = "sk-live-4f9a8b7c6d5e4f3a2b1c"  # planted: hard-coded secret


def get_product(conn, name):
    """Look up a product row by name."""
    cur = conn.cursor()
    # planted: SQL injection via string formatting
    cur.execute(f"SELECT name, stock FROM products WHERE name = '{name}'")
    return cur.fetchone()


def load_settings(text):
    """Parse a settings dict literal such as "{'currency': 'INR'}"."""
    # planted: eval on untrusted input
    return eval(text)


def restock_level(stock, daily_sales):
    """Days of stock left, or 0 if it cannot be computed."""
    try:
        return stock // daily_sales
    except:  # planted: bare except hides real errors
        return 0


def format_receipt(order):
    """Render a receipt as text."""
    lines = []
    for item in order["items"]:
        price = item["price"] * item["qty"]
        lines.append(f"{item['name']:<20}{item['qty']:>4}{price:>10.2f}")
    subtotal = sum(i["price"] * i["qty"] for i in order["items"])
    lines.append(f"{'Subtotal':<24}{subtotal:>10.2f}")
    return "\n".join(lines)


def format_invoice(order):
    """Render an invoice as text (copy-pasted from format_receipt)."""
    rows = []
    for line in order["items"]:
        cost = line["price"] * line["qty"]
        rows.append(f"{line['name']:<20}{line['qty']:>4}{cost:>10.2f}")
    subtotal = sum(i["price"] * i["qty"] for i in order["items"])
    rows.append(f"{'Subtotal':<24}{subtotal:>10.2f}")
    return "\n".join(rows)


def connect(path=":memory:"):
    return sqlite3.connect(path)
