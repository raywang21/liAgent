#!/usr/bin/env python3
"""
Calculator helper for liAgent calc skill.
Receives a math expression as positional argument(s) and evaluates it using AST.
Supports: + - * / ** % // and parentheses. No eval() — uses AST for safety.
"""
import sys
import ast
import operator

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.FloorDiv: operator.floordiv,
}


def eval_expr(node):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError(f"Unsupported constant type: {type(node.value).__name__}")
    elif isinstance(node, ast.BinOp):
        left = eval_expr(node.left)
        right = eval_expr(node.right)
        return OPS[type(node.op)](left, right)
    elif isinstance(node, ast.UnaryOp):
        operand = eval_expr(node.operand)
        return OPS[type(node.op)](operand)
    elif isinstance(node, ast.Expression):
        return eval_expr(node.body)
    raise ValueError(f"Unsupported expression: {type(node).__name__}")


def main():
    # Join all CLI args as the expression (handles expressions with spaces)
    if len(sys.argv) > 1:
        expr = " ".join(sys.argv[1:])
    else:
        expr = sys.stdin.read().strip()

    if not expr:
        print("Usage: python calc.py <expression>")
        print("Example: python calc.py 2+2*3")
        sys.exit(1)

    try:
        tree = ast.parse(expr, mode="eval")
        result = eval_expr(tree.body)
        print(f"结果：{result}")
    except SyntaxError:
        print(f"语法错误：表达式解析失败")
        sys.exit(1)
    except ValueError as e:
        print(f"计算错误：{e}")
        sys.exit(1)
    except Exception as e:
        print(f"未知错误：{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
