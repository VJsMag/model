"""Compile a finite set of task recipes and reject circular or ambiguous plans."""

from .verification_types import Assumption, Goal, Kind, Operation, Parameter, Plan, Request, Step, Unit, identifier

FIELDS = {
    Kind.NETWORK: ("ndi-payload", "aes67-payload", "link-capacity"),
    Kind.PROJECTION: (),
    Kind.COMPATIBILITY: ("output-mode", "input-mode", "output-clock", "input-clock"),
    Kind.ATTRIBUTION: ("artist-credit",),
    Kind.INVESTIGATION: ("reported-premise", "independent-check"),
}
PARAMETERS = {
    Kind.NETWORK: (Parameter.NDI_PAYLOAD, Parameter.NDI_OVERHEAD, Parameter.AES67_PAYLOAD, Parameter.AES67_OVERHEAD),
    Kind.PROJECTION: (Parameter.DISTANCE, Parameter.THROW_RATIO, Parameter.ASPECT),
    Kind.COMPATIBILITY: (), Kind.ATTRIBUTION: (), Kind.INVESTIGATION: (),
}
UNITS = {Parameter.NDI_PAYLOAD: Unit.BYTE, Parameter.NDI_OVERHEAD: Unit.BYTE,
         Parameter.AES67_PAYLOAD: Unit.BYTE, Parameter.AES67_OVERHEAD: Unit.BYTE,
         Parameter.DISTANCE: Unit.METRE, Parameter.THROW_RATIO: Unit.RATIO, Parameter.ASPECT: Unit.RATIO}
ARITY = {
    Operation.EVIDENCE: 0, Operation.GIVEN: 0, Operation.PACKET_RATE: 3, Operation.ADD_RATE: 2,
    Operation.CAPACITY: 2, Operation.WIDTH: 2, Operation.HEIGHT: 2, Operation.MATCH_PATH: 4, Operation.CORROBORATE: 2,
}


def _scope(goal: Goal) -> bool:
    pins = tuple((item.subject, item.revision) for item in goal.evidence)
    if goal.kind in {Kind.NETWORK, Kind.INVESTIGATION}:
        return len(set(pins)) == 1
    if goal.kind is Kind.COMPATIBILITY:
        return pins[0] == pins[2] and pins[1] == pins[3]
    return True


def compile_request(request: Request) -> Plan:
    if (not 1 <= len(request.goals) <= 4 or len(request.assumptions) > 12
            or len({goal.id for goal in request.goals}) != len(request.goals)):
        raise ValueError("request_limit_or_duplicate_goal")
    declared = {item.id: item for item in request.assumptions}
    if len(declared) != len(request.assumptions):
        raise ValueError("duplicate_assumption")
    steps: list[Step] = []
    final = []
    for goal in request.goals:
        if tuple(item.field for item in goal.evidence) != FIELDS[goal.kind] or not _scope(goal):
            raise ValueError("invalid_evidence_scope")
        assumptions = tuple(declared.get(item) for item in goal.assumptions)
        if any(item is None for item in assumptions):
            raise ValueError("unsupported_assumption")
        if tuple(item.parameter for item in assumptions if item is not None) != PARAMETERS[goal.kind]:
            raise ValueError("unsupported_assumption")
        sources = tuple(f"{goal.id}.source{index}" for index in range(len(goal.evidence)))
        given = tuple(f"{goal.id}.given{index}" for index in range(len(goal.assumptions)))
        steps.extend(Step(name, Operation.EVIDENCE, evidence=key) for name, key in zip(sources, goal.evidence, strict=True))
        steps.extend(Step(name, Operation.GIVEN, assumption=key) for name, key in zip(given, goal.assumptions, strict=True))
        result = f"{goal.id}.result"
        if goal.kind is Kind.NETWORK:
            ndi, audio, combined = (f"{goal.id}.{label}" for label in ("ndi", "aes67", "total"))
            steps.extend((
                Step(ndi, Operation.PACKET_RATE, (sources[0], *given[:2])),
                Step(audio, Operation.PACKET_RATE, (sources[1], *given[2:])),
                Step(combined, Operation.ADD_RATE, (ndi, audio)),
                Step(result, Operation.CAPACITY, (combined, sources[2])),
            ))
            final.append(combined)
        elif goal.kind is Kind.PROJECTION:
            width = f"{goal.id}.width"
            steps.extend((Step(width, Operation.WIDTH, given[:2]), Step(result, Operation.HEIGHT, (width, given[2]))))
            final.append(width)
        elif goal.kind is Kind.COMPATIBILITY:
            steps.append(Step(result, Operation.MATCH_PATH, sources))
        elif goal.kind is Kind.INVESTIGATION:
            steps.append(Step(result, Operation.CORROBORATE, sources))
        else:
            result = sources[0]
        final.append(result)
    return Plan(tuple(steps), tuple(final), request.assumptions)


def validate_assumption(item: Assumption) -> None:
    number = item.value.magnitude
    if item.value.unit is not UNITS[item.parameter]:
        raise ValueError("invalid_units")
    if item.value.unit is Unit.BYTE:
        if (number.denominator != 1 or number > 65_535
                or item.parameter in {Parameter.NDI_PAYLOAD, Parameter.AES67_PAYLOAD} and not number):
            raise ValueError("unsupported_assumption")
    elif not number or number > 10_000:
        raise ValueError("unsupported_assumption")


def ordered(plan: Plan) -> tuple[Step, ...]:
    if not 1 <= len(plan.steps) <= 32 or not 1 <= len(plan.conclusions) <= 8 or len(plan.assumptions) > 12:
        raise ValueError("plan_limit")
    steps = {step.id: step for step in plan.steps}
    assumptions = {item.id: item for item in plan.assumptions}
    if len(steps) != len(plan.steps) or len(assumptions) != len(plan.assumptions):
        raise ValueError("duplicate_plan_id")
    for value in plan.conclusions:
        identifier(value)
    if len(set(plan.conclusions)) != len(plan.conclusions) or not set(plan.conclusions) <= steps.keys():
        raise ValueError("invalid_conclusions")
    if {s.assumption for s in plan.steps if s.assumption is not None} != assumptions.keys():
        raise ValueError("unsupported_assumption")
    for item in assumptions.values():
        validate_assumption(item)
    for step in plan.steps:
        if len(step.requires) != ARITY[step.operation] or len(set(step.requires)) != len(step.requires):
            raise ValueError("invalid_dependencies")
        if not set(step.requires) <= steps.keys():
            raise ValueError("missing_dependency")
        if (step.evidence is not None) != (step.operation is Operation.EVIDENCE) or (
            step.assumption is not None
        ) != (step.operation is Operation.GIVEN):
            raise ValueError("invalid_step_payload")
    completed: dict[str, Step] = {}
    pending = dict(steps)
    while pending:
        ready = [step for step in pending.values() if set(step.requires) <= completed.keys()]
        if not ready:
            raise ValueError("circular_reasoning")
        for step in ready:
            completed[step.id] = pending.pop(step.id)
    coverage: set[str] = set()
    for step in reversed(completed.values()):
        if step.id in plan.conclusions or step.id in coverage:
            coverage.add(step.id)
            coverage.update(step.requires)
    if coverage != steps.keys():
        raise ValueError("unused_step")
    for step in completed.values():
        _validate_recipe(step, steps, assumptions)
    for key in plan.conclusions:
        final = steps[key]
        if final.operation in {Operation.GIVEN, Operation.PACKET_RATE} or (
            final.operation is Operation.EVIDENCE and (final.evidence is None or final.evidence.field != "artist-credit")
        ):
            raise ValueError("invalid_conclusions")
    return tuple(completed.values())


def _validate_recipe(step: Step, steps: dict[str, Step], assumptions: dict[str, Assumption]) -> None:
    parts = tuple(steps[key] for key in step.requires)
    shape = tuple(arg.operation for arg in parts)
    fields = tuple(arg.evidence.field if arg.evidence is not None else "" for arg in parts)
    params = tuple(assumptions[arg.assumption].parameter if arg.assumption is not None else None for arg in parts)
    valid = True
    match step.operation:
        case Operation.PACKET_RATE:
            valid = shape == (Operation.EVIDENCE, Operation.GIVEN, Operation.GIVEN) and (
                fields[0], *params[1:]
            ) in {("ndi-payload", Parameter.NDI_PAYLOAD, Parameter.NDI_OVERHEAD),
                  ("aes67-payload", Parameter.AES67_PAYLOAD, Parameter.AES67_OVERHEAD)}
        case Operation.ADD_RATE:
            first = steps[parts[0].requires[0]].evidence if parts[0].operation is Operation.PACKET_RATE else None
            second = steps[parts[1].requires[0]].evidence if parts[1].operation is Operation.PACKET_RATE else None
            valid = bool(first and second and (first.field, second.field) == ("ndi-payload", "aes67-payload")
                         and (first.subject, first.revision) == (second.subject, second.revision))
        case Operation.CAPACITY:
            if shape == (Operation.ADD_RATE, Operation.EVIDENCE) and fields[1] == "link-capacity":
                rate = steps[steps[parts[0].requires[0]].requires[0]].evidence
                capacity = parts[1].evidence
                valid = bool(rate and capacity and (rate.subject, rate.revision) == (capacity.subject, capacity.revision))
            else:
                valid = False
        case Operation.WIDTH:
            valid = params == (Parameter.DISTANCE, Parameter.THROW_RATIO)
        case Operation.HEIGHT:
            valid = shape == (Operation.WIDTH, Operation.GIVEN) and params[1] is Parameter.ASPECT
        case Operation.MATCH_PATH | Operation.CORROBORATE:
            kind = Kind.COMPATIBILITY if step.operation is Operation.MATCH_PATH else Kind.INVESTIGATION
            valid = fields == FIELDS[kind] and _scope(
                Goal("scoped", kind, tuple(part.evidence for part in parts if part.evidence is not None))
            )
    if not valid:
        raise ValueError("invalid_dependencies")
