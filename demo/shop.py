"""A tiny shop module used by the FlakeGuard demo workflow."""


def total(prices, discount=0.0):
    subtotal = sum(prices)
    return round(subtotal * (1 - discount), 2)


def free_shipping(amount, threshold=50):
    return amount >= threshold
