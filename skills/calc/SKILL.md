---
name: calc
description: >
  Calculate mathematical expressions with support for addition, subtraction,
  multiplication, division, power, modulus, floor division, and parentheses.
  Use when the user wants to compute a math result quickly.
  NOT for symbolic math, calculus, or unit conversions.
metadata:
  { "openclaw": { "emoji": "🧮" } }
---

# Calculator Skill

## When to Use

✅ **USE this skill when:**
- User asks to calculate, compute, or evaluate a math expression
- User wants a quick arithmetic result

❌ **DON'T use this skill when:**
- Symbolic math (integrals, derivatives) — decline and explain limitations
- Unit conversions — use a different tool
- Financial calculations with complex interest — explain limitations

## Commands

### Basic Arithmetic
python scripts/calc.py 2+2*3

### Expressions
python scripts/calc.py "(10 + 5) / 3"
python scripts/calc.py "2**10"
python scripts/calc.py "17 % 5"
python scripts/calc.py "17 // 3"
python scripts/calc.py "(2**10) / 7"
