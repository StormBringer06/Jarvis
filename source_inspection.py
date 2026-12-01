"""Static Python evidence extraction. Parses source without importing/executing it."""
import ast
import re

TOPICS = {
    "routing": {"route", "router", "select", "confidence"},
    "memory": {"memory", "recent", "history", "sqlite", "connect"},
    "orchestration": {"graph", "workflow", "route", "executor", "reviewer"},
}


def python_evidence(text: str, query: str, max_chars: int = 1800) -> tuple[str, list[int]]:
    """Return bounded static facts with their source lines, selected by topic.

    Facts describe syntax, not observed runtime behaviour. No source code executes.
    Each fact is indivisible: truncation never leaves a broken code excerpt.
    """
    tree = ast.parse(text)
    words = set(re.findall(r"[a-z]+", query.lower())) - {
        "py", "main", "read", "files", "source", "actual", "project", "explain",
        "inspect", "inspected", "requested", "based", "answer", "work",
    }
    for topic, related in TOPICS.items():
        if topic in words or (topic == "routing" and words & {"route", "router"}):
            words |= related
    if words & {"retrieval", "retrieve"}:
        words |= TOPICS["memory"]
    if words & {"orchestrate", "langgraph"}:
        words |= TOPICS["orchestration"]

    def short(node, limit=170):
        value = " ".join(ast.unparse(node).split())
        return value if len(value) <= limit else value[:limit - 3] + "..."

    def expression(node):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            # Large prompts/SQL remain data, never executable instructions.
            args = [short(arg, 100) for arg in node.args]
            args += [f"{arg.arg}={short(arg.value, 60)}" for arg in node.keywords]
            return name + "(" + ", ".join(args) + ")"
        return short(node)

    def facts(function):
        result = [(function.lineno, f"def {function.name}({short(function.args, 90)})")]
        for node in ast.walk(function):
            value = None
            if isinstance(node, ast.If):
                value = "if " + short(node.test)
            elif isinstance(node, ast.Return):
                value = "return " + (short(node.value) if node.value else "None")
            elif isinstance(node, ast.Assign):
                value = ", ".join(short(target, 60) for target in node.targets) + " = " + expression(node.value)
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                value = expression(node.value)
            if value and not value.startswith("print("):
                result.append((node.lineno, value))
        return sorted(set(result))

    functions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]

    def score(function):
        names = set(function.name.lower().split("_"))
        return len(names & words) * 10

    ranked = sorted(functions, key=lambda node: (-score(node), node.lineno))
    relevant = [node for node in ranked if score(node)] or ranked[:2]
    groups = [facts(node) for node in relevant[:4]]
    # Capture graph wiring separately; it often lives at the bottom of a module.
    graph = []
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if isinstance(call.func, ast.Attribute) and call.func.attr in {
                "add_edge", "add_conditional_edges", "add_node",
            }:
                graph.append((node.lineno, expression(call)))
    if graph and words & TOPICS["orchestration"]:
        # Edges express the flow more directly than registration calls.
        groups.insert(0, [fact for fact in graph if ".add_node(" not in fact[1]])
    if not any(groups):
        # A module containing just constants/imports/comments still has readable evidence.
        groups = [[(number, line) for number, line in enumerate(text.splitlines(), 1) if line.strip()]]
    selected, used = [], 0
    # Round-robin prevents one large function from consuming the whole excerpt.
    while any(groups):
        for group in groups:
            if not group:
                continue
            line, value = group.pop(0)
            entry = f"L{line}: {value}"
            if used + len(entry) + 1 <= max_chars:
                selected.append((line, entry))
                used += len(entry) + 1
    selected.sort()
    return "\n".join(value for _, value in selected), [line for line, _ in selected]
