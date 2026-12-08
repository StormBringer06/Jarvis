# Project workflow

Use British English consistently in code identifiers, comments, docstrings,
user-facing text, documentation, and Git commit messages. Preserve exact external
API names, protocol fields, and quoted source text where compatibility requires it.

Use Git for versioning. The user has requested pushes to
`https://github.com/StormBringer06/Jarvis.git`.

Commit coherent, verified changes with descriptive messages and push to the
configured remote after completing requested work. Check remote history first;
do not overwrite remote history or force-push without explicit authorisation.

Keep virtual environments, credentials, local project registries, task history,
and personal workspace contents out of Git. Respect `.gitignore`.

Use the project's `.venv/Scripts/python.exe`. Run offline regression tests with
`python -m unittest discover -s tests -v`. Regression tests use temporary
databases and do not write to the personal project registry.

Keep model inference local through Ollama and preserve the zero-paid-API goal.

Jarvis is a general-purpose assistant. Read `docs/architecture.md` before changing
the runtime. Add capabilities through the coordinator and permission-controlled
registry, and distinguish tool execution evidence from model-answer correctness.

Do not route requests, select workflows or infer permissions by matching user
phrases. Use semantic interpretation and typed, evidence-based host checks.
Tests must cover varied wording and legitimate discovered targets when adding
constraints; never treat an observation as proof of the model's interpretation.
