# Code Quality Report: demo_project

Generated 2026-12-12 00:49:57 · reasoner: heuristic-reasoner (offline) · run time 6.3s

## Summary

| Metric | Before | After fixes |
|---|---|---|
| Quality score | 24.7 (F) | 71.3 (B) |
| Existing tests passing | 3/6 | - |
| All tests passing (existing + generated) | 11/25 | 23/25 |
| Statement + branch coverage | 45.2% (existing tests) | 69.6% |

- Defects found: **14** (3 critical, 6 high, 3 medium, 1 low, 1 info)
- Fixes verified in sandbox: **7**, proposed (no regressions, untested behaviour): **3**
- Functions needing a human: shopcart.cart.remove_item
- Original code unmodified: **yes** (fingerprint checked after the run)

Sandbox isolation: shadow copy, scrubbed environment, resource limits (CPU/memory/file size), timeout 60s, socket guard, network namespace (no interfaces).

## Defects

| # | Severity | Category | Location | Defect | Status |
|---|---|---|---|---|---|
| 1 | critical | security | shopcart/inventory.py:4 | Hard-coded secret | fix-proposed FIX-010 |
| 2 | critical | security | shopcart/inventory.py:11 `get_product` | SQL built from string formatting | fix-verified FIX-004 |
| 3 | critical | security | shopcart/inventory.py:18 `load_settings` | Use of eval() | fix-verified FIX-005 |
| 4 | high | bug | shopcart/cart.py:4 `add_item` | Mutable default argument | fix-verified FIX-001 |
| 5 | high | bug | shopcart/cart.py:27 `total_quantity` | Likely off-by-one loop | fix-verified FIX-002 |
| 6 | high | incomplete | shopcart/cart.py:46 `remove_item` | Incomplete function | needs-human |
| 7 | high | bug | shopcart/pricing.py:17 `apply_discount` | Operator contradicts docstring | fix-verified FIX-007 |
| 8 | high | bug | shopcart/pricing.py:32 `average` | Mean divides by n - 1 | fix-verified FIX-008 |
| 9 | high | bug | shopcart/pricing.py:44 `qualifies_for_free_shipping` | Boundary condition contradicts docstring | fix-verified FIX-009 |
| 10 | medium | bug | shopcart/inventory.py:25 `restock_level` | Bare except | fix-proposed FIX-006 |
| 11 | medium | duplication | shopcart/inventory.py:42 `format_invoice` | Duplicated code block | open |
| 12 | medium | bug | shopcart/pricing.py:32 `average` | Possible division by zero | open |
| 13 | low | style | shopcart/cart.py:42 `find_item` | Comparison to None with == | fix-proposed FIX-003 |
| 14 | info | maintainability | shopcart/inventory.py:51 `connect` | Missing docstring | open |

### Details

**1. Hard-coded secret** (critical, ast-rules)  
`API_KEY` holds what looks like a credential in source code.  
Likely cause: Secrets in code end up in version control and logs.  
Suggested fix: Load it from an environment variable or secret manager and rotate the exposed key.

**2. SQL built from string formatting** (critical, ast-rules + bandit)  
The query text is built from variables, allowing SQL injection.  
Likely cause: User input becomes part of the SQL statement instead of a bound parameter.  
Suggested fix: Use placeholders (`?` / `%s`) and pass values as the second argument to execute().

**3. Use of eval()** (critical, ast-rules + bandit)  
`eval` can execute arbitrary code if its input is attacker-controlled.  
Likely cause: Untrusted text is interpreted as code.  
Suggested fix: For data literals use `ast.literal_eval`; for config use json.

**4. Mutable default argument** (high, ast-rules)  
`add_item` uses a mutable default; it is created once and shared by every call.  
Likely cause: Python evaluates default values once, at definition time, so state leaks between calls.  
Suggested fix: Default to None and create a fresh object inside the function.

**5. Likely off-by-one loop** (high, heuristic-reasoner (offline))  
`for ... in range(len(items) - 1)` skips the last element.  
Likely cause: Loop bound subtracts 1 from the length; range() already excludes the end.  
Suggested fix: Iterate with `range(len(...))` or directly over the sequence.

**6. Incomplete function** (high, ast-rules)  
`remove_item` has no implementation (pass / ... / NotImplementedError).  
Likely cause: Function stub was committed before it was finished.  
Suggested fix: Implement the behaviour described in the docstring; generated tests describe the expected results.

**7. Operator contradicts docstring** (high, heuristic-reasoner (offline))  
Docstring describes a reduction but the code returns `price + price * percent / 100`.  
Likely cause: `+` used where the spec implies `-`.  
Suggested fix: Subtract the discount amount instead of adding it.

**8. Mean divides by n - 1** (high, heuristic-reasoner (offline))  
An arithmetic mean divides by the count, not count - 1.  
Likely cause: Sample-variance formula (Bessel's correction) used for a plain average.  
Suggested fix: Divide by `len(values)` and guard against an empty list.

**9. Boundary condition contradicts docstring** (high, heuristic-reasoner (offline))  
Docstring promises an inclusive threshold, code uses `order_total > 50`.  
Likely cause: Strict `>` excludes the boundary value the spec includes.  
Suggested fix: Use `>=`.

**10. Bare except** (medium, ast-rules)  
`except:` also catches KeyboardInterrupt/SystemExit and hides real errors.  
Likely cause: Overly broad error handling masks the original failure.  
Suggested fix: Catch the specific exception you expect, e.g. `except ZeroDivisionError:`.

**11. Duplicated code block** (medium, clone-detector)  
Lines 42-47 in `format_invoice` duplicate shopcart/inventory.py:31-36 (`format_receipt`), ignoring renamed variables.  
Likely cause: Copy-paste programming: a bug fixed in one copy stays in the other.  
Suggested fix: Extract the shared logic into one helper used by both `format_receipt` and `format_invoice`.

**12. Possible division by zero** (medium, ast-rules)  
Divides by `len(values) - 1`, which is zero for an empty collection.  
Likely cause: No guard for empty input.  
Suggested fix: Handle the empty case explicitly (raise ValueError or return a default).

**13. Comparison to None with ==** (low, ast-rules)  
Use `is None` / `is not None`; `==` can be overridden by custom classes.  
Suggested fix: Replace `== None` with `is None`.

## Failed test analysis

| Test | Function | Error | Observed | Likely cause | Status |
|---|---|---|---|---|---|
| `test_state__add_item` | shopcart.cart.add_item | AssertionError | got ['apple', 'apple'], expected ['apple', 'apple', 'apple'] | Confirmed by repair: Default changed to None; a fresh object is created on each call. | fixed (verified) |
| `test_spec__total_quantity__1` | shopcart.cart.total_quantity | AssertionError | got 2, expected 5 | Confirmed by repair: line 29: `len(items) - 1` -> `len(items)` | fixed (verified) |
| `test_spec__total_quantity__2` | shopcart.cart.total_quantity | AssertionError | got 0, expected 7 | Confirmed by repair: line 29: `len(items) - 1` -> `len(items)` | fixed (verified) |
| `test_spec__remove_item__1` | shopcart.cart.remove_item | NotImplementedError | NotImplementedError: remove_item is not finished | Function stub was committed before it was finished. | needs human |
| `test_security__get_product__sql_injection` | shopcart.inventory.get_product | AssertionError | assert ('real', 1) is None | Confirmed by repair: Query rewritten with `?` placeholders; values are passed as bound parameters. | fixed (verified) |
| `test_security__load_settings__no_code_execution` | shopcart.inventory.load_settings | AssertionError | AssertionError: assert not True | Confirmed by repair: `eval` replaced with `ast.literal_eval`, which only accepts Python literals. | fixed (verified) |
| `test_spec__apply_discount__1` | shopcart.pricing.apply_discount | AssertionError | got 110.0, expected 90.0 | Confirmed by repair: line 17: `+` -> `-` in `price + price * percent / 100` | fixed (verified) |
| `test_spec__apply_discount__2` | shopcart.pricing.apply_discount | AssertionError | got 100.0, expected 60.0 | Confirmed by repair: line 17: `+` -> `-` in `price + price * percent / 100` | fixed (verified) |
| `test_spec__average__1` | shopcart.pricing.average | AssertionError | got 6.0, expected 4.0 | Confirmed by repair: line 32: `len(values) - 1` -> `len(values)` | fixed (verified) |
| `test_spec__average__2` | shopcart.pricing.average | ZeroDivisionError | ZeroDivisionError: division by zero | Confirmed by repair: line 32: `len(values) - 1` -> `len(values)` | fixed (verified) |
| `test_spec__qualifies_for_free_shipping__1` | shopcart.pricing.qualifies_for_free_shipping | AssertionError | got False, expected True | Confirmed by repair: line 44: `order_total > 50` -> `order_total >= 50` | fixed (verified) |
| `test_discount_reduces_price` | shopcart.pricing.apply_discount | AssertionError | got 300.0, expected 100 | Confirmed by repair: line 17: `+` -> `-` in `price + price * percent / 100` | fixed (verified) |
| `test_free_shipping_threshold` | shopcart.pricing.qualifies_for_free_shipping | AssertionError | assert False is True | Confirmed by repair: line 44: `order_total > 50` -> `order_total >= 50` | fixed (verified) |
| `test_total_quantity_three_items` | shopcart.cart.total_quantity | AssertionError | got 2, expected 3 | Confirmed by repair: line 29: `len(items) - 1` -> `len(items)` | fixed (verified) |

## Suggested corrections

Applied only to a shadow copy. Review and apply with `git apply patches/all_fixes.diff`.

### FIX-001: shopcart/cart.py `add_item` (verified, rule)

Default changed to None; a fresh object is created on each call.

Sandbox re-run: 1 previously failing test(s) now pass, 0 regressions.

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -2,5 +2,5 @@
 
 
-def add_item(name, cart=[]):
+def add_item(name, cart=None):
     """Add ``name`` to a cart and return the cart.
 
@@ -10,4 +10,6 @@
     ['apple']
     """
+    if cart is None:
+        cart = []
     # BUG (planted): mutable default argument, state leaks between calls
     cart.append(name)
```

### FIX-002: shopcart/cart.py `total_quantity` (verified, mutation)

line 29: `len(items) - 1` -> `len(items)`

Sandbox re-run: 3 previously failing test(s) now pass, 0 regressions.

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -27,5 +27,5 @@
     total = 0
     # BUG (planted): off-by-one, the last item is skipped
-    for i in range(len(items) - 1):
+    for i in range(len(items)):
         total += items[i]["qty"]
     return total
```

### FIX-003: shopcart/cart.py `find_item` (proposed, rule)

`== None` replaced with `is None`.

Sandbox re-run: compiles, 0 regressions; no test exercised this behaviour, so review manually.

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -42,5 +42,5 @@
             return item
     result = None
-    if result == None:  # style defect: comparison to None with ==
+    if result is None:  # style defect: comparison to None with ==
         return None
```

### FIX-004: shopcart/inventory.py `get_product` (verified, rule)

Query rewritten with `?` placeholders; values are passed as bound parameters.

Sandbox re-run: 1 previously failing test(s) now pass, 0 regressions.

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -9,5 +9,5 @@
     cur = conn.cursor()
     # planted: SQL injection via string formatting
-    cur.execute(f"SELECT name, stock FROM products WHERE name = '{name}'")
+    cur.execute('SELECT name, stock FROM products WHERE name = ?', (name,))
     return cur.fetchone()
```

### FIX-005: shopcart/inventory.py `load_settings` (verified, rule)

`eval` replaced with `ast.literal_eval`, which only accepts Python literals.

Sandbox re-run: 1 previously failing test(s) now pass, 0 regressions.

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -1,3 +1,4 @@
 """Inventory and receipts. DELIBERATELY DEFECTIVE demo code (security + duplication)."""
+import ast
 import sqlite3
 
@@ -16,5 +17,5 @@
     """Parse a settings dict literal such as "{'currency': 'INR'}"."""
     # planted: eval on untrusted input
-    return eval(text)
+    return ast.literal_eval(text)
```

### FIX-006: shopcart/inventory.py `restock_level` (proposed, rule)

`except:` narrowed to `except ZeroDivisionError:`.

Sandbox re-run: compiles, 0 regressions; no test exercised this behaviour, so review manually.

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -24,5 +24,5 @@
     try:
         return stock // daily_sales
-    except:  # planted: bare except hides real errors
+    except ZeroDivisionError:  # planted: bare except hides real errors
         return 0
```

### FIX-007: shopcart/pricing.py `apply_discount` (verified, mutation)

line 17: `+` -> `-` in `price + price * percent / 100`

Sandbox re-run: 3 previously failing test(s) now pass, 0 regressions.

```diff
--- a/shopcart/pricing.py
+++ b/shopcart/pricing.py
@@ -15,5 +15,5 @@
     """
     # BUG (planted): adds the discount instead of subtracting it
-    return price + price * percent / 100
+    return price - price * percent / 100
```

### FIX-008: shopcart/pricing.py `average` (verified, mutation)

line 32: `len(values) - 1` -> `len(values)`

Sandbox re-run: 2 previously failing test(s) now pass, 0 regressions. Note: advisory edge-case test(s) test_robust__average__empty_values now fail; the old code silently returned a wrong value there. Decide the intended behaviour for that input.

```diff
--- a/shopcart/pricing.py
+++ b/shopcart/pricing.py
@@ -30,5 +30,5 @@
         total += v
     # BUG (planted): divides by n - 1, and crashes on an empty list
-    return total / (len(values) - 1)
+    return total / (len(values))
```

### FIX-009: shopcart/pricing.py `qualifies_for_free_shipping` (verified, mutation)

line 44: `order_total > 50` -> `order_total >= 50`

Sandbox re-run: 2 previously failing test(s) now pass, 0 regressions.

```diff
--- a/shopcart/pricing.py
+++ b/shopcart/pricing.py
@@ -42,5 +42,5 @@
     """
     # BUG (planted): should be >= (docstring says "50 or more")
-    return order_total > 50
+    return order_total >= 50
```

### FIX-010: shopcart/inventory.py `<module>` (proposed, rule)

`API_KEY` is read from the environment instead of source code (rotate the leaked key).

Sandbox re-run: compiles, 0 regressions; no test exercised this behaviour, so review manually.

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -1,7 +1,8 @@
 """Inventory and receipts. DELIBERATELY DEFECTIVE demo code (security + duplication)."""
+import os
 import ast
 import sqlite3
 
-API_KEY = "sk-live-4f9a8b7c6d5e4f3a2b1c"  # planted: hard-coded secret
+API_KEY = os.environ.get("API_KEY", "")  # planted: hard-coded secret
```

## Generated tests

19 tests: 12 spec, 1 state, 4 robust, 2 security.

## Maintainability

| File | LOC | Functions | Avg CC | Max CC | MI | Docstrings |
|---|---|---|---|---|---|---|
| shopcart/__init__.py | 1 | 0 | 1.0 | 1 | 100.0 (A) | 100.0% |
| shopcart/cart.py | 37 | 4 | 2.0 | 4 | 78.2 (A) | 100.0% |
| shopcart/inventory.py | 37 | 6 | 1.83 | 3 | 71.7 (A) | 83.3% |
| shopcart/pricing.py | 37 | 4 | 1.25 | 2 | 52.5 (A) | 100.0% |

Duplicated blocks:

- shopcart/inventory.py:31-36 (format_receipt) ≈ shopcart/inventory.py:42-47 (format_invoice)

## Dependencies

- Third-party imports: none
- Declared requirements: pytest
- Imported but not declared: none
- Internal module graph: 

## Self-learning: repair strategy ranking

Knowledge base runs so far: 1

| Strategy | Score | Successes / tries |
|---|---|---|
| drop-offset | 0.75 | 2/2 |
| rule:mutable-default | 0.667 | 1/1 |
| rule:none-comparison | 0.667 | 1/1 |
| rule:parameterise-sql | 0.667 | 1/1 |
| rule:eval-to-literal-eval | 0.667 | 1/1 |
| rule:bare-except | 0.667 | 1/1 |
| swap-arith | 0.667 | 1/1 |
| swap-compare-boundary | 0.667 | 1/1 |
| rule:secret-to-env | 0.667 | 1/1 |
