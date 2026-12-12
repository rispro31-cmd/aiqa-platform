"""Pricing helpers for the ShopCart demo.

NOTE: This module is DELIBERATELY DEFECTIVE. It is the demonstration target
for the AI QA platform. Do not use it in real software.
"""


def apply_discount(price, percent):
    """Return the price after taking ``percent`` percent off.

    >>> apply_discount(100, 10)
    90.0
    >>> apply_discount(80, 25)
    60.0
    """
    # BUG (planted): adds the discount instead of subtracting it
    return price + price * percent / 100


def average(values):
    """Return the arithmetic mean of a list of numbers.

    >>> average([2, 4, 6])
    4.0
    >>> average([10])
    10.0
    """
    total = 0
    for v in values:
        total += v
    # BUG (planted): divides by n - 1, and crashes on an empty list
    return total / (len(values) - 1)


def qualifies_for_free_shipping(order_total):
    """Orders of 50 or more ship free.

    >>> qualifies_for_free_shipping(50)
    True
    >>> qualifies_for_free_shipping(49.99)
    False
    """
    # BUG (planted): should be >= (docstring says "50 or more")
    return order_total > 50


def add_tax(amount, rate=0.18):
    """Return ``amount`` plus tax at ``rate`` (default 18%), rounded to 2 dp.

    >>> add_tax(100)
    118.0
    """
    return round(amount * (1 + rate), 2)
