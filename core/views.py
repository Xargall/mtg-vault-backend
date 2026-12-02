from django.http import JsonResponse
from rest_framework.decorators import api_view
from rest_framework.response import Response


def health(request):
    return JsonResponse({"status": "ok"})


@api_view(["GET", "DELETE"])
def me(request):
    if request.method == "DELETE":  # Pendant zu delete_unprivileged_account; Cascade räumt alle User-Daten
        request.user.delete()
        return Response(status=204)
    return Response({"id": str(request.user.id), "email": request.user.email})
