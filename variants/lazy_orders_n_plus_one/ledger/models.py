from django.db import models


class Customer(models.Model):
    name = models.CharField(max_length=120)
    email = models.EmailField(unique=True)
    region = models.CharField(max_length=32)
    segment = models.CharField(max_length=32)
    created_at = models.DateTimeField()

    class Meta:
        db_table = "ledger_customer"
        ordering = ["id"]

    def __str__(self):
        return self.name


class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=80, unique=True)

    class Meta:
        db_table = "ledger_category"
        ordering = ["id"]

    def __str__(self):
        return self.name


class Product(models.Model):
    sku = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=160)
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="products"
    )
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "ledger_product"
        ordering = ["id"]

    def __str__(self):
        return self.sku


class Order(models.Model):
    STATUS_PAID = "paid"
    STATUS_COMPLETED = "completed"
    STATUS_REFUNDED = "refunded"
    STATUS_CHOICES = [
        (STATUS_PAID, "Paid"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_REFUNDED, "Refunded"),
    ]

    order_no = models.CharField(max_length=32, unique=True)
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name="orders"
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES)
    created_at = models.DateTimeField()
    shipping_fee = models.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="USD")

    class Meta:
        db_table = "ledger_order"
        indexes = [
            models.Index(
                fields=["created_at", "status"],
                include=["total_amount", "customer", "id"],
                name="led_order_created_status_idx",
            ),
            models.Index(
                fields=["customer", "created_at"],
                include=["total_amount", "status", "id"],
                name="led_order_customer_created_idx",
            ),
            models.Index(
                fields=["created_at", "id"], name="led_order_created_id_idx"
            ),
            models.Index(
                fields=["created_at", "customer"],
                include=["total_amount", "status", "id"],
                name="led_order_created_customer_idx",
            ),
        ]

    def __str__(self):
        return self.order_no


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name="order_items"
    )
    quantity = models.PositiveSmallIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        db_table = "ledger_orderitem"
        indexes = [
            models.Index(
                fields=["order"],
                include=["product", "quantity", "unit_cost", "line_total"],
                name="led_item_order_cover_idx",
            ),
        ]


class Payment(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=24)
    status = models.CharField(max_length=16, default="succeeded")
    paid_at = models.DateTimeField()

    class Meta:
        db_table = "ledger_payment"
        indexes = [
            models.Index(
                fields=["order"], include=["amount"], name="led_payment_order_cover_idx"
            ),
        ]


class Refund(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="refunds")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=48)
    status = models.CharField(max_length=16, default="completed")
    refunded_at = models.DateTimeField()

    class Meta:
        db_table = "ledger_refund"
        indexes = [
            models.Index(
                fields=["order"], include=["amount"], name="led_refund_order_cover_idx"
            ),
        ]


class CustomerLifetimeValue(models.Model):
    customer = models.OneToOneField(
        Customer,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="lifetime_value",
    )
    order_count = models.PositiveIntegerField(default=0)
    gross_spend = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    refund_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net_spend = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    last_order_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ledger_customerlifetimevalue"