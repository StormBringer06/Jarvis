
import ast
import operator
from pathlib import Path

from langchain_core.tools import tool


WORKSPACE = Path(__file__).resolve().parent / "workspace"
WORKSPACE.mkdir(exist_ok=True)


# Calculator: allow only basic arithmetic expressions
OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def evaluate(node):
    if isinstance(node, ast.Expression):
        return evaluate(node.body)

    if isinstance(node, ast.Constant):
        if type(node.value) in (int, float):
            if abs(node.value) > 1_000_000_000:
                raise ValueError("Number too large")
            return node.value

    if isinstance(node, ast.BinOp):
        operation = OPERATORS.get(type(node.op))
        if operation is None:
            raise ValueError("Unsupported operator")

        left = evaluate(node.left)
        right = evaluate(node.right)
        result = operation(left, right)

        if abs(result) > 1_000_000_000_000:
            raise ValueError("Result too large")

        return result

    if isinstance(node, ast.UnaryOp):
        value = evaluate(node.operand)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.UAdd):
            return value

    raise ValueError("Invalid expression")


@tool
def calculator(expression: str) -> str:
    """Calculate a basic arithmetic expression, such as
    '(25 * 4) + 10'. Supports +, -, *, / and parentheses.
    """
    try:
        if len(expression) > 200:
            return "Error: expression too long"

        tree = ast.parse(expression, mode="eval")
        result = evaluate(tree)
        return str(result)

    except (ValueError, SyntaxError, ZeroDivisionError,
            OverflowError, RecursionError) as error:
        return f"Calculation error: {error}"


@tool
def read_file(filename: str) -> str:
    """Read a UTF-8 .txt file from the Jarvis workspace.
    Provide a filename such as 'notes.txt'.
    """
    try:
        if Path(filename).name != filename:
            return "Error: provide only a filename"

        if not filename.lower().endswith(".txt"):
            return "Error: only .txt files are allowed"

        path = (WORKSPACE / filename).resolve()

        if not path.is_relative_to(WORKSPACE.resolve()):
            return "Error: access denied"

        if not path.is_file():
            return "Error: file does not exist"

        if path.stat().st_size > 100_000:
            return "Error: file is too large"

        return path.read_text(encoding="utf-8")

    except (OSError, UnicodeError) as error:
        return f"File error: {error}"


TOOLS = [calculator, read_file]
