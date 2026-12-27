from rest_framework import serializers

from .models import Customer, Order, OrderItem, Payment, Refund


class CustomerMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ["id", "name", "region", "segment"]


class OrderItemListSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(read_only=True)
    product_name = serializers.SerializerMethodField()
    sku = serializers.SerializerMethodField()
    category = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = [
            "product_id",
            "sku",
            "product_name",
            "category",
            "quantity",
            "unit_price",
            "line_total",
        ]

    def get_product_name(self, obj):
        return obj.product.name

    def get_sku(self, obj):
        return obj.product.sku

    def get_category(self, obj):
        return obj.product.category.name


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ["id", "amount", "method", "status", "paid_at"]


class RefundSerializer(serializers.ModelSerializer):
    class Meta:
        model = Refund
        fields = ["id", "amount", "reason", "status", "refunded_at"]


class OrderListSerializer(serializers.ModelSerializer):
    customer = CustomerMiniSerializer(read_only=True)
    items = OrderItemListSerializer(many=True, read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)
    refunds = RefundSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            "id",
            "order_no",
            "status",
            "created_at",
            "total_amount",
            "customer",
            "items",
            "payments",
            "refunds",
        ]