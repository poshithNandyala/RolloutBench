"""Old shipping quote tool. A discounted order can wrongly qualify for free delivery."""


def quote(order: dict) -> dict[str, int]:
    method = order["method"]
    if method == "pickup":
        return {"fee_cents": 0}
    if method == "express":
        return {"fee_cents": 1299}
    if method != "standard":
        raise ValueError("Unsupported delivery method")
    return {"fee_cents": 0 if order["subtotal_cents"] >= 5000 else 499}
