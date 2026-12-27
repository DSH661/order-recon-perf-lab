from django.db import connection


class QueryCountMiddleware:
    """Adds X-DB-Query-Count to every response.

    This observability header is part of the public API contract and must be
    preserved by any optimization.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        count = 0

        def _wrapper(execute, sql, params, many, context):
            nonlocal count
            count += 1
            return execute(sql, params, many, context)

        with connection.execute_wrapper(_wrapper):
            response = self.get_response(request)
        response["X-DB-Query-Count"] = str(count)
        return response