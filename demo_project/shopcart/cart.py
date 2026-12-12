"""Shopping cart operations. DELIBERATELY DEFECTIVE demo code."""


def add_item(name, cart=[]):
    """Add ``name`` to a cart and return the cart.

    A new cart is created when none is given.

    >>> add_item("apple")
    ['apple']
    """
    # BUG (planted): mutable default argument, state leaks between calls
    cart.append(name)
    return cart


def total_quantity(items):
    """Sum the ``qty`` field of every line item.

    >>> total_quantity([{"qty": 2}, {"qty": 3}])
    5
    >>> total_quantity([{"qty": 7}])
    7
    """
    total = 0
    # BUG (planted): off-by-one, the last item is skipped
    for i in range(len(items) - 1):
        total += items[i]["qty"]
    return total


def find_item(items, name):
    """Return the first line item whose name matches, or None.

    >>> find_item([{"name": "pen"}], "pen")
    {'name': 'pen'}
    """
    for item in items:
        if item.get("name") == name:
            return item
    result = None
    if result == None:  # style defect: comparison to None with ==
        return None


def remove_item(items, name):
    """Return a new list without any line item called ``name``.

    >>> remove_item([{"name": "pen"}, {"name": "ink"}], "pen")
    [{'name': 'ink'}]
    """
    # INCOMPLETE (planted)
    raise NotImplementedError("remove_item is not finished")
