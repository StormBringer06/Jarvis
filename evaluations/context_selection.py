"""Live, metadata-only checks of semantic context choice; no registry or file access."""
from dataclasses import asdict
import json

from capabilities import Budget
from local_model import LocalAgentModel
from project_selection import resolve_chat_project


def main():
    projects = [dict(id=7, name="Fixture", description="A workspace containing meeting notes",
                     resources=[dict(kind="file", path="C:/fixture/update.txt.txt")])]
    cases = [("Explain compound interest", None),
             ("Read the text file I attached", 7),
             ('Write a sentence containing the word "Fixture"', None)]
    passed = True
    model = LocalAgentModel()
    for task, expected in cases:
        budget = Budget()
        diagnostics = []
        project, error = resolve_chat_project(task, projects, "auto", previous_project=7,
                                              model=model, budget=budget, diagnostics=diagnostics)
        selected = project["id"] if project else None
        ok = error is None and selected == expected
        passed &= ok
        print(json.dumps(dict(request=task, passed=ok, project_id=selected, model_calls=budget.models,
                              clarification=error, diagnostics=[asdict(event) for event in diagnostics])), flush=True)
    if not passed:
        raise SystemExit("Semantic context evaluation failed; no phrase-matching fallback was used")


if __name__ == "__main__":
    main()
