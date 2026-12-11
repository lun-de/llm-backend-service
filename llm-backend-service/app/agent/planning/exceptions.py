"""Planning 领域的安全异常，不携带原始模型输出。"""


class PlanningError(Exception):
    code = "PLANNING_ERROR"


class PlanGenerationError(PlanningError):
    code = "PLAN_GENERATION_ERROR"


class PlanValidationError(PlanningError):
    code = "PLAN_VALIDATION_ERROR"


class InvalidPlanTransition(PlanningError):
    code = "INVALID_PLAN_TRANSITION"


class ReplanLimitExceeded(PlanningError):
    code = "REPLAN_LIMIT_EXCEEDED"
