from django.urls import path

from .views import (
    HealthView,
    MarginByCategoryView,
    MonthlyExportView,
    OrdersListView,
    OrdersSummaryView,
    RefreshLifetimeValueView,
    TopCustomersView,
)

urlpatterns = [
    path("api/health/", HealthView.as_view(), name="health"),
    path("api/reports/orders-summary/", OrdersSummaryView.as_view(), name="orders-summary"),
    path("api/reports/top-customers/", TopCustomersView.as_view(), name="top-customers"),
    path(
        "api/reports/margin-by-category/",
        MarginByCategoryView.as_view(),
        name="margin-by-category",
    ),
    path("api/reports/monthly-export/", MonthlyExportView.as_view(), name="monthly-export"),
    path("api/reports/refresh/", RefreshLifetimeValueView.as_view(), name="reports-refresh"),
    path("api/orders/", OrdersListView.as_view(), name="orders-list"),
]