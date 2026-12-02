"""E-commerce enums shared by the database models, the data generator and (later) the agent."""

from enum import StrEnum


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "pending_payment"
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    RETURN_REQUESTED = "return_requested"
    REFUNDED = "refunded"


class ShippingMethod(StrEnum):
    STANDARD = "standard"
    EXPRESS = "express"


class RefundStatus(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    PAID = "paid"


class ProductCategory(StrEnum):
    ELECTRONICS = "electronics"
    HOME = "home"
    FASHION = "fashion"
    BEAUTY = "beauty"
    SPORTS = "sports"
    BOOKS = "books"
