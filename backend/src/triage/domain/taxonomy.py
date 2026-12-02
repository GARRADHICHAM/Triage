"""Ticket taxonomy: categories and intents (from the Bitext dataset), urgency, PII types."""

from enum import StrEnum


class Category(StrEnum):
    ACCOUNT = "account"
    CANCEL = "cancel"
    CONTACT = "contact"
    DELIVERY = "delivery"
    FEEDBACK = "feedback"
    INVOICE = "invoice"
    ORDER = "order"
    PAYMENT = "payment"
    REFUND = "refund"
    SHIPPING = "shipping"
    SUBSCRIPTION = "subscription"


class Intent(StrEnum):
    CREATE_ACCOUNT = "create_account"
    DELETE_ACCOUNT = "delete_account"
    EDIT_ACCOUNT = "edit_account"
    RECOVER_PASSWORD = "recover_password"  # noqa: S105 - an intent label, not a secret
    REGISTRATION_PROBLEMS = "registration_problems"
    SWITCH_ACCOUNT = "switch_account"
    CHECK_CANCELLATION_FEE = "check_cancellation_fee"
    CONTACT_CUSTOMER_SERVICE = "contact_customer_service"
    CONTACT_HUMAN_AGENT = "contact_human_agent"
    DELIVERY_OPTIONS = "delivery_options"
    DELIVERY_PERIOD = "delivery_period"
    COMPLAINT = "complaint"
    REVIEW = "review"
    CHECK_INVOICE = "check_invoice"
    GET_INVOICE = "get_invoice"
    CANCEL_ORDER = "cancel_order"
    CHANGE_ORDER = "change_order"
    PLACE_ORDER = "place_order"
    TRACK_ORDER = "track_order"
    CHECK_PAYMENT_METHODS = "check_payment_methods"
    PAYMENT_ISSUE = "payment_issue"
    CHECK_REFUND_POLICY = "check_refund_policy"
    GET_REFUND = "get_refund"
    TRACK_REFUND = "track_refund"
    CHANGE_SHIPPING_ADDRESS = "change_shipping_address"
    SET_UP_SHIPPING_ADDRESS = "set_up_shipping_address"
    NEWSLETTER_SUBSCRIPTION = "newsletter_subscription"


INTENT_CATEGORY: dict[Intent, Category] = {
    Intent.CREATE_ACCOUNT: Category.ACCOUNT,
    Intent.DELETE_ACCOUNT: Category.ACCOUNT,
    Intent.EDIT_ACCOUNT: Category.ACCOUNT,
    Intent.RECOVER_PASSWORD: Category.ACCOUNT,
    Intent.REGISTRATION_PROBLEMS: Category.ACCOUNT,
    Intent.SWITCH_ACCOUNT: Category.ACCOUNT,
    Intent.CHECK_CANCELLATION_FEE: Category.CANCEL,
    Intent.CONTACT_CUSTOMER_SERVICE: Category.CONTACT,
    Intent.CONTACT_HUMAN_AGENT: Category.CONTACT,
    Intent.DELIVERY_OPTIONS: Category.DELIVERY,
    Intent.DELIVERY_PERIOD: Category.DELIVERY,
    Intent.COMPLAINT: Category.FEEDBACK,
    Intent.REVIEW: Category.FEEDBACK,
    Intent.CHECK_INVOICE: Category.INVOICE,
    Intent.GET_INVOICE: Category.INVOICE,
    Intent.CANCEL_ORDER: Category.ORDER,
    Intent.CHANGE_ORDER: Category.ORDER,
    Intent.PLACE_ORDER: Category.ORDER,
    Intent.TRACK_ORDER: Category.ORDER,
    Intent.CHECK_PAYMENT_METHODS: Category.PAYMENT,
    Intent.PAYMENT_ISSUE: Category.PAYMENT,
    Intent.CHECK_REFUND_POLICY: Category.REFUND,
    Intent.GET_REFUND: Category.REFUND,
    Intent.TRACK_REFUND: Category.REFUND,
    Intent.CHANGE_SHIPPING_ADDRESS: Category.SHIPPING,
    Intent.SET_UP_SHIPPING_ADDRESS: Category.SHIPPING,
    Intent.NEWSLETTER_SUBSCRIPTION: Category.SUBSCRIPTION,
}


class Urgency(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def rank(self) -> int:
        return _URGENCY_ORDER.index(self)

    @classmethod
    def from_rank(cls, rank: int) -> "Urgency":
        return _URGENCY_ORDER[max(0, min(rank, len(_URGENCY_ORDER) - 1))]


_URGENCY_ORDER = (Urgency.LOW, Urgency.MEDIUM, Urgency.HIGH)


class Language(StrEnum):
    EN = "en"
    FR = "fr"


class PiiType(StrEnum):
    PERSON = "person"
    EMAIL = "email"
    PHONE = "phone"
    ADDRESS = "address"
    PAYMENT_CARD = "payment_card"
    IBAN = "iban"
