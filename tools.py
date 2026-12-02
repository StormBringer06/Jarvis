
import ast
import operator
from hashlib import sha256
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


@tool(response_format="content_and_artifact")
def calculator(expression: str) -> tuple:
    """Calculate a basic arithmetic expression, such as
    '(25 * 4) + 10'. Supports +, -, *, / and parentheses.
    """
    try:
        if len(expression) > 200:
            return "Error: expression too long", {"ok": False}

        tree = ast.parse(expression, mode="eval")
        result = evaluate(tree)
        return str(result), {"ok": True, "kind": "calculation", "value": str(result)}

    except (ValueError, SyntaxError, ZeroDivisionError,
            OverflowError, RecursionError) as error:
        return f"Calculation error: {error}", {"ok": False}


@tool(response_format="content_and_artifact")
def read_file(filename: str) -> tuple:
    """Read a UTF-8 .txt file from the Jarvis workspace.
    Provide a filename such as 'notes.txt'.
    """
    try:
        if Path(filename).name != filename:
            return "Error: provide only a filename", {"ok": False}

        if not filename.lower().endswith(".txt"):
            return "Error: only .txt files are allowed", {"ok": False}

        path = (WORKSPACE / filename).resolve()

        if not path.is_relative_to(WORKSPACE.resolve()):
            return "Error: access denied", {"ok": False}

        if not path.is_file():
            return "Error: file does not exist", {"ok": False}

        with path.open("rb") as stream:
            raw = stream.read(100_001)
        if len(raw) > 100_000:
            return "Error: file is too large", {"ok": False}
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            return "Error: binary content", {"ok": False}
        truncated = len(text) > 4000
        return text[:4000] + ("\n[File excerpt truncated]" if truncated else ""), {
            "ok": True, "kind": "workspace_read", "path": filename, "complete": not truncated,
            "source_sha256": sha256(raw).hexdigest()}

    except (OSError, UnicodeError) as error:
        return f"File error: {error}", {"ok": False}


TOOLS = [calculator, read_file]
