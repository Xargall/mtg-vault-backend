from rest_framework.pagination import LimitOffsetPagination


class DefaultPagination(LimitOffsetPagination):
    default_limit = 1000  # matches the PostgREST default; the services already paginate to it
    max_limit = 5000
