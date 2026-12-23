"""Probe routes for test_aborted_requests_pool: real middleware, real PostgreSQL, real connection pool."""

import asyncio

from dj_db_conn_pool.core import pool_container
from django.db import connection
from django.http import JsonResponse, StreamingHttpResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt


def _query(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def slow(request):
    _query("SELECT pg_sleep(%s)", [float(request.GET["s"])])
    return JsonResponse({})


def ping(request):
    _query("SELECT 1")
    return JsonResponse({})


@csrf_exempt
def upload(request):
    _query("SELECT 1")
    return JsonResponse({"size": len(request.FILES["file"].read())})


def stream(request):
    _query("SELECT 1")

    async def events():
        while True:
            yield b"data: tick\n\n"
            await asyncio.sleep(0.05)

    return StreamingHttpResponse(events(), content_type="text/event-stream")


def pool(request):
    checked_out = pool_container.get("default").checkedout() if pool_container.has("default") else 0
    return JsonResponse({"checked_out": checked_out})


urlpatterns = [
    path("slow/", slow),
    path("ping/", ping),
    path("upload/", upload),
    path("stream/", stream),
    path("pool/", pool),
]
