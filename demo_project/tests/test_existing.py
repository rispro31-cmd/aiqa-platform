"""Tests that shipped with the demo project. Several fail because of planted bugs."""
from shopcart.pricing import apply_discount, qualifies_for_free_shipping, add_tax
from shopcart.cart import total_quantity, find_item
from shopcart.inventory import restock_level


def test_discount_reduces_price():
    assert apply_discount(200, 50) == 100


def test_free_shipping_threshold():
    assert qualifies_for_free_shipping(50) is True


def test_tax_default():
    assert add_tax(50) == 59.0


def test_total_quantity_three_items():
    assert total_quantity([{"qty": 1}, {"qty": 1}, {"qty": 1}]) == 3


def test_find_item_missing():
    assert find_item([], "pen") is None


def test_restock_level():
    assert restock_level(100, 10) == 10
