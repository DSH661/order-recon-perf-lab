from math import ceil

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import ValidationError

from .models import Order, OrderItem
from django.db.models import Prefetch
from .reporting import (
    margin_by_category_payload,
    monthly_export_payload,
    orders_summary_payload,
    parse_page,
    refresh_customer_lifetime_values,
    top_customers_payload,
)
from .serializers import OrderListSerializer


class HealthView(APIView):
    def get(self, request):
        return Response(
            {"status": "ok", "service": "order-recon-reports", "schema_version": "1.0"}
        )


class OrdersSummaryView(APIView):
    def get(self, request):
        return Response(orders_summary_payload(request.query_params))


class TopCustomersView(APIView):
    def get(self, request):
        return Response(top_customers_payload(request.query_params))


class MarginByCategoryView(APIView):
    def get(self, request):
        return Response(margin_by_category_payload(request.query_params))


class MonthlyExportView(APIView):
    def get(self, request):
        return Response(monthly_export_payload(request.query_params))


class OrdersListView(APIView):
    def get(self, request):
        page, page_size = parse_page(request.query_params)
        qs = Order.objects.all()
        status_filter = request.query_params.get("status")
        if status_filter:
            valid = {choice for choice, _ in Order.STATUS_CHOICES}
            if status_filter not in valid:
                raise ValidationError({"detail": f"status must be one of {sorted(valid)}"})
            qs = qs.filter(status=status_filter)

        total = qs.count()
        offset = (page - 1) * page_size
        rows = list(
            qs.select_related("customer")
            .prefetch_related(
                Prefetch(
                    "items",
                    queryset=OrderItem.objects.select_related("product__category"),
                ),
                "payments",
                "refunds",
            )
            .order_by("-created_at", "-id")[offset : offset + page_size]
        )
        results = OrderListSerializer(rows, many=True).data
        total_pages = ceil(total / page_size) if page_size else 0
        return Response(
            {
                "count": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "results": results,
            }
        )


class RefreshLifetimeValueView(APIView):
    def post(self, request):
        payload = refresh_customer_lifetime_values()
        return Response(payload, status=status.HTTP_200_OK)