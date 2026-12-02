from rest_framework.pagination import LimitOffsetPagination


class DefaultPagination(LimitOffsetPagination):
    default_limit = 1000  # entspricht dem PostgREST-Default, die Services paginieren bereits darauf
    max_limit = 5000
