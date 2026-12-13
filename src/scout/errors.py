class AdzunaError(Exception):
    """Structured, user-presentable failure. Never leaks a stack trace into the brief."""


class BudgetExhausted(AdzunaError):
    pass


class AuthError(AdzunaError):          # 401/403: retrying cannot help
    pass


class InvalidQuery(AdzunaError):       # blocked BEFORE any call: structurally invalid, costs nothing
    pass


class BadRequest(AdzunaError):         # Adzuna said 400: remembered so the same query is never sent twice
    pass