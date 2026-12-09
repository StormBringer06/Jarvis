"""Adaptive task trees: models propose plans; host code owns state and execution.

All descendants share one registry, policy, budget and evidence ledger. A plan is
an interpretation of the request, never permission or a truth certificate.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from inspect import signature
import json
from pathlib import PurePosixPath, PureWindowsPath
from uuid import uuid4

from jsonschema import Draft202012Validator
from langchain_core.utils.function_calling import convert_to_openai_tool

from diagnostics import model_step, ModelCancelled
from evidence import model_tool_message
from records import TaskResult
from capabilities import Effect, BudgetExceeded
from recovery import category, bounded


def obj(properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


def string(limit=400):
    return dict(type="string", maxLength=limit)


def sequence(items, limit=20):
    return dict(type="array", items=items, maxItems=limit)


IDENTIFIER = dict(type="string", pattern="^[A-Za-z][A-Za-z0-9_-]{0,39}$")
PROFILES = {
    "research": "Obtain the requested evidence using the narrowest suitable authorised tool. Preserve original source identity and coverage.",
    "extract": "Extract only requested literal facts. Use the exact required labels, copy each value and select its actual evidence ID. The host derives its supporting quote; never infer absent values.",
    "compose": "Compose the complete requested artefact from supplied facts and evidence. Preserve exact required values and declare actual source IDs.",
    "analyse": "Analyse supplied information. Use deterministic tools for calculations when available. Distinguish observed values from interpretations.",
    "operate": "Prepare exactly the requested registered operation, following its typed contract and scoped path conventions.",
    "coordinate": "Break a bounded objective into smaller specialised tasks and preserve its deliverables and dependencies.",
    "review": "Check the requested requirements against actual results and evidence. Identify gaps; your judgement does not independently verify truth.",
}
GOAL_SCHEMA = obj(dict(id={**IDENTIFIER, "description": "Root deliverable ID. Task goal_ids refer to this exact ID."}, description=string(),
    kind=dict(type="string", enum=["answer", "evidence", "proposal"],
        description="proposal for ANY requested creation or modification of a file, including workbook updates; evidence for inspection or an authorised non-proposal operation such as project creation; answer for a textual reply. Preparing a file change for human approval is proposal, never evidence."),
    path={**string(240), "pattern": r"^(?:[^/\\:][^\\:]*)?$",
        "description": "Scope-relative filename using forward slashes; never include a drive, absolute root or project folder prefix. For proposals: target file. For evidence: source file, or empty if not applicable. For answers: empty. Sheet/cell/range/section selectors belong in description and tool arguments, never appended to path."},
    requires_sources=dict(type="boolean", description="Whether the deliverable's content depends on observed source facts, not tool-checked existence, permission or preservation preconditions."),
    minimum_sources=dict(type="integer", minimum=0, maximum=20, description="Observations needed for the content; use 0 when no source content is required."),
    freshness=dict(type="string", enum=["any", "current", "historical"]),
    required_facts={**sequence(string(60)), "description": "Labels only for exact quoted CONTENT to reproduce, otherwise []. File paths, sheet/cell addresses, formatting codes and supplied operation parameters are NOT quoted content; put those in description/tool arguments, never this list."}))


def intent_goal_schema():
    """Separate source-derived content from fully supplied file operations.

    Supplied mutations are checked against actual candidate bytes. They do not
    need a speculative quotation proof before a candidate exists. Source-based
    content and text answers retain their literal-fact contracts.
    """
    variants = []
    for source_based in (False, True):
        for proposal in (False, True):
            schema = deepcopy(GOAL_SCHEMA)
            fields = schema["properties"]
            fields["kind"] = dict(description=fields["kind"]["description"],
                **(dict(const="proposal") if proposal else dict(type="string", enum=["answer", "evidence"])))
            fields["requires_sources"] = dict(const=source_based)
            fields["minimum_sources"] = dict(type="integer", minimum=1, maximum=20) if source_based else dict(const=0)
            if proposal and not source_based:
                fields["required_facts"] = dict(type="array", items=string(60), maxItems=0,
                    description="Fully supplied file changes use the original request and actual candidate checks, not a pre-execution quotation step.")
            variants.append(schema)
    return dict(anyOf=variants)


def task_schema(tools, goals=None, local_ids=None):
    goal_id = dict(type="string", enum=list(goals)) if goals else IDENTIFIER
    references = sequence(goal_id)
    references["description"] = "Exact IDs from the root goals array, never intermediate outputs or task IDs. Use [] for intermediate gathering/extraction tasks."
    if goals is not None and not goals:
        references = {**references, "items": string(), "maxItems": 0}
    tool_scope = sequence(dict(type="string", enum=list(tools))) if tools else dict(type="array", items=string(), maxItems=0)
    local_id = dict(type="string", enum=list(local_ids)) if local_ids else IDENTIFIER
    dependencies = sequence(deepcopy(local_id))
    if local_ids:
        dependencies.update(uniqueItems=True,
            description="Only sibling task IDs returned in this same replacement array. Prior, failed and parent task IDs are invalid. Successful inherited results are already available without a dependency.")
    return obj(dict(id=deepcopy(local_id), objective=string(700),
        specialist=dict(type="string", enum=list(PROFILES)),
        kind=dict(type="string", enum=["tool", "reason", "delegate"]),
        tool=dict(type="string", enum=["", *tools]), tools=tool_scope,
        depends_on=dependencies, goal_ids=references))


def plan_schema(tools, goals=None):
    fields = dict(tasks=sequence(task_schema(tools, goals), 12), clarification=string(500))
    if goals is None:
        fields = dict(goals=sequence(GOAL_SCHEMA, 12), **fields)
    schema = obj(fields)
    # Optional for stored/scripted plans; current model instructions request a
    # complete advisory list. These descriptions never become execution gates.
    identifiers = dict(type="string", enum=list(goals)) if goals else IDENTIFIER
    schema["properties"]["assumptions"] = sequence(obj(dict(id=IDENTIFIER,
        goal_ids=sequence(identifiers), description=string(500))), 12)
    return schema


def needs_sources(goal):
    return goal["requires_sources"] or goal["minimum_sources"] > 0


def takes_no_arguments(tool, parameters):
    """Only a known no-input native callable can skip argument generation."""
    if parameters.get("properties") or parameters.get("required") or (tool.metadata or {}).get("delegation_outcome") == "proposal":
        return False
    function = getattr(tool, "func", None)
    if not callable(function):
        return False
    try:
        return not signature(function).parameters
    except (TypeError, ValueError):
        return False


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class Bundle:
    receipts: list[str] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)

    def plus(self, other):
        return Bundle(list(dict.fromkeys([*self.receipts, *other.receipts])),
            list({json.dumps(fact, sort_keys=True): fact for fact in [*self.facts, *other.facts]}.values()),
            list(dict.fromkeys([*self.texts, *other.texts])))


class ContractError(ValueError):
    def __init__(self, message, code="contract_failed"):
        super().__init__(message)
        self.code = code


class ExecutionBoundary(RuntimeError):
    def __init__(self, message, code="access_denied"):
        super().__init__(message)
        self.code = code


class ScopeTransition(RuntimeError):
    pass


class Delegation:
    def __init__(self, task, context):
        self.task, self.context = task, context
        self.goals, self.nodes = [], []
        self.assumptions = []
        self.outputs = {}
        self.answers = {}
        self.scope_transition = None
        self.clarification = ""
        self.stopped = False
        self.failures = {}
        self.pending_answers = {}
        self.pending_workers = {}
        # Raw attempts stay task-local; plans retain only codes and receipt IDs.
        self.attempts, self.recovery = {}, {}
        self.state = dict(version=1, status="planning", goals=self.goals, nodes=self.nodes,
                          assumptions=self.assumptions,
                          project_id=context.project.get("id") if context.project else None,
                          note="Plan interpretation and model outputs remain unverified. Approval is separate.")
        context.task_plan = self.state

    def publish(self):
        if self.clarification:
            self.state["question"] = self.clarification
        callback = getattr(self.context.policy.permission_gate, "set_plan", None)
        if callable(callback):
            callback(self.state)

    def cancelled(self):
        if getattr(self.context.policy.permission_gate, "cancelled", False) is True:
            raise ModelCancelled("Delegated task cancelled")

    def available(self, allowed=None):
        tools = self.context.registry.available(self.context.policy)
        return [tool for tool in tools if allowed is None or tool.name in allowed]

    def receipts(self, bundle):
        allowed = set(bundle.receipts)
        return [receipt for receipt in self.context.registry.history if receipt.call_id in allowed and receipt.status == "succeeded"]

    def sources(self, bundle):
        return [receipt.call_id for receipt in self.receipts(bundle) if receipt.artifact.get("observation")]

    def fact_evidence(self, bundle):
        result = {"user": ("", self.task)}
        for index, turn in enumerate(self.context.conversation, 1):
            text = turn.get("task") or turn.get("request")
            if isinstance(text, str) and text:
                result[f"user_previous_{index}"] = ("", text)
        for receipt in self.receipts(bundle):
            if receipt.artifact.get("kind") != "edit_proposal":
                result[f"e{len(result)}"] = (receipt.call_id, receipt.content)
        return result

    def literal_facts(self, records, inputs):
        evidence = self.fact_evidence(inputs)
        result = []
        for record in records:
            identifier, content = evidence[record["evidence_id"]]
            value = record["value"]
            if not value or value not in content:
                raise ContractError("The selected evidence does not contain this literal value", "unsupported_fact")
            lines = [line for line in content.splitlines() if value in line]
            quote = min(lines, key=len) if lines else content
            fact = dict(label=record["label"], value=value, quote=quote, observation_id=identifier)
            if not identifier and record["evidence_id"] != "user":
                fact["request_id"] = record["evidence_id"]
            result.append(fact)
        return result

    def references(self, bundle):
        records = []
        for key, (identifier, content) in self.fact_evidence(bundle).items():
            if not identifier and key != "user":
                records.append(dict(role="user_request", priority=90, content=json.dumps(dict(
                    evidence_id=key, text=content, note="Prior user text, not a tool observation or permission grant."))))
        evidence_ids = {identifier: key for key, (identifier, _) in self.fact_evidence(bundle).items() if identifier}
        for receipt in self.receipts(bundle):
            message = model_tool_message(receipt.message(), 24000, include_header=False)
            records.append(dict(role="tool", tool=receipt.name, status=receipt.status, content=message.content,
                evidence_id=evidence_ids.get(receipt.call_id),
                source_observation=message.additional_kwargs["source_observation"],
                evidence_visibility=message.additional_kwargs["evidence_visibility"]))
            if receipt.artifact.get("kind") == "edit_proposal":
                records.append(dict(role="prepared_artefact_request", priority=80, content=json.dumps(dict(
                    proposal_id=receipt.artifact["proposal_id"], tool=receipt.name, arguments=receipt.arguments,
                    note="Prepared tool inputs, not an applied file or original source evidence."))))
        if bundle.facts:
            records.append(dict(role="extracted_facts", priority=92, content=json.dumps(bundle.facts)))
        for text in bundle.texts:
            records.append(dict(role="worker_output", priority=85, content=text))
        return records

    def call(self, stage, schema, instruction, request, references, *, selected_tool=None, output_tokens=2048):
        self.cancelled()
        def generate():
            response = self.context.model.structured_task(stage, schema, instruction, request, references,
                output_tokens=output_tokens)
            self.cancelled()
            value = None
            try:
                value = json.loads(response.content)
                errors = list(Draft202012Validator(schema).iter_errors(value))
                if errors:
                    error = errors[0]
                    raise ContractError(f"Invalid structured result at {'.'.join(map(str, error.absolute_path)) or 'root'} ({error.validator})", "invalid_schema")
            except ValueError as exc:
                failure = ContractError(str(exc) if isinstance(exc, ContractError) else "Invalid structured JSON", getattr(exc, "code", "invalid_json"))
                failure.proposed_result = value if isinstance(value, dict) else None
                failure.response_metadata, failure.usage_metadata = response.response_metadata, response.usage_metadata
                raise failure from None
            return response
        response = model_step(self.context.budget, self.context.diagnostics, stage, generate, selected_tool=selected_tool)
        return json.loads(response.content)

    def plan(self, objective, allowed, inputs, produces=None, *, failures=()):
        tools = self.available(allowed)
        catalogue = [dict(name=tool.name, description=tool.description[:240], inputs=list(tool.args),
            file_scope=(tool.metadata or {}).get("file_scope"),
            snapshots=(tool.metadata or {}).get("snapshot_inventory", [])) for tool in tools]
        instruction = (
            "Create a small executable plan for the objective, not an answer or private reasoning. "
            "Requested outcomes have already been interpreted independently of this plan. Do not reinterpret "
            "or add requirements. Put uncertain operational prerequisites in assumptions, not in deliverables. "
            "Return assumptions as a complete list for the pending goals, using [] when none are needed. "
            "Assumptions are tentative explanations, not facts, required reads or permission grants. "
            "Reconsider unsupported assumptions using actual results during recovery; remove ones that caused pointless work. "
            "Tasks may use a registered tool once, reason over inputs, or delegate into a further plan. "
            "Use specialised workers and dependencies to make each task narrow. Delegate further only when useful. "
            "Choose roles from the profiles. Tool tasks name an exact registered tool; other tasks leave tool empty. "
            "tools is a permitted subset for further delegation; a tool task always includes its selected tool. "
            "It also bounds the worker's internal tool loop. Include the scoped gathering and proposal tools "
            "needed to finish its goals. A proposal worker can read inputs and prepare changes in one task; "
            "separate gathering/composition nodes are optional. "
            "depends_on uses sibling task IDs. goal_ids contains ONLY exact IDs from the goals array. "
            "Intermediate gathering/extraction tasks use goal_ids=[]; their outputs flow through depends_on, "
            "not through root goal IDs. Never invent intermediate goals. Never form cycles. "
            "Distinguish gathering evidence, extracting literal facts and composing when the task benefits. "
            "Inline supplied facts and generated content need no arbitrary source read. "
            "Use the supplied active project metadata directly; do not allocate tasks to rediscover which project is selected. "
            "Unknown filesystem state requires a registered observation tool, not a reasoning-only prerequisite. "
            "A producing tool may run directly when its required inputs are supplied; do not invent mandatory preview checks. "
            "Do not turn tool-checked existence, permissions or preservation conditions into required_facts "
            "or source-content requirements. Preserve genuine user requests for evidence separately. "
            "A source filename is not its contents. Use recall for historical snapshots when requested. "
            "The host only prepares proposals: human approval is separate, and a proposal is not an applied write. "
            "A proposal goal names the requested relative output path. Source-based goals require sources. "
            "For requested exact named facts, required_facts lists stable labels; an extraction worker must supply "
            "those labels with literal quotes before the final artefact/answer is dispatched. "
            "A separate extractor is useful for complex inputs; a simple tool worker may return the needed facts alongside its arguments. "
            "Do not require literal facts for creative writing. "
            "Choose clarification if genuinely necessary inputs cannot be obtained. No plan grants access.\n"
            + json.dumps(dict(profiles=PROFILES, tools=catalogue,
                fixed_goals=self.goals if produces is not None else [],
                project=self.context.project, retained_sources=self.context.registry.retained_inventory()), default=str))
        references = self.references(inputs)
        if self.assumptions:
            references.append(dict(role="planning_assumptions", priority=85,
                content=json.dumps([item for item in self.assumptions if item["status"] == "tentative"])))
        if failures:
            references.append(dict(role="recovery_context", priority=110,
                content=json.dumps(dict(failures=failures, note="Failure context is not successful execution evidence."))))
        for turn in self.context.conversation:
            references.append(dict(role="earlier_conversation", content=json.dumps(
                {key: turn.get(key) for key in ("task", "result", "status")}, default=str)))
        return self.call("planning", plan_schema([tool.name for tool in tools], produces), instruction,
            f"Original request: {self.task}\nCurrent objective: {objective}", references)

    def validate_tasks(self, tasks, allowed, produces):
        if len(self.nodes) + len(tasks) > self.context.budget.max_plan_nodes:
            raise ContractError("Task-node limit reached")
        identifiers = [task["id"] for task in tasks]
        if len(set(identifiers)) != len(identifiers):
            raise ContractError("Task IDs must be distinct within a plan")
        for task in tasks:
            if not set(task["tools"]).issubset(allowed) or task["tool"] and task["tool"] not in allowed:
                raise ContractError("A child cannot broaden its parent's tool scope")
            if task["kind"] == "tool" and not task["tool"]:
                raise ContractError("A tool task needs a registered tool. If this work needs no tool because its inputs are already available, use kind=reason and tool=''; use kind=delegate for a child plan. Otherwise select an appropriate authorised tool.")
            if task["kind"] != "tool" and task["tool"]:
                raise ContractError("Only tool workers may select a tool")
            if not set(task["depends_on"]).issubset(identifiers) or task["id"] in task["depends_on"]:
                raise ContractError("Invalid sibling dependencies")
            if not set(task["goal_ids"]).issubset(produces):
                raise ContractError(f"Task {task['id']}: goal_ids must refer to root goal IDs {sorted(produces)}. Intermediate tasks use [].")
        pending, done = list(tasks), set()
        while pending:
            ready = [task for task in pending if set(task["depends_on"]).issubset(done)]
            if not ready:
                raise ContractError("Cyclic task dependencies")
            for task in ready:
                done.add(task["id"])
                pending.remove(task)

    def extract_goals(self, allowed):
        """Use the existing checker before any planner has proposed a workflow."""
        feedback = None
        for attempt in range(2):
            try:
                proposal = dict(goals=[], clarification="")
                if feedback:
                    proposal["validation_feedback"] = feedback
                result = self.check_goals(proposal, allowed)
                goals, question, _ = result
                if question:
                    return result
                identifiers = [goal["id"] for goal in goals]
                if not identifiers or len(identifiers) != len(set(identifiers)):
                    raise ContractError("Requested outcomes need distinct IDs", "invalid_outcomes")
                artefacts = set()
                for goal in goals:
                    path = goal["path"]
                    if path and (PureWindowsPath(path).drive or PureWindowsPath(path).root
                                 or ".." in PureWindowsPath(path).parts):
                        raise ContractError("Requested filenames must be relative to the registered scope", "invalid_outcomes")
                    if goal["kind"] == "proposal" and path:
                        key = fingerprint({key: value for key, value in goal.items() if key != "id"})
                        if key in artefacts:
                            raise ContractError("Identical file-outcome contracts differ only by ID. Combine requirements for one artefact, or distinguish genuinely separate output scopes.", "duplicate_outcomes")
                        artefacts.add(key)
                return result
            except ContractError as exc:
                feedback = dict(code=exc.code, message=str(exc)[:700])
                self.state["intent_validation_issue"] = self.state["planning_issue"] = str(exc)[:700]
                if attempt or self.context.budget.models >= self.context.budget.max_models:
                    raise
                self.state["intent_corrections"] = 1

    def accept_assumptions(self, plan, produces):
        """Root-only advisory revisions; completed goals and intent are immutable."""
        if "assumptions" not in plan:
            return
        pending = set(produces)
        values = plan["assumptions"]
        if len({item["id"] for item in values}) != len(values):
            raise ContractError("Assumption IDs must be distinct within a revision", "invalid_schema")
        if any(not set(item["goal_ids"]).issubset(pending) for item in values):
            raise ContractError("Assumptions may refer only to pending outcomes", "invalid_schema")
        for item in self.assumptions:
            if item["status"] == "tentative" and (not item["goal_ids"] or set(item["goal_ids"]) & pending):
                item["status"] = "superseded"
        revision = self.state.get("assumption_revisions", 0) + 1
        self.state["assumption_revisions"] = revision
        self.assumptions.extend({**deepcopy(item), "revision": revision, "status": "tentative"} for item in values)

    def check_goals(self, proposal, allowed):
        """Review requested outcomes before freezing them; never approve execution."""
        empty = dict(type="array", items=GOAL_SCHEMA, maxItems=0)
        extracting = not proposal["goals"]
        common = dict(note=string(500))
        schema = dict(anyOf=[
            obj(dict(**common, decision=dict(const="accept"), goals=empty, question=dict(const=""))),
            obj(dict(**common, decision=dict(const="revise"),
                goals={**sequence(GOAL_SCHEMA, 12), "minItems": 1}, question=dict(const=""))),
            obj(dict(**common, decision=dict(const="clarify"), goals=empty,
                question=dict(type="string", minLength=1, maxLength=500)))])
        if extracting:
            schema["anyOf"] = [obj(dict(**common, decision=dict(type="string", enum=["accept", "revise"]),
                goals={**sequence(intent_goal_schema(), 12), "minItems": 1}, question=dict(const=""))), schema["anyOf"][-1]]
        references = [] if extracting else [dict(role="proposed_outcomes", content=json.dumps(dict(
            goals=proposal["goals"], question=proposal["clarification"])))]
        if extracting and proposal.get("validation_feedback"):
            references.append(dict(role="intent_validation_feedback", priority=110,
                content=json.dumps(proposal["validation_feedback"])))
        for turn in self.context.conversation:
            references.append(dict(role="earlier_conversation", content=json.dumps(
                {key: turn.get(key) for key in ("task", "result", "status")}, default=str)))
        result = self.call("goal_check", schema,
            ("Interpret the user's requested outcomes directly, before any execution plan exists. "
             "Return the complete outcome set independently of possible tools, subtasks or prerequisites. "
             if extracting else "Check ONLY whether the proposed deliverables capture the user's intended outcomes. ") +
            "The original request and relevant conversation define intent; the proposed outcomes are fallible. "
            "Do not plan tasks, execute tools, answer the request, or approve anything. "
            "Distinguish an answer, actual evidence gathering, and preparing a file/workbook change for separate approval. "
            "A request to change an artefact needs a proposal goal, not merely an explanation of how to change it. "
            "Keep every independently requested outcome; remove invented requirements or outputs. "
            "Group constraints for one output artefact into one proposal goal, describing all requested changes. "
            "Individual value, formatting and preservation parameters are not separate deliverables. "
            "The planner can still split execution into specialised tasks. Do not duplicate identical file outcomes. "
            "Do not turn supplied text or creative content into an external-source requirement. "
            "Required_facts are literal content to reproduce, not operational conditions to prove. "
            "Target existence, access and preservation are checked by registered tools with their normal permissions; "
            "do not invent a separate source-content requirement for those checks when the requested values are supplied. "
            "Keep source requirements when the requested content really depends on observed data, or evidence is itself requested. "
            "When all requested content or operation values are supplied, requires_sources is false and minimum_sources is 0. "
            "A positive minimum_sources is a genuine observation requirement, even if requires_sources is false; "
            "do not create that contradiction for supplied content. "
            "Literal required_facts are exact values to preserve from supplied/observed evidence, not every general-knowledge claim. "
            "Tool parameter names, target addresses, formatting codes and routine validation conditions are not "
            "quoted-content requirements. Put requested operation values in the description; the typed tool "
            "contract and candidate review check those. Use required_facts only for exact content the user "
            "needs reproduced, not labels invented to describe an implementation step. "
            "A fully supplied file change has no pre-execution quotation requirement: required_facts=[]; "
            "the original request and candidate review check its supplied values. Source-derived content still "
            "needs real observations and exact source values where requested. "
            "Freshness alone need not require a source. Use a relative scoped path for a known artefact. "
            "Check that path is only the filesystem file path. Keep resource selectors such as worksheet names, "
            "cell/range addresses and document sections in the description/tool arguments, not appended to path. "
            + ("Accept by returning the complete requested goals and an empty question. " if extracting else
             "Accept only a complete suitable set, returning goals=[] and question empty. "
             "Revise by returning the complete corrected goal set; it replaces the draft before goals freeze. ") +
            "Clarify only a genuine ambiguity that the request/conversation and available tools cannot resolve. "
            "Permission requests, unread files and routine tool choices are not reasons to ask the user to restate the task. "
            "A proposed question is not evidence of ambiguity. If its answer is already available, revise instead. "
            "The note is a short mismatch summary, never private reasoning. This judgement remains unverified.\n"
            + json.dumps(dict(project=self.context.project, tools=[dict(name=tool.name,
                description=tool.description[:160], outcome=(tool.metadata or {}).get("delegation_outcome"))
                for tool in self.available(allowed)]), default=str), self.task, references)
        self.state["goal_check"] = dict(decision=result["decision"], note=result["note"],
            phase="request_interpretation" if extracting else "draft_review",
            proposed_goals=deepcopy(proposal["goals"]), unverified=True)
        self.publish()
        return (result["goals"] if extracting or result["decision"] == "revise" else proposal["goals"],
                result["question"], result["decision"] == "revise")

    def add_nodes(self, tasks, parent, allowed, produces, owner=None):
        self.validate_tasks(tasks, allowed, produces)
        result = []
        for task in tasks:
            node = {**deepcopy(task), "key": f"{parent}/{task['id']}", "parent": parent,
                    "owner": owner, "status": "pending", "receipt_ids": [], "source_ids": [], "issue": ""}
            self.nodes.append(node)
            result.append(node)
        return result

    def required(self, node):
        return [goal for goal in self.goals if goal["id"] in node["goal_ids"]]

    def requirements(self, node):
        """Only this branch's deliverables, including downstream consumers."""
        selected, pending = set(), [node]
        by_key = {item["key"]: item for item in self.nodes}
        visited = set()
        while pending:
            current = pending.pop()
            if current["key"] in visited:
                continue
            visited.add(current["key"])
            selected.update(current["goal_ids"])
            selected.update(current.get("worker_goal_ids", []))
            if current.get("owner") in by_key:
                pending.append(by_key[current["owner"]])
            for sibling in self.nodes:
                if sibling["parent"] == current["parent"] and current["id"] in sibling["depends_on"]:
                    pending.append(sibling)
        return [goal for goal in self.goals if goal["id"] in selected and goal.get("status", "pending") == "pending"]

    def capture_failure(self, node, error):
        attempt = deepcopy(self.attempts.get(node["key"], {}))
        proposed = getattr(error, "proposed_result", None)
        if isinstance(proposed, dict):
            attempt.update(arguments=proposed.get("arguments"), worker_claim={key: proposed[key]
                for key in ("status", "text", "facts", "source_observations") if key in proposed})
        receipt = next((item for item in self.context.registry.history if item.call_id == attempt.get("receipt_id")), None)
        code = "budget_exhausted" if isinstance(error, BudgetExceeded) else getattr(error, "code", "tool_failure")
        packet = dict(category=category(code), code=code, message=str(error)[:1200],
            attempted_tool=attempt.get("tool"), arguments=bounded(attempt.get("arguments")),
            worker_claim=bounded(attempt.get("worker_claim"), 1800),
            dispatch="returned" if receipt else "not_dispatched", receipt_id=receipt.call_id if receipt else None,
            observed_result=None, unmet_requirements=[deepcopy(goal) for goal in self.requirements(node)],
            retained_goal_ids=[goal["id"] for goal in self.required(node) if goal["status"] != "pending"],
            remaining_budget=dict(models=max(0, self.context.budget.max_models-self.context.budget.models),
                tools=max(0, self.context.budget.max_tools-self.context.budget.tools)),
            note="Worker claims are unverified. Failed calls and withheld proposals are not source evidence. Do not repeat completed work.")
        if receipt:
            packet["observed_result"] = dict(status=receipt.status, content=bounded(receipt.content, 4000),
                feedback=bounded({key: receipt.artifact[key] for key in ("error", "requirement_review") if key in receipt.artifact}, 2500))
            review = receipt.artifact.get("requirement_review", {})
            if review.get("differences"):
                packet["candidate_differences"] = bounded(review["differences"], 5000)
        self.recovery[node["key"]] = packet
        node["failure"] = dict(category=packet["category"], code=code, receipt_id=packet["receipt_id"])
        return packet

    def recovery_references(self, node, inputs):
        references = self.references(inputs)
        if node["key"] in self.recovery:
            references.append(dict(role="recovery_context", priority=110, content=json.dumps(self.recovery[node["key"]])))
        return references

    def progress(self):
        """Novel successful data and fulfilled goals; renaming work is not progress."""
        receipts = {fingerprint([receipt.name, receipt.arguments,
            None if receipt.artifact.get("kind") == "edit_proposal" else receipt.content])
            for receipt in self.context.registry.history if receipt.status == "succeeded"}
        facts = {fingerprint([fact["label"], fact["value"], fact["quote"]])
            for bundle in self.outputs.values() for fact in bundle.facts}
        return fingerprint([sorted(receipts), sorted(facts),
            [(goal["id"], goal["status"]) for goal in self.goals], self.state.get("project_id")])

    def record_failure(self, node, error):
        self.capture_failure(node, error)
        key = fingerprint([node["kind"], node["tool"], sorted(node["tools"]), sorted(node["goal_ids"]),
                           error.code, str(error), self.progress()])
        self.failures[key] = self.failures.get(key, 0) + 1
        node["repeated_failures"] = self.failures[key]
        if self.failures[key] >= 3:
            raise ContractError("Repeated failure without new evidence or a fulfilled deliverable; reallocate this work.", "no_progress")

    def response(self):
        parts = [self.answers[goal["id"]] for goal in self.goals if goal["id"] in self.answers]
        unfinished = [goal["description"] for goal in self.goals if goal["status"] == "pending"]
        if unfinished:
            parts.append("Unfinished deliverables: " + "; ".join(unfinished))
        issues = list(dict.fromkeys(node["issue"] for node in self.nodes if node["status"] == "blocked" and node["issue"]))
        if issues:
            parts.append("Blocked work: " + "; ".join(issues[-4:]))
        if self.state.get("issue"):
            parts.append("Plan stopped: " + self.state["issue"])
        if any(goal["status"] == "awaiting_approval" for goal in self.goals):
            parts.append("Prepared changes require separate host review and human approval. No file has been written.")
        if self.clarification:
            parts.append(self.clarification)
        return "\n\n".join(parts) or "Planned evidence gathering finished; interpretations remain unverified."

    def fact_map(self, bundle):
        result = {}
        for fact in bundle.facts:
            if fact["label"] in result and result[fact["label"]]["value"] != fact["value"]:
                raise ContractError("Conflicting values need distinct fact labels or clarification")
            result[fact["label"]] = fact
        return result

    def validate_facts(self, facts, inputs):
        receipts = {receipt.call_id: receipt.content for receipt in self.receipts(inputs)}
        links = []
        for fact in facts:
            request_id = fact.get("request_id", "user")
            request = self.fact_evidence(inputs).get(request_id)
            source = (receipts.get(fact["observation_id"]) if fact["observation_id"] else
                request[1] if request and not request[0] else None)
            if source is None or not fact["quote"] or fact["quote"] not in source:
                raise ContractError("A fact needs an exact quote from supplied text or an available successful receipt")
            if not fact["value"] or fact["value"] not in fact["quote"]:
                raise ContractError("A literal fact value must occur in its supporting quote")
            links.append(dict(label=fact["label"], receipt_id=fact["observation_id"],
                quote_start=source.find(fact["quote"]), quote_length=len(fact["quote"]),
                value_start=fact["quote"].find(fact["value"]), value_length=len(fact["value"])))
            if "request_id" in fact:
                links[-1]["request_id"] = request_id
        return links

    def validate_sources(self, goals, source_ids, inputs):
        allowed = set(self.sources(inputs))
        if len(set(source_ids)) != len(source_ids) or not set(source_ids).issubset(allowed):
            raise ContractError("Use distinct source observations from this worker's actual inputs", "invalid_source_ids")
        receipts = {receipt.call_id: receipt for receipt in self.receipts(inputs)}
        for goal in goals:
            if needs_sources(goal) and len(source_ids) < max(1, goal["minimum_sources"]):
                raise ContractError("This deliverable requires actual source observations")
            for identifier in source_ids:
                historical = bool(receipts[identifier].artifact.get("retained_from"))
                if goal["freshness"] == "historical" and not historical or goal["freshness"] == "current" and historical:
                    raise ContractError("Source freshness does not match the deliverable")

    def validate_values(self, goals, facts, content):
        mapping = self.fact_map(facts)
        for goal in goals:
            for label in goal["required_facts"]:
                if label not in mapping:
                    raise ContractError(f"Missing quoted fact record: {label}", "missing_fact")
                if mapping[label]["value"] not in content:
                    raise ContractError(f"Output omits the required literal fact: {label}", "omitted_fact")

    def worker_tool(self, node, allowed, goals):
        if node["kind"] != "tool":
            if any(goal["kind"] != "answer" for goal in goals):
                raise ContractError("Reasoning cannot fulfil an evidence or proposal goal. Allocate a suitable tool worker.", "incompatible_goal_kind")
            return None
        tool = next((tool for tool in self.available(allowed) if tool.name == node["tool"]), None)
        if tool is None:
            raise ContractError("Selected tool is no longer available within this scope", "missing_tool")
        proposal_tool = (tool.metadata or {}).get("delegation_outcome") == "proposal"
        if any(goal["kind"] == "proposal" for goal in goals) and not proposal_tool:
            raise ContractError("A proposal goal needs a proposal tool. Gathering inputs is a separate prerequisite.", "incompatible_goal_kind")
        if proposal_tool and any(goal["kind"] == "evidence" for goal in goals):
            raise ContractError("An unapplied proposal cannot fulfil an evidence goal. Split gathering and preparation.", "incompatible_goal_kind")
        if proposal_tool and not any(goal["kind"] == "proposal" for goal in goals):
            raise ContractError("A proposal worker must identify its actual proposal deliverable", "incompatible_goal_kind")
        return tool

    def finish_answer(self, node):
        answer, inputs, allowed = self.pending_answers[node["key"]]
        answer["issue"] = node["issue"]
        node["phase"] = "answering"
        self.publish()
        output = self.work(answer, inputs, allowed, answering=True)
        for key in ("fact_links", "declared_sources", "expansions"):
            if key in answer:
                node[key] = answer[key]
        return output

    def work(self, node, inputs, allowed, *, answering=False):
        if not answering and any(goal["kind"] == "proposal" for goal in self.required(node)):
            return self.proposal_worker(node, inputs, allowed)
        return self.worker_step(node, inputs, allowed, answering=answering)

    def proposal_worker(self, node, inputs, allowed):
        """A scoped tool loop; actual receipts, never prose, fulfil change goals."""
        scope = set(node["tools"]) | ({node["tool"]} if node["tool"] else set())
        if not scope.issubset(allowed):
            raise ContractError("A worker cannot broaden its assigned scope", "missing_tool")
        session = self.pending_workers.setdefault(node["key"], dict(inputs=inputs,
            next_tool=node["tool"] or None, target=None, done=set(), feedback="", choices={}, operations={}))
        if node["issue"]:
            session["feedback"] = node["issue"]
        goals = self.required(node)
        while True:
            self.cancelled()
            pending = [goal for goal in goals if goal["id"] not in session["done"]]
            if not pending:
                return session["inputs"]
            if all(goal["kind"] == "answer" for goal in pending):
                answer = {**node, "kind": "reason", "tool": "", "specialist": "analyse",
                    "goal_ids": [goal["id"] for goal in pending]}
                session["inputs"] = self.worker_step(answer, session["inputs"], scope)
                for goal in pending:
                    goal["status"] = "satisfied_unverified"
                    session["done"].add(goal["id"])
                continue
            tools = self.available(scope)
            if session["next_tool"] is None:
                if any(goal["kind"] == "proposal" for goal in pending) and not any(
                        (tool.metadata or {}).get("delegation_outcome") == "proposal" for tool in tools):
                    raise ContractError("This worker has no scoped proposal tool; the root must reallocate the remaining work.", "missing_tool")
                schema = obj(dict(action=dict(type="string", enum=["tool", "delegate", "blocked"]),
                    tool=dict(type="string", enum=["", *[tool.name for tool in tools]]),
                    goal_id=dict(type="string", enum=["", *[goal["id"] for goal in pending]]), text=string(500)))
                choice = self.call("worker_selection", schema,
                    "Choose the next scoped tool needed to fulfil the remaining goals. You may gather inputs, "
                    "calculate, inspect or prepare a proposal in any useful order. No fixed read sequence is required. "
                    "Use goal_id for the proposal a producing tool will prepare; gathering tools leave it empty. "
                    "Host-supplied file_scope metadata binds each tool's project/resource; do not ask the user "
                    "to supply an already bound project path. A gathering tool's result is not a prerequisite "
                    "for invoking it. An operation is not an approved write. Prose cannot fulfil a proposal. Delegate only if "
                    "decomposition is useful; blocked explains a missing input or capability. Never broaden scope.\n"
                    + json.dumps(dict(goals=pending, project=self.context.project, feedback=session["feedback"], tools=[dict(name=tool.name,
                        description=tool.description[:240], file_scope=(tool.metadata or {}).get("file_scope"),
                        outcome=(tool.metadata or {}).get("delegation_outcome")) for tool in tools]), default=str),
                    self.task + "\nSubtask: " + node["objective"], self.recovery_references(node, session["inputs"]))
                if choice["action"] == "blocked":
                    raise ContractError(choice["text"] or "Worker needs missing inputs", "worker_blocked")
                if choice["action"] == "delegate":
                    output = self.expand(node, session["inputs"], scope)
                    session["inputs"] = output
                    session["done"].update(goal["id"] for goal in goals if goal["status"] != "pending")
                    continue
                if not choice["tool"]:
                    raise ContractError("Select an actual scoped tool", "missing_tool")
                session["next_tool"], session["target"] = choice["tool"], choice["goal_id"]
            selected = next((tool for tool in tools if tool.name == session["next_tool"]), None)
            if selected is None:
                raise ContractError("Selected tool is outside this worker's scope", "missing_tool")
            self.attempts[node["key"]] = dict(tool=selected.name)
            producer = (selected.metadata or {}).get("delegation_outcome") == "proposal"
            proposals = [goal for goal in pending if goal["kind"] == "proposal"]
            target = next((goal for goal in proposals if goal["id"] == session["target"]), None)
            if producer and target is None:
                if len(proposals) != 1:
                    session["next_tool"] = None
                    session["feedback"] = "Choose the pending proposal goal for the producing tool."
                    continue
                target = proposals[0]
            if producer and needs_sources(target) and len(self.sources(session["inputs"])) < max(1, target["minimum_sources"]):
                session["feedback"] = "Gather the missing actual source observations before constructing this proposal."
                key = fingerprint([selected.name, target["id"], self.progress()])
                session["choices"][key] = session["choices"].get(key, 0) + 1
                session["next_tool"] = None
                if session["choices"][key] >= 2:
                    raise ContractError(session["feedback"], "missing_sources")
                continue
            view = {**node, "kind": "tool", "tool": selected.name,
                "goal_ids": [target["id"]] if producer else [],
                "worker_goal_ids": node["goal_ids"], "gathering": not producer, "issue": session["feedback"] or node["issue"]}
            node["active_tool"], node["phase"] = selected.name, "preparing" if producer else "gathering"
            self.publish()
            try:
                session["inputs"] = self.worker_step(view, session["inputs"], scope)
            except ContractError as exc:
                session["feedback"] = str(exc)
                raise
            if self.scope_transition is not None:
                raise ScopeTransition()
            receipt = self.receipts(session["inputs"])[-1]
            if producer:
                matching = [item for item in self.receipts(session["inputs"]) if item.artifact.get("kind") == "edit_proposal"
                    and (not target["path"] or item.arguments.get("relative_path") == target["path"])]
                if not matching:
                    raise ContractError("This goal needs an actual proposal for its target path", "incompatible_goal_kind")
                receipt = matching[-1]
                target["status"] = "awaiting_approval"
                session["done"].add(target["id"])
                node.setdefault("goal_receipts", {}).setdefault(target["id"], []).append(receipt.call_id)
                for key in ("fact_links", "declared_sources"):
                    if key in view:
                        node[key] = view[key]
            else:
                for goal in pending:
                    if goal["kind"] != "evidence" or receipt.artifact.get("ok") is not True or receipt.artifact.get("kind") == "edit_proposal":
                        continue
                    if goal["path"] and receipt.arguments.get("relative_path") != goal["path"]:
                        continue
                    identifiers = [item.call_id for item in self.receipts(session["inputs"])
                        if item.artifact.get("observation") and (goal["freshness"] == "any" or
                        bool(item.artifact.get("retained_from")) == (goal["freshness"] == "historical"))]
                    if needs_sources(goal) and len(identifiers) < max(1, goal["minimum_sources"]):
                        continue
                    self.validate_sources([goal], identifiers, session["inputs"])
                    self.answers[goal["id"]] = receipt.content
                    goal["status"] = "satisfied_unverified"
                    session["done"].add(goal["id"])
                    node.setdefault("goal_receipts", {})[goal["id"]] = [receipt.call_id]
            key = fingerprint([selected.name, receipt.arguments, self.progress()])
            session["operations"][key] = session["operations"].get(key, 0) + 1
            if session["operations"][key] >= 2:
                raise ContractError("The worker repeated an operation without new data or a fulfilled goal.", "no_progress")
            session["next_tool"], session["target"], session["feedback"] = None, None, ""

    def worker_step(self, node, inputs, allowed, *, answering=False):
        if not answering and node["key"] in self.pending_answers:
            return self.finish_answer(node)
        goals = self.required(node)
        tool = self.worker_tool(node, allowed, goals)
        self.attempts[node["key"]] = dict(tool=tool.name if tool else None)
        requirements = self.requirements(node)
        consuming_goals = [goal for goal in goals if goal["kind"] != "evidence"
                           and not (tool and goal["kind"] == "answer")]
        sources = self.sources(inputs)
        instruction = (PROFILES[node["specialist"]] +
            "\nPerform only this bounded subtask. Keep original evidence distinct from model interpretations. "
            "Use status delegate if the subtask needs decomposition, or blocked for missing inputs; "
            "in those cases arguments is null and text states the missing work. "
            "A result is not permission, human approval, or independently verified truth.\n"
            + json.dumps(dict(deliverables=goals, source_observations=sources, prior_feedback=node["issue"])))
        project = self.context.project
        instruction += ("\nHost working context (registration metadata, not evidence of file existence or contents):\n"
            + json.dumps(dict(active_project={key: project.get(key) for key in ("id", "name", "root_path")}
                if project else None, assigned_tools=[dict(name=selected.name,
                    file_scope=(selected.metadata or {}).get("file_scope")) for selected in self.available(
                        set(node["tools"]) | ({node["tool"]} if node["tool"] else set()))]), default=str)
            + "\nUse this supplied project identity directly. Do not ask the user to repeat a bound root path. "
            "A reasoning worker can interpret supplied information but cannot establish unknown filesystem state "
            "without an actual observation tool. Keep metadata and observed evidence distinct.")
        instruction += "\nRead-only requirements for this branch; intermediate tasks supply its downstream workers:\n" + json.dumps(
            [{key: goal[key] for key in ("id", "description", "kind", "required_facts")} for goal in requirements])
        instruction += ("\nFor each new literal fact choose an evidence_id and copy its value exactly. "
            "evidence_id=user refers only to the original request, not the subtask or planner's paraphrase. "
            "Tool records identify their own evidence_id. The host derives the supporting quote; do not copy quotes or invent evidence.\n"
            + json.dumps({key: identifier or ("Original user request" if key == "user" else "Prior user request")
                          for key, (identifier, _) in self.fact_evidence(inputs).items()}))
        source_schema = sequence(dict(type="string", enum=sources) if sources else string())
        source_schema["uniqueItems"] = True
        if not sources:
            source_schema["maxItems"] = 0
        required_source_count = max((max(1, goal["minimum_sources"]) for goal in consuming_goals if needs_sources(goal)), default=0)
        if answering and node["answer_receipt_id"] in sources:
            required_source_count = max(1, required_source_count)
        if required_source_count and len(sources) < required_source_count:
            raise ContractError("Required source observations have not yet been gathered", "missing_sources")
        if required_source_count:
            source_schema["minItems"] = required_source_count
        common = dict(status=dict(type="string", enum=["result", "delegate", "blocked"]), text=string(4000),
                      source_observations=source_schema)
        labels = sorted({label for goal in requirements for label in goal["required_facts"]})
        fact_schema = obj(dict(label=dict(type="string", enum=labels) if labels else string(60), value=string(800),
            evidence_id=dict(type="string", enum=list(self.fact_evidence(inputs)))))
        common["facts"] = sequence(fact_schema)
        if not labels:
            common["facts"]["maxItems"] = 0
        if tool and (tool.metadata or {}).get("delegation_outcome") != "proposal":
            # Arguments are requested before this operation has returned. Prior
            # validated facts remain in inputs; extract new facts from actual
            # results in a subsequent answer, reasoning or producing step.
            common["facts"]["maxItems"] = 0
            instruction += ("\nThis call only constructs the tool request. Return facts=[] and no answer yet. "
                "The host will return its actual result to this worker for answering; answer requirements apply then.")
        if tool:
            definition = deepcopy(convert_to_openai_tool(tool)["function"])
            parameters = definition["parameters"]
            definitions = parameters.pop("$defs", {})
            properties = parameters.get("properties", {})
            if "source_observations" in properties:
                properties["source_observations"] = sequence(dict(type="string", enum=sources) if sources else string())
                if not sources:
                    properties["source_observations"]["maxItems"] = 0
                    if "content_basis" in properties:
                        properties["content_basis"] = dict(type="string", enum=["user_supplied", "generated"])
                if any(needs_sources(goal) for goal in consuming_goals):
                    properties["source_observations"]["minItems"] = 1
                    if "content_basis" in properties:
                        properties["content_basis"] = dict(type="string", enum=["source_based", "mixed"])
                    parameters["required"] = list(dict.fromkeys([*parameters.get("required", []), "source_observations"]))
            # Result mode must contain real arguments. Control modes may delegate
            # or report a blocker, but cannot masquerade as executable work.
            schema = dict(anyOf=[obj({**common, "status": dict(const="result"), "text": dict(const=""), "arguments": parameters}),
                obj({**common, "status": dict(type="string", enum=["delegate", "blocked"]),
                     "source_observations": dict(type="array", items=string(), maxItems=0), "arguments": dict(type="null")})])
            if definitions:
                schema["$defs"] = definitions
            instruction += ("\nConstruct complete arguments for this exact tool. This model call produces arguments only; "
                "the tool's subsequent execution returns its actual result. Do not invent unknown argument values. "
                "The tool's host binding already supplies any scope shown in its metadata. Do not ask for a bound "
                "project path unless the argument schema actually requires an unknown path. A gathering tool's "
                "own output is not a prerequisite for invoking it. "
                "For result mode, text is empty: the actual tool receipt supplies the result. "
                "Return any missing literal fact records alongside the arguments when their values are already in the supplied text or input evidence. "
                "Existing fact records need not be repeated. Each new record needs its host-provided evidence_id; "
                "use user only for a value actually inline in the original request.\n") + json.dumps(
                dict(name=tool.name, description=tool.description, metadata={key: value for key, value in (tool.metadata or {}).items()
                    if key not in {"source_references", "source_observation_ids"}}), default=str)
            stage = "worker_arguments"
        else:
            schema = obj(common)
            instruction += ("\nReturn facts only for literal values with the correct evidence_id. "
                "For facts actually inline in the original request use evidence_id=user. "
                "Use the exact required_facts labels from deliverables. Put analysis or prose in text, not invented fact records.")
            stage = "worker_reasoning"
        if tool and takes_no_arguments(tool, parameters):
            result = dict(status="result", text="", facts=[], source_observations=[], arguments={})
        else:
            result = self.call(stage, schema, instruction,
                f"Original request: {self.task}\nSubtask: {node['objective']}", self.recovery_references(node, inputs),
                selected_tool=node["tool"] or None, output_tokens=4096 if tool else 2048)
        self.attempts[node["key"]].update(arguments=deepcopy(result.get("arguments")),
            worker_claim=deepcopy({key: result[key] for key in ("status", "text", "facts", "source_observations") if key in result}))
        if result["status"] == "delegate":
            return self.expand(node, inputs, allowed)
        if result["status"] == "blocked":
            raise ContractError(result["text"][:500] or "Worker needs missing inputs", "worker_blocked")
        facts = self.literal_facts(result["facts"], inputs)
        node["fact_links"] = self.validate_facts(facts, inputs)
        supported = inputs.plus(Bundle(facts=facts))
        self.validate_sources(consuming_goals if tool else goals, result["source_observations"], inputs)
        if answering and node["answer_receipt_id"] in self.sources(inputs) and node["answer_receipt_id"] not in result["source_observations"]:
            raise ContractError("The answer must declare the observation returned by its own tool call", "missing_answer_evidence")
        mapping = self.fact_map(supported)
        required_labels = {label for goal in consuming_goals for label in goal["required_facts"]}
        fact_sources = {mapping[label]["observation_id"] for label in required_labels if label in mapping
                        and mapping[label]["observation_id"] in sources}
        if not fact_sources.issubset(result["source_observations"]):
            raise ContractError("Declare the actual sources of all required quoted facts", "missing_fact_sources")
        if tool:
            arguments = result["arguments"]
            if arguments is None:
                raise ContractError("A tool result needs typed arguments", "missing_arguments")
            if "source_observations" in arguments:
                if set(arguments["source_observations"] or []) != set(result["source_observations"]):
                    raise ContractError("Tool provenance must match the worker's declared sources", "requirement_mismatch")
                if any(needs_sources(goal) for goal in consuming_goals) and arguments.get("content_basis") not in {"source_based", "mixed"}:
                    raise ContractError("Source-based content cannot be relabelled as supplied or generated", "requirement_mismatch")
                if fact_sources and arguments.get("content_basis") not in {"source_based", "mixed"}:
                    raise ContractError("Observed literal facts require an honest source-based or mixed content basis", "requirement_mismatch")
            for goal in (goal for goal in goals if goal["kind"] != "answer"):
                if goal["path"] and "relative_path" in tool.args and arguments.get("relative_path") != goal["path"]:
                    raise ContractError("Output path does not match the deliverable", "path_mismatch")
            self.validate_values(consuming_goals, supported, arguments.get("content", json.dumps(arguments, ensure_ascii=False)))
            self.cancelled()
            receipt = self.context.registry.call_batch([dict(name=tool.name, args=arguments, id=str(uuid4()))],
                self.context.policy, self.context.budget, proposal_sources=result["source_observations"])[0]
            node["receipt_ids"].append(receipt.call_id)
            self.attempts[node["key"]]["receipt_id"] = receipt.call_id
            if receipt.status == "denied":
                self.stopped = True
                raise ExecutionBoundary("Permission or task limits blocked the operation", receipt.artifact.get("failure_kind", "access_denied"))
            if receipt.status != "succeeded" or receipt.artifact.get("ok") is False:
                detail = receipt.artifact.get("error")
                code = receipt.artifact.get("failure_kind") or (detail.get("code", "tool_failure") if isinstance(detail, dict) else "tool_failure")
                if code == "cancelled":
                    raise ModelCancelled("Task cancelled during proposal review")
                if code == "budget_exhausted":
                    self.stopped = True
                    raise ExecutionBoundary("The operation stopped at a host execution boundary", code)
                raise ContractError("Tool did not succeed: " + receipt.content[:300], code)
            receipt.artifact["delegation_sources"] = list(result["source_observations"])
            output = supported.plus(Bundle(receipts=[receipt.call_id]))
            for goal in goals:
                if goal["kind"] == "proposal" and receipt.artifact.get("kind") != "edit_proposal":
                    raise ContractError("A successful read is not a proposal")
                if goal["kind"] == "evidence" and (not receipt.artifact.get("ok") or receipt.artifact.get("kind") == "edit_proposal"):
                    raise ContractError("This deliverable needs actual execution evidence, not model prose or an unapplied proposal")
            node["declared_sources"] = list(result["source_observations"])
            if any(goal["kind"] == "evidence" for goal in goals):
                evidence_ids = list(dict.fromkeys([*result["source_observations"],
                    *([receipt.call_id] if receipt.artifact.get("observation") else [])]))
                self.validate_sources([goal for goal in goals if goal["kind"] == "evidence"], evidence_ids, output)
            for goal in goals:
                if goal["kind"] == "evidence":
                    self.answers[goal["id"]] = receipt.content
            if receipt.effect == Effect.PROJECT_CREATE.value and receipt.artifact.get("kind") == "project_created":
                from coordinator import activate_created_project
                activate_created_project(self.context, receipt.artifact["project"])
                self.scope_transition = output
            answers = [goal["id"] for goal in goals if goal["kind"] == "answer"]
            if answers:
                scoped = set(node["tools"]) | {node["tool"]}
                answer = {**deepcopy(node), "kind": "reason", "tool": "", "specialist": "analyse",
                    "goal_ids": answers, "tools": sorted(scoped), "answer_receipt_id": receipt.call_id,
                    "objective": node["objective"] + "\nComplete the requested answer using the actual tool result. "
                        "Return required literal facts from that evidence and declare its observation ID. "
                        "A successful operation alone is not a completed answer. Delegate within scope if more work is needed."}
                self.pending_answers[node["key"]] = (answer, output, scoped)
                return self.finish_answer(node)
            return output
        output = supported.plus(Bundle(texts=[result["text"]] if result["text"].strip() else []))
        self.validate_values(goals, output, result["text"])
        if any(goal["kind"] != "answer" for goal in goals):
            raise ContractError("Model prose cannot fulfil an evidence or proposal deliverable")
        if goals and not result["text"].strip():
            raise ContractError("An answer deliverable needs a nonempty response")
        node["declared_sources"] = list(result["source_observations"])
        for goal in goals:
            self.answers[goal["id"]] = result["text"]
        return output

    def expand(self, node, inputs, allowed):
        scoped = set(node["tools"])
        if node["tool"]:
            scoped.add(node["tool"])
        if not scoped.issubset(allowed):
            raise ContractError("Delegation cannot broaden tool scope")
        plan = self.plan(node["objective"], scoped, inputs, node["goal_ids"])
        if plan["clarification"]:
            self.clarification = plan["clarification"]
            self.stopped = True
            raise ContractError("Child plan requires clarification")
        node["expansions"] = node.get("expansions", 0) + 1
        children = self.add_nodes(plan["tasks"], node["key"] + f"/delegate{node['expansions']}", scoped, node["goal_ids"], owner=node["key"])
        if not children:
            raise ContractError("Delegation produced no executable tasks")
        output = self.group(children, scoped, inputs)
        if any(child["status"] not in {"done", "review_ready"} for child in children):
            raise ContractError("Delegated work remains unfinished")
        if any(goal["status"] == "pending" for goal in self.required(node)):
            raise ContractError("Children have not fulfilled their parent's deliverables")
        return output

    def repair(self, node, inputs, allowed):
        allowed = set(node["tools"]) | ({node["tool"]} if node["tool"] else set())
        remaining = [goal["id"] for goal in self.required(node) if goal["status"] == "pending"]
        structural = node.get("issue_code") in {"missing_sources", "incompatible_goal_kind", "missing_tool", "no_progress"}
        actions = ["replace", "clarify", "stop"] if structural or node.get("repeated_failures", 0) >= 2 else ["retry", "replace", "clarify", "stop"]
        # A fresh namespace prevents references to the failed parent or old
        # siblings. Native validation still checks returned membership/cycles.
        occupied = {item["id"] for item in self.nodes}
        local_ids = [f"repair_{index}" for index in range(1, len(occupied) + 13)
                     if f"repair_{index}" not in occupied][:12]
        schema = obj(dict(action=dict(type="string", enum=actions),
            tasks=sequence(task_schema(list(allowed), remaining, local_ids), 12), text=string(500)))
        result = self.call("replanning", schema,
            "Repair a failed subtask while retaining the original deliverables. Retry for correctable arguments, "
            "or replace with smaller dependent workers. You may gather missing information if tools permit. "
            "Never drop a required goal or treat a failed call as evidence. Choose clarify or stop when needed.\n"
            "A wrong worker/tool allocation cannot be fixed by retrying its arguments. Replace it with correctly typed dependent tasks. "
            "If the scoped tools cannot gather the missing inputs, stop this worker so the root can reallocate it.\n"
            "Inspect recovery_context: it separates attempted arguments, actual tool results, unmet requirements and "
            "unverified worker claims. A claim that a file is missing is not an observation. Correct the concrete "
            "mismatch rather than resubmitting identical arguments. Retain successful observations and completed goals. "
            "Replacement tasks may fulfil only remaining_goal_ids; do not recreate already prepared artefacts.\n"
            "Name replacement tasks using the schema's fresh repair IDs. Dependencies refer only to tasks "
            "returned in this same replacement array, never the failed task or earlier siblings. Inherited "
            "successful results are already in context. Use tasks=[] for retry, clarify or stop. "
            "Candidate differences describe withheld proposed bytes, not the current file on disk. "
            "An unexpected change needs restoring to its original value, not adopting as a new requirement.\n"
            + json.dumps(dict(profiles=PROFILES, node=node, goals=self.requirements(node),
                remaining_goal_ids=remaining,
                tools=[dict(name=tool.name, description=tool.description[:200]) for tool in self.available(allowed)])),
            self.task, self.recovery_references(node, inputs))
        if result["action"] == "retry":
            return None
        if result["action"] == "replace":
            children = self.add_nodes(result["tasks"], node["key"] + f"/repair{node.get('repairs', 0)}", allowed, remaining, owner=node["key"])
            if not children:
                raise ContractError("Repair provided no work")
            output = self.group(children, allowed, inputs)
            if any(child["status"] not in {"done", "review_ready"} for child in children):
                raise ContractError("Replacement subtasks remain unfinished")
            if any(goal["status"] == "pending" for goal in self.required(node)):
                raise ContractError("Replacement tasks did not fulfil the retained deliverables")
            return output
        if result["action"] == "clarify":
            self.clarification = result["text"]
            self.stopped = True
        raise ContractError(result["text"] or "No successful repair")

    def group(self, nodes, allowed, inherited):
        pending, done, combined = list(nodes), {}, inherited
        while pending:
            self.cancelled()
            if self.stopped:
                break
            ready = [node for node in pending if set(node["depends_on"]).issubset(done)]
            if not ready:
                break
            for node in ready:
                if self.stopped:
                    break
                pending.remove(node)
                prerequisites = [done[identifier] for identifier in node["depends_on"]]
                if any(parent["status"] not in {"done", "review_ready"} for parent in prerequisites):
                    node["status"], node["issue"] = "blocked", "A prerequisite did not finish"
                    self.capture_failure(node, ContractError(node["issue"], "blocked_dependency"))
                    done[node["id"]] = node
                    continue
                inputs = inherited
                for parent in prerequisites:
                    inputs = inputs.plus(self.outputs[parent["key"]])
                node["status"] = "running"
                self.publish()
                self.context.policy.report_progress("delegating", f"{node['specialist'].capitalize()}: {node['objective'][:140]}")
                repairing = False
                try:
                    while True:
                        try:
                            self.attempts.pop(node["key"], None)
                            output = self.expand(node, inputs, allowed) if node["kind"] == "delegate" else self.work(node, inputs, allowed)
                            break
                        except ContractError as exc:
                            node["issue"] = str(exc)[:500]
                            node["issue_code"] = exc.code
                            node["repairs"] = node.get("repairs", 0) + 1
                            self.record_failure(node, exc)
                            if self.context.budget.models >= self.context.budget.max_models:
                                raise
                            repair_inputs = (self.pending_workers[node["key"]]["inputs"] if node["key"] in self.pending_workers else
                                self.pending_answers[node["key"]][1] if node["key"] in self.pending_answers else inputs)
                            repairing = True
                            output = self.repair(node, repair_inputs, allowed)
                            repairing = False
                            if output is not None:
                                break
                    node["source_ids"] = self.sources(output)
                    node["status"] = "review_ready" if any(receipt.artifact.get("kind") == "edit_proposal"
                        for receipt in self.receipts(output) if receipt.call_id not in inputs.receipts) else "done"
                    self.outputs[node["key"]] = output
                    self.pending_answers.pop(node["key"], None)
                    self.pending_workers.pop(node["key"], None)
                    combined = combined.plus(output)
                    for goal in self.required(node):
                        # Only successful descendants may satisfy a parent; their
                        # actual contract checks have already run before dispatch.
                        goal["status"] = "awaiting_approval" if goal["kind"] == "proposal" else "satisfied_unverified"
                    if self.scope_transition is not None:
                        raise ScopeTransition()
                except ScopeTransition:
                    node["status"] = "scope_changed"
                    for waiting in pending:
                        waiting["status"] = "scope_closed"
                    self.publish()
                    raise
                except ModelCancelled:
                    node["status"] = "cancelled"
                    raise
                except Exception as exc:
                    if not repairing or isinstance(exc, (BudgetExceeded, ExecutionBoundary)):
                        self.capture_failure(node, exc)
                    elif node["key"] in self.recovery:
                        self.recovery[node["key"]]["repair_outcome"] = dict(code=getattr(exc, "code", type(exc).__name__), message=str(exc)[:500])
                    node["status"] = "blocked"
                    node["issue"] = (str(exc)[:500] if isinstance(exc, ContractError) else type(exc).__name__)
                    node["issue_code"] = getattr(exc, "code", type(exc).__name__)
                done[node["id"]] = node
                self.publish()
        for node in pending:
            node["status"], node["issue"] = "blocked", "Unfinished dependencies"
        return combined

    def run(self):
        if not callable(getattr(type(self.context.model), "structured_task", None)):
            return TaskResult("delegated", "unsupported", "unverified", "This model adapter does not support structured delegation.")
        self.context.budget.enter_delegation()
        self.publish()
        inputs = Bundle(receipts=[receipt.call_id for receipt in self.context.registry.history if receipt.status == "succeeded"])
        try:
            allowed = {tool.name for tool in self.available()}
            checked, question, _ = self.extract_goals(allowed)
            if question:
                self.clarification = question
                self.state["status"] = "needs_input"
                self.publish()
                return TaskResult("delegated", "needs_input", "unverified", self.response(), plan=self.state)
            ids = [goal["id"] for goal in checked]
            try:
                if not ids or len(set(ids)) != len(ids):
                    raise ContractError("A task needs distinct requested outcomes")
                for goal in checked:
                    path = goal["path"]
                    if path and (PureWindowsPath(path).drive or PureWindowsPath(path).root or PurePosixPath(path).is_absolute()
                                 or ".." in PureWindowsPath(path).parts):
                        raise ContractError("Deliverable paths must stay relative to the registered scope")
            except ContractError as exc:
                self.state["planning_issue"] = str(exc)
                raise
            self.goals.extend({**goal, "status": "pending"} for goal in checked)
            feedback, previous = "", None
            invalid_plans = {}
            while True:
                try:
                    plan = self.plan(self.task + ("\nCorrect this plan validation problem: " + feedback +
                        "\nRejected plan (untrusted proposed state): " + json.dumps(previous) if feedback else ""), allowed, inputs, ids)
                    previous = plan
                    if plan["clarification"]:
                        break
                    if not plan["tasks"]:
                        raise ContractError("Unfinished deliverables need executable tasks")
                    self.validate_tasks(plan["tasks"], allowed, ids)
                    self.accept_assumptions(plan, ids)
                    break
                except ContractError as exc:
                    feedback = str(exc)
                    self.state["planning_issue"] = feedback
                    key = fingerprint([exc.code, feedback, self.progress()])
                    invalid_plans[key] = invalid_plans.get(key, 0) + 1
                    if invalid_plans[key] >= 2:
                        raise ContractError("Plan validation repeated without progress: " + feedback, "no_progress")
            if plan["clarification"]:
                self.clarification = plan["clarification"]
                self.state["status"] = "needs_input"
            else:
                nodes = self.add_nodes(plan["tasks"], "root", allowed, ids)
                self.state["status"] = "running"
                allocations = {}
                while True:
                    try:
                        key = fingerprint([self.progress(), sorted(fingerprint([node["kind"], node["tool"],
                            sorted(node["tools"]), sorted(node["goal_ids"]), len(node["depends_on"])]) for node in nodes)])
                        allocations[key] = allocations.get(key, 0) + 1
                        if allocations[key] >= 3:
                            raise ContractError("The same task allocation failed repeatedly without new evidence or fulfilled deliverables.", "no_progress")
                        output = self.group(nodes, allowed, inputs)
                        remaining = [goal["id"] for goal in self.goals if goal["status"] == "pending"]
                        if not remaining or self.stopped or self.clarification or self.context.budget.models >= self.context.budget.max_models:
                            break
                        # Root recovery can reallocate fresh workers from the
                        # root's authority. A child still cannot widen itself.
                        inputs = inputs.plus(output).plus(Bundle(receipts=[receipt.call_id
                            for receipt in self.context.registry.history if receipt.status == "succeeded"]))
                        for value in self.outputs.values():
                            inputs = inputs.plus(value)
                        self.state["root_revisions"] = self.state.get("root_revisions", 0) + 1
                        repair = self.plan("Repair the remaining original deliverables. Retain all fixed goals. "
                            "Choose fresh, correctly scoped workers instead of repeating failed work. Previous task states: "
                            + json.dumps([{key: node.get(key) for key in ("id", "status", "issue", "goal_ids")} for node in nodes]),
                            allowed, inputs, remaining, failures=[self.recovery[item["key"]] for item in self.nodes
                                if item["status"] == "blocked" and item["key"] in self.recovery][-4:])
                        if repair["clarification"]:
                            self.clarification = repair["clarification"]
                            break
                        self.accept_assumptions(repair, remaining)
                        nodes = self.add_nodes(repair["tasks"], f"root/replan{self.state['root_revisions']}", allowed, remaining)
                        if not nodes:
                            break
                    except ScopeTransition:
                        inputs = inputs.plus(self.scope_transition)
                        self.scope_transition = None
                        for value in self.outputs.values():
                            inputs = inputs.plus(value)
                        self.state["project_id"] = self.context.project.get("id") if self.context.project else None
                        self.state["scope_revisions"] = self.state.get("scope_revisions", 0) + 1
                        remaining = [goal["id"] for goal in self.goals if goal["status"] == "pending"]
                        if not remaining:
                            nodes, output = [], inputs
                            break
                        # A trusted scope transition returns to the root host;
                        # descendants cannot widen their own tool permissions.
                        allowed = {tool.name for tool in self.available()}
                        continued = self.plan("Continue the remaining original deliverables in the newly authorised project scope.",
                            allowed, inputs, remaining)
                        if continued["clarification"]:
                            self.clarification = continued["clarification"]
                            nodes, output = [], inputs
                            break
                        self.accept_assumptions(continued, remaining)
                        nodes = self.add_nodes(continued["tasks"], f"root/scope{self.state['scope_revisions']}", allowed, remaining)
                unresolved = [goal for goal in self.goals if goal["status"] == "pending"]
                unfinished = bool(unresolved) or any(node["status"] not in {"done", "review_ready"} for node in nodes)
                proposals = any(goal["status"] == "awaiting_approval" for goal in self.goals)
                self.state["status"] = "needs_input" if self.clarification else "partial" if unfinished else "awaiting_approval" if proposals else "finished_unverified"
                self.publish()
                return TaskResult("delegated", "needs_input" if self.clarification else "partial" if unfinished else "needs_approval" if proposals else "answered",
                    "unverified", self.response(), plan=self.state)
        except ModelCancelled:
            self.state["status"] = "cancelled"
            self.publish()
            raise
        except Exception as exc:
            self.state["status"] = "blocked"
            self.state["issue"] = str(exc)[:500] if isinstance(exc, ContractError) else type(exc).__name__
        self.publish()
        return TaskResult("delegated", "needs_input" if self.clarification else "partial", "unverified",
            self.response(), plan=self.state)


def run_delegated(task, context):
    return Delegation(task, context).run()
